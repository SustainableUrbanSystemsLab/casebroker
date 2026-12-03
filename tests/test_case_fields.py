"""The broker holds the pedestrian wind field itself, not a pointer to it.

Every other artefact of a case is an archive (in the node's done folder and the
broker's part store); the published field -- |U| at 1.75 m above grade on the 2 m
grid, per direction -- is the one the campaign is FOR, and a megabyte per
direction fits the fleet's own database now (Patrick, 2026-09-28). A node
sends it the moment a direction finishes, under its lease; anyone with read
scope gets it back as the same bytes.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import pathlib
import struct
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from casebroker import auth, dataset, db  # noqa: E402
from casebroker.app import create_app  # noqa: E402

V4 = "cyl-1008/of12-v4"
CASE = "v2-00e76e426bea6d52"
W = {"Authorization": "Bearer w"}
R = {"Authorization": "Bearer r"}


def umag(values, nx=3, ny=2, height=1.75, direction="case_000", case_id=CASE, raw=False, **extra) -> bytes:
    """A umag/1 blob as the node writes it (MetaFOAM.Deploy.PedestrianField.Encode):
    gzip-wrapped, or with ``raw`` the container as the broker stores it."""
    header = {"format": "umag/1", "case_id": case_id, "direction": direction, "deg": 0.0,
              "height_m": height, "nx": nx, "ny": ny, "x0": -2.0, "y0": -1.0, "spacing_m": 2.0,
              "coverage": 0.8, "u_ref": 3.1, "umag_p999": 5.5}
    header.update(extra)
    hb = json.dumps(header, separators=(",", ":")).encode("utf-8")
    body = struct.pack("<%df" % len(values), *values)
    container = b"UMAG" + struct.pack("<II", 1, len(hb)) + hb + body
    return container if raw else gzip.compress(container, mtime=0)


def _case() -> dict:
    return {"case_id": CASE, "spec": {"lat": 1.0, "lon": 2.0, "recipe": V4},
            "recipe": V4, "city_cluster": "x", "split": "train"}


@pytest.fixture()
def conn(tmp_path):
    c = db.connect(str(tmp_path / "p.sqlite"))
    db.add_cases(c, [_case()])
    return c


@pytest.fixture()
def client(tmp_path):
    """An HTTP client over a broker holding one pending case, leased to foam-1.
    Yields (client, case_id, lease_id): over HTTP the id is the broker's to
    derive from the coordinates, so the test reads it back off the lease."""
    app = create_app(db_path=str(tmp_path / "a.sqlite"), tokens=["w"], readonly_tokens=["r"])
    c = TestClient(app)
    r = c.post("/v1/cases", json=[{"lat": 33.8, "lon": -84.4, "recipe": V4, "city_cluster": "atl"}], headers=W)
    assert r.status_code == 200, r.text
    lease = c.post("/v1/lease", json={"worker_id": "foam-1", "count": 1}, headers=W).json()[0]
    return c, lease["case_id"], lease["lease_id"]


VALUES = [1.0, 2.0, float("nan"), 4.0, 5.5, 0.0]


def test_the_lease_holder_stores_a_field_and_it_is_kept_uncompressed(conn):
    """Sent gzip-wrapped (every node so far), kept as the plain container: gzip
    saved 13% of a float32 field, and the plain form reads in place."""
    lease = db.lease(conn, "foam-1")[0]
    blob = umag(VALUES)
    assert db.put_field(conn, lease.lease_id, CASE, "case_000", blob) == "ok"

    got = db.case_field(conn, CASE, "case_000")
    plain = gzip.decompress(blob)
    assert got["blob"] == plain and got["bytes"] == len(plain)
    assert got["sha256"] == __import__("hashlib").sha256(plain).hexdigest(), "the hash is of what is stored"
    assert (got["nx"], got["ny"], got["x0"], got["y0"], got["spacing_m"]) == (3, 2, -2.0, -1.0, 2.0)
    assert (got["height_m"], got["coverage"], got["u_ref"], got["deg"], got["umag_p999"]) == (1.75, 0.8, 3.1, 0.0, 5.5)
    assert got["worker_id"] == "foam-1"
    listed = db.case_fields(conn, CASE)
    assert [(f["direction"], f["height_m"]) for f in listed] == [("case_000", 1.75)]
    assert "blob" not in listed[0], "the listing carries no bytes"


def test_a_stale_or_foreign_lease_is_refused_and_nothing_is_stored(conn):
    first = db.lease(conn, "foam-1")[0]
    conn.execute("UPDATE cases SET lease_expires=0 WHERE case_id=?", (CASE,))
    second = db.lease(conn, "foam-2")[0]
    assert db.put_field(conn, first.lease_id, CASE, "case_000", umag(VALUES)) == "gone"
    assert db.put_field(conn, second.lease_id, "v2-other", "case_000", umag(VALUES, case_id="v2-other")) == "gone"
    assert db.put_field(conn, second.lease_id, CASE, "case_000", umag(VALUES),
                        worker_ok=lambda w: w == "someone-else") == "gone"
    assert db.case_fields(conn, CASE) == []


def test_a_field_sent_uncompressed_is_stored_as_it_came(conn):
    lease = db.lease(conn, "foam-1")[0]
    plain = umag(VALUES, raw=True)
    assert db.put_field(conn, lease.lease_id, CASE, "case_000", plain) == "ok"
    assert db.case_field(conn, CASE, "case_000")["blob"] == plain


def test_a_gzip_stream_that_inflates_past_any_field_is_refused_unread(conn):
    """64 MB of gzip may inflate to gigabytes. The stream is cut off at the
    largest container a field can be, rather than inflated and then measured."""
    lease = db.lease(conn, "foam-1")[0]
    bomb = gzip.compress(b"UMAG" + b"\0" * (db._FIELD_RAW_MAX + 4096), compresslevel=1, mtime=0)
    assert len(bomb) < db.FIELD_MAX_BYTES
    out = db.put_field(conn, lease.lease_id, CASE, "case_000", bomb)
    assert out.startswith("invalid:") and "inflates past" in out, out
    truncated = umag(VALUES)[:-6]
    assert db.put_field(conn, lease.lease_id, CASE, "case_000", truncated).startswith("invalid:")
    assert db.case_fields(conn, CASE) == []


def test_a_direction_solved_again_replaces_its_field(conn):
    lease = db.lease(conn, "foam-1")[0]
    assert db.put_field(conn, lease.lease_id, CASE, "case_000", umag(VALUES)) == "ok"
    again = umag([9.0] * 6)
    assert db.put_field(conn, lease.lease_id, CASE, "case_000", again) == "ok"
    assert db.case_field(conn, CASE, "case_000")["blob"] == gzip.decompress(again)
    assert len(db.case_fields(conn, CASE)) == 1


def test_two_heights_are_two_rows_and_the_published_one_is_the_default(conn):
    lease = db.lease(conn, "foam-1")[0]
    assert db.put_field(conn, lease.lease_id, CASE, "case_000", umag(VALUES, height=1.5)) == "ok"
    assert db.put_field(conn, lease.lease_id, CASE, "case_000", umag(VALUES, height=1.75)) == "ok"
    assert [f["height_m"] for f in db.case_fields(conn, CASE)] == [1.5, 1.75]
    assert db.case_field(conn, CASE, "case_000")["height_m"] == 1.75
    assert db.case_field(conn, CASE, "case_000", 1.5)["height_m"] == 1.5
    assert db.case_field(conn, CASE, "case_000", 2.0) is None, "an exact height asked for is exact"


@pytest.mark.parametrize("bad, why", [
    (b"not gzip at all", "gzip"),
    (b"WFLD" + b"\0" * 20, "UMAG"),
    (gzip.compress(b"WFLD" + b"\0" * 20), "UMAG"),
    (gzip.compress(b"UMAG" + struct.pack("<II", 2, 0)), "version"),
    (gzip.compress(b"UMAG" + struct.pack("<II", 1, 3) + b"{}}"), "JSON"),
    (gzip.compress(b"UMAG" + struct.pack("<II", 1, 2) + b"{}"), "format"),
])
def test_a_blob_that_is_not_a_field_is_named_for_what_is_wrong(conn, bad, why):
    lease = db.lease(conn, "foam-1")[0]
    out = db.put_field(conn, lease.lease_id, CASE, "case_000", bad)
    assert out.startswith("invalid:") and why in out, out
    assert db.case_fields(conn, CASE) == []


def test_a_body_that_does_not_match_its_header_is_refused(conn):
    lease = db.lease(conn, "foam-1")[0]
    short = umag(VALUES[:5])                                   # header says 3 x 2
    out = db.put_field(conn, lease.lease_id, CASE, "case_000", short)
    assert out.startswith("invalid:") and "20 bytes" in out and "24" in out, out
    lying = umag(VALUES, direction="case_045")
    assert "case_045" in db.put_field(conn, lease.lease_id, CASE, "case_000", lying)
    assert db.put_field(conn, lease.lease_id, CASE, "mesh", umag(VALUES, direction="mesh")) == "invalid: not a direction name"


def test_the_field_is_served_uncompressed_over_http(client):
    client, CASE, lease_id = client
    blob = umag(VALUES, case_id=CASE)
    r = client.put(f"/v1/cases/{CASE}/fields/case_000", params={"lease_id": lease_id},
                   content=blob, headers={**W, "Content-Type": "application/octet-stream"})
    assert r.status_code == 200 and r.json() == {"ok": True, "bytes": len(blob)}

    listed = client.get(f"/v1/cases/{CASE}/fields", headers=R).json()["fields"]
    assert [(f["direction"], f["height_m"], f["nx"], f["ny"]) for f in listed] == [("case_000", 1.75, 3, 2)]
    assert client.get(f"/v1/cases/{CASE}", headers=R).json()["fields"] == listed, \
        "the case record says which fields it has"

    got = client.get(f"/v1/cases/{CASE}/fields/case_000", headers={**R, "Accept-Encoding": "gzip"})
    assert got.status_code == 200 and got.content == gzip.decompress(blob)
    assert got.headers["content-type"].startswith("application/octet-stream")
    assert "content-encoding" not in got.headers, "float32 is not worth gzipping on the way out either"
    assert got.headers["x-field-height-m"] == "1.75"
    assert got.headers["cache-control"] == "private, no-cache", "a field can be replaced, so the browser must ask"
    raw = got.content
    hlen = struct.unpack("<I", raw[8:12])[0]
    vals = struct.unpack("<6f", raw[12 + hlen:])
    assert vals[:2] == (1.0, 2.0) and math.isnan(vals[2]) and vals[3:] == (4.0, 5.5, 0.0)

    again = client.get(f"/v1/cases/{CASE}/fields/case_000", headers={**R, "If-None-Match": got.headers["etag"]})
    assert again.status_code == 304
    weak = client.get(f"/v1/cases/{CASE}/fields/case_000", headers={**R, "If-None-Match": "W/" + got.headers["etag"]})
    assert weak.status_code == 304, "a cache that weakened the tag still revalidates"
    assert client.get(f"/v1/cases/{CASE}/fields/case_045", headers=R).status_code == 404


def test_write_scope_is_needed_to_put_and_a_lost_lease_answers_409(client):
    client, CASE, lease_id = client
    blob = umag(VALUES, case_id=CASE)
    assert client.put(f"/v1/cases/{CASE}/fields/case_000", params={"lease_id": lease_id},
                      content=blob, headers=R).status_code in (401, 403), "read scope cannot write"
    assert client.put(f"/v1/cases/{CASE}/fields/case_000", params={"lease_id": "nope"},
                      content=blob, headers=W).status_code == 409
    assert client.put(f"/v1/cases/{CASE}/fields/case_000", params={"lease_id": lease_id},
                      content=b"junk", headers=W).status_code == 422
    assert client.put(f"/v1/cases/{CASE}/fields/case_000", params={"lease_id": lease_id},
                      content=b"", headers=W).status_code == 422


def test_a_body_past_the_limit_is_413_before_it_is_looked_at(client, monkeypatch):
    monkeypatch.setattr(db, "FIELD_MAX_BYTES", 100)
    client, CASE, lease_id = client
    r = client.put(f"/v1/cases/{CASE}/fields/case_000", params={"lease_id": lease_id},
                   content=b"x" * 101, headers=W)
    assert r.status_code == 413


def test_storage_reports_the_fields_table(client):
    client, CASE, lease_id = client
    client.put(f"/v1/cases/{CASE}/fields/case_000", params={"lease_id": lease_id},
               content=umag(VALUES, case_id=CASE), headers=W)
    tables = {t["name"]: t for t in client.get("/v1/storage", headers=R).json()["tables"]}
    assert tables["case_fields"]["rows"] == 1


def test_a_field_stored_gzip_wrapped_before_is_still_served_as_it_is(conn, tmp_path):
    """Rows from before fields were kept uncompressed stay as they were; the
    reader tells them apart by the first two bytes (the dashboard does)."""
    lease = db.lease(conn, "foam-1")[0]
    assert db.put_field(conn, lease.lease_id, CASE, "case_000", umag(VALUES)) == "ok"
    old = umag([7.0] * 6)
    conn.execute("UPDATE case_fields SET blob = ?, bytes = ? WHERE case_id = ?", (old, len(old), CASE))
    got = db.case_field(conn, CASE, "case_000")
    assert got["blob"] == old and got["blob"][:2] == b"\x1f\x8b"


# -- the frontal area index of each field's direction ---------------------------------

# The node's urban_form.lambda_f_by_direction, keyed like z0_by_direction (wind FROM).
LAMBDA_F = {"000": 0.24, "011.25": 0.25, "045": 0.31, "090": 0.21, "180": 0.24, "225": 0.31}


def _put(client, case_id, lease_id, name, deg):
    r = client.put(f"/v1/cases/{case_id}/fields/{name}", params={"lease_id": lease_id},
                   content=umag(VALUES, direction=name, case_id=case_id, deg=deg),
                   headers={**W, "Content-Type": "application/octet-stream"})
    assert r.status_code == 200, r.text


def _site(client, case_id, lease_id, urban_form):
    r = client.post("/v1/telemetry", json={"lease_id": lease_id, "case_id": case_id, "kind": "site",
                                           "data": {"urban_form": urban_form}}, headers=W)
    assert r.status_code == 200, r.text


def test_each_field_carries_the_frontal_area_index_of_its_own_direction(client):
    """The one urban column that depends on the wind direction, hung on the field
    solved for that direction -- matched by ANGLE ("045" is 45.0), never by the
    field's name, and never the nearest bearing: 30 degrees is no key here, and
    its neighbours' values would answer a different wind."""
    client, case_id, lease_id = client
    _site(client, case_id, lease_id, {"lambda_f_min": 0.21, "lambda_f_max": 0.31, "lambda_f_by_direction": LAMBDA_F})
    for name, deg in (("case_045", 45.0), ("case_090", 90.0), ("case_030", 30.0)):
        _put(client, case_id, lease_id, name, deg)

    for fields in (client.get(f"/v1/cases/{case_id}", headers=R).json()["fields"],
                   client.get(f"/v1/cases/{case_id}/fields", headers=R).json()["fields"]):
        assert {f["direction"]: f["lambda_f"] for f in fields} == {"case_030": None, "case_045": 0.31, "case_090": 0.21}


def test_a_site_reported_before_the_frontal_area_existed_leaves_its_fields_without_one(client):
    """Null, not zero: zero is a site with no buildings."""
    client, case_id, lease_id = client
    _site(client, case_id, lease_id, {"bcr": 0.3})
    _put(client, case_id, lease_id, "case_000", 0.0)
    fields = client.get(f"/v1/cases/{case_id}/fields", headers=R).json()["fields"]
    assert [f["lambda_f"] for f in fields] == [None]
    assert client.get("/v1/cases/v2-nonesuch/fields", headers=R).json() == {"case_id": "v2-nonesuch", "fields": []}


def test_the_frontal_area_table_is_read_like_every_urban_column():
    """Telemetry first, the completion metrics second; a key that is no bearing or
    a value that is no number is dropped, not fatal; bearings wrap."""
    tel = {"site": {"urban_form": {"lambda_f_by_direction": {"045": 0.3}}}}
    met = {"urban_form": {"lambda_f_by_direction": {"045": 0.9, "090": 0.8}}}
    assert dataset.lambda_f_by_direction(tel, met) == {45.0: 0.3}
    assert dataset.lambda_f_by_direction({}, met) == {45.0: 0.9, 90.0: 0.8}
    assert dataset.lambda_f_by_direction({"site": "garbage"}, {"urban_form": []}) == {}
    odd = {"x": 1.0, "nan": 0.5, "090": "0.2", "180": True, "270": 0.1}
    assert dataset.lambda_f_by_direction({"site": {"urban_form": {"lambda_f_by_direction": odd}}}, {}) == {270.0: 0.1}
    assert dataset.lambda_f_at({0.0: 0.4}, 360.0) == 0.4
    assert dataset.lambda_f_at({348.75: 0.4}, -11.25) == 0.4
    assert dataset.lambda_f_at({45.0: 0.4}, None) is None
    assert dataset.lambda_f_at({}, 45.0) is None


def test_the_dashboard_reads_both_forms():
    src = (pathlib.Path(__file__).resolve().parents[1] / "casebroker" / "static" / "dashboard.html").read_text(encoding="utf-8")
    start = src.index("async function wfDecodeUmag(buf)")
    body = src[start:src.index("\n  }\n", start)]
    assert "bytes[0] === 0x1f && bytes[1] === 0x8b" in body, "gzip only when the bytes say gzip"


# -- backfill: the field of a done case, from the archive its node still holds --------------

def test_a_done_case_without_a_field_is_backfilled_once_and_never_over_a_solves_own(tmp_path):
    c = db.connect(str(tmp_path / "b.sqlite"))
    db.add_cases(c, [_case()])
    lease = db.lease(c, "foam-1")[0]
    assert db.backfill_field(c, CASE, "case_000", umag([1.0] * 6)) == "not_done", \
        "a case in flight sends its fields under its lease"
    assert db.put_field(c, lease.lease_id, CASE, "case_001", umag([2.0] * 6, direction="case_001")) == "ok"
    assert db.complete(c, lease.lease_id, f"file:///done/{CASE}.tar.gz", "ab" * 32, 10, {}) is True

    mine = lambda w: w == "foam-1"                                  # noqa: E731
    other = lambda w: w == "cod-9"                                  # noqa: E731
    assert db.backfill_field(c, CASE, "case_000", umag([1.0] * 6), may_act_as=other) == "forbidden"
    assert db.backfill_field(c, CASE, "case_000", umag([1.0] * 6), may_act_as=mine) == "ok"
    assert db.backfill_field(c, CASE, "case_000", umag([1.0] * 6), may_act_as=mine) == "exists"
    assert db.backfill_field(c, CASE, "case_001", umag([9.0] * 6, direction="case_001")) == "exists", \
        "the solve's own field is never replaced"
    assert db.backfill_field(c, "v2-nobody", "case_000", umag([1.0] * 6, case_id="v2-nobody")) == "no_case"
    assert db.backfill_field(c, CASE, "case_002", umag([1.0] * 6, direction="case_009")).startswith("invalid")
    got = {f["direction"]: f for f in db.case_fields(c, CASE)}
    assert sorted(got) == ["case_000", "case_001"] and got["case_000"]["worker_id"] == "foam-1"
    events = [r["detail"] for r in c.execute("SELECT detail FROM events WHERE case_id=? AND event='field_stored'", (CASE,))]
    assert any("backfilled from the archive" in e for e in events)


def test_the_machine_that_shipped_a_direction_may_backfill_it_too(tmp_path):
    # A continued case: foam-2 finished it, but cod-1 solved case_000 and holds its archive.
    c = db.connect(str(tmp_path / "b.sqlite"))
    db.add_cases(c, [_case()])
    first = db.lease(c, "cod-1")[0]
    mesh = "aa" * 32
    assert db.report_part(c, first.lease_id, CASE, "mesh", f"{CASE}.mesh.tar.gz", mesh, 10) == "ok"
    assert db.report_part(c, first.lease_id, CASE, "case_000", f"{CASE}.case_000.tar.gz", "bb" * 32, 10, mesh) == "ok"
    db.release(c, first.lease_id)
    second = db.lease(c, "foam-2")[0]
    assert db.complete(c, second.lease_id, f"file:///done/{CASE}.tar.gz", "ab" * 32, 10, {}) is True
    assert db.backfill_field(c, CASE, "case_000", umag([1.0] * 6), may_act_as=lambda w: w == "cod-1") == "ok"
    assert db.backfill_field(c, CASE, "case_003", umag([1.0] * 6, direction="case_003"),
                             may_act_as=lambda w: w == "cod-1") == "forbidden", "not a direction it shipped"


def test_the_route_answers_as_a_node_reads_it(tmp_path, monkeypatch):
    monkeypatch.setenv("CASEBROKER_PARTS_RESERVE_GB", "0")
    c = TestClient(create_app(db_path=str(tmp_path / "r.sqlite"), tokens=["w"], readonly_tokens=["r"],
                              parts_dir=str(tmp_path / "parts")))
    assert c.post("/v1/cases", headers=W, json=[{"lat": 33.8, "lon": -84.4, "recipe": V4, "city_cluster": "atl"}]).status_code == 200
    lease = c.post("/v1/lease", headers=W, json={"worker_id": "foam-1"}).json()[0]
    case = lease["case_id"]
    put = lambda d, body, h=W: c.put(f"/v1/cases/{case}/fields/{d}/backfill", headers=h, content=body)  # noqa: E731
    blob = umag([1.0] * 6, case_id=case)
    assert put("case_000", blob).status_code == 409, "not done yet: fields go under the lease"
    r = c.post("/v1/complete", headers=W, json={"lease_id": lease["lease_id"], "case_id": case,
                                                 "result_uri": f"file:///done/{case}.tar.gz", "metrics": {}})
    assert r.status_code == 200, r.text
    assert put("case_000", blob).status_code == 200
    assert put("case_000", blob).status_code == 409, "held: never replaced"
    assert put("case_001", b"").status_code == 422
    assert put("case_000", blob, R).status_code in (401, 403), "write scope"
    assert c.put("/v1/cases/v2-nobody/fields/case_000/backfill", headers=W,
                 content=umag([1.0] * 6, case_id="v2-nobody")).status_code == 404
    got = c.get(f"/v1/cases/{case}/fields", headers=R).json()["fields"]
    assert [f["direction"] for f in got] == ["case_000"]
    wanted = c.post("/v1/parts/wanted", headers=W, json={"case_ids": [case]}).json()
    assert wanted["cases"][case]["fields"] == ["case_000"], "what a sweeping node backfills is the rest"


# -- re-probe: the same solution sampled again with cellPointWallModified -------------------
#
# Eddy3D's v9 nodes sampled the 1.75 m surface with cellPoint, which leaves thin slow lines
# along every cell plane on sloped ground; 1.21.1 samples with cellPointWallModified and
# says so in the header. reprobe_case.py samples the direction parts the broker holds again,
# and this is the one way such a field replaces what a solve stored.

CPWM = {"interpolation": "cellPointWallModified", "source": "eddy3d-reprobe"}
REPROBED = [1.1, 2.2, float("nan"), 4.4, 5.9, 0.3]       # VALUES' NaN where VALUES has it
PW = "a-sufficiently-long-passphrase"


def _sha(blob: bytes) -> str:
    """The sha256 the broker keeps: of the container, without the gzip."""
    return hashlib.sha256(gzip.decompress(blob) if blob[:2] == b"\x1f\x8b" else blob).hexdigest()


def _solved(c, values=VALUES, **extra):
    """A case whose node stored case_000 under its lease, as v9 nodes did: no scheme named."""
    lease = db.lease(c, "foam-1")[0]
    assert db.put_field(c, lease.lease_id, CASE, "case_000", umag(values, **extra)) == "ok"
    return db.case_field(c, CASE, "case_000")


def _reprobed(c):
    return [dict(r) for r in c.execute(
        "SELECT worker_id, detail FROM events WHERE case_id=? AND event='field_reprobed'", (CASE,))]


def test_a_reprobe_replaces_an_old_field_and_the_event_keeps_both_hashes(conn):
    old = _solved(conn)
    new = umag(REPROBED, **CPWM)
    outcome, info = db.reprobe_field(conn, CASE, "case_000", new, by="ada")
    assert outcome == "ok", outcome
    assert info == {"replaced_sha256": old["sha256"], "replaced_bytes": old["bytes"],
                    "replaced_interpolation": None, "sha256": _sha(new), "bytes": len(gzip.decompress(new))}
    got = db.case_field(conn, CASE, "case_000")
    assert got["blob"] == gzip.decompress(new), "stored uncompressed, as every field"
    assert (got["worker_id"], got["reported_at"]) == (old["worker_id"], old["reported_at"]), \
        "still the solve's field: its worker and its time"
    assert got["umag_max"] == pytest.approx(5.9) and old["umag_max"] == pytest.approx(5.5), \
        "the statistics follow the bytes"
    assert len(db.case_fields(conn, CASE)) == 1, "replaced, not added beside"
    (event,) = _reprobed(conn)
    assert event["worker_id"] == "ada"
    assert old["sha256"] in event["detail"] and info["sha256"] in event["detail"]


def test_a_lattice_read_back_from_a_float4_column_is_still_the_same_lattice(conn):
    _solved(conn, x0=-503.1)
    # What Postgres hands back for a REAL column: -503.1 as a 32-bit float, ~2e-5 off.
    conn.execute("UPDATE case_fields SET x0=?", (struct.unpack("<f", struct.pack("<f", -503.1))[0],))
    outcome, _ = db.reprobe_field(conn, CASE, "case_000", umag(REPROBED, x0=-503.1, **CPWM), by="ada")
    assert outcome == "ok", outcome


def test_the_same_bytes_again_are_unchanged_and_a_second_reprobe_is_refused(conn):
    _solved(conn)
    new = umag(REPROBED, **CPWM)
    assert db.reprobe_field(conn, CASE, "case_000", new, by="ada")[0] == "ok"
    outcome, info = db.reprobe_field(conn, CASE, "case_000", new, by="ada")
    assert outcome == "unchanged" and info["replaced_sha256"] == info["sha256"], "a retry whose answer was lost"
    other = umag([9.0, 9.0, float("nan"), 9.0, 9.0, 9.0], **CPWM)
    outcome, _ = db.reprobe_field(conn, CASE, "case_000", other, by="ada")
    assert outcome == "already: the stored field was sampled with cellPointWallModified", outcome
    assert db.case_field(conn, CASE, "case_000")["blob"] == gzip.decompress(new)
    assert len(_reprobed(conn)) == 1


@pytest.mark.parametrize("stored, expected", [
    (None, "ok"),
    ("cellPoint", "ok"),
    ("cellPointWallModified", "already: the stored field was sampled with cellPointWallModified"),
    ("cell", "already: the stored field says it was sampled with 'cell'"),
])
def test_what_the_stored_field_says_it_was_sampled_with_decides(conn, stored, expected):
    """Nothing (every build before Eddy3D 1.21.1) or cellPoint (a field backfilled from an
    old archive names the scheme its case's dictionary held) is replaced; nothing else is."""
    old = _solved(conn, **({} if stored is None else {"interpolation": stored}))
    outcome, info = db.reprobe_field(conn, CASE, "case_000", umag(REPROBED, **CPWM), by="ada")
    assert outcome.startswith(expected), outcome
    assert info["replaced_interpolation"] == stored
    if expected != "ok":
        assert db.case_field(conn, CASE, "case_000")["sha256"] == old["sha256"]


@pytest.mark.parametrize("extra, why", [
    ({}, "sampled with None"),
    ({"interpolation": "cellPoint", "source": "eddy3d-reprobe"}, "sampled with 'cellPoint'"),
    ({"interpolation": "cellPointWallModified"}, "its source is None"),
    ({"interpolation": "cellPointWallModified", "source": "eddy3d-native"}, "its source is 'eddy3d-native'"),
])
def test_a_field_that_does_not_say_it_is_a_reprobe_is_refused(conn, extra, why):
    old = _solved(conn)
    outcome, info = db.reprobe_field(conn, CASE, "case_000", umag(REPROBED, **extra), by="ada")
    assert outcome.startswith("not_reprobe:") and why in outcome, outcome
    assert info == {} and db.case_field(conn, CASE, "case_000")["sha256"] == old["sha256"]


@pytest.mark.parametrize("change, why", [
    ({"nx": 6, "ny": 1}, "nx is 6 here and 3"),
    ({"x0": 0.0}, "x0 is 0 here and -2"),
    ({"spacing_m": 1.0}, "spacing_m is 1 here and 2"),
    ({"deg": 11.25}, "the bearing is 11.25 here and 0"),
])
def test_a_reprobe_on_another_lattice_is_refused(conn, change, why):
    old = _solved(conn)
    outcome, _ = db.reprobe_field(conn, CASE, "case_000", umag(REPROBED, **{**CPWM, **change}), by="ada")
    assert outcome.startswith("differs:") and why in outcome, outcome
    assert db.case_field(conn, CASE, "case_000")["sha256"] == old["sha256"]


def test_a_reprobe_with_another_nan_pattern_samples_another_surface(conn):
    """Two samplings of one surface differ in their values only: a point that gains or
    loses its value means another case's field, or another crop of the terrain."""
    old = _solved(conn)
    shifted = [1.1, float("nan"), 3.3, 4.4, 5.9, 0.3]
    outcome, _ = db.reprobe_field(conn, CASE, "case_000", umag(shifted, **CPWM), by="ada")
    assert outcome.startswith("differs: 2 of 6 points"), outcome
    assert db.case_field(conn, CASE, "case_000")["sha256"] == old["sha256"]


def test_a_reprobe_needs_a_stored_field_to_replace(conn):
    _solved(conn)
    nobody = umag(REPROBED, case_id="v2-nobody", **CPWM)
    assert db.reprobe_field(conn, "v2-nobody", "case_000", nobody)[0] == "no_case"
    assert db.reprobe_field(conn, CASE, "case_001", umag(REPROBED, direction="case_001", **CPWM))[0] == "no_field", \
        "a missing field is backfilled, not re-probed"
    assert db.reprobe_field(conn, CASE, "case_000", umag(REPROBED, height=1.5, **CPWM))[0] == "no_field", \
        "a field at another height is another field"
    assert db.reprobe_field(conn, CASE, "mesh", umag(REPROBED, direction="mesh", **CPWM))[0].startswith("invalid")
    assert db.reprobe_field(conn, CASE, "case_000", umag(REPROBED, direction="case_009", **CPWM))[0] \
        .startswith("invalid")
    assert db.reprobe_field(conn, CASE, "case_000", b"not a field")[0].startswith("invalid")


def test_a_header_height_a_rounding_away_replaces_the_stored_row_not_one_beside_it(conn):
    """The row's key is (case, direction, height) to the bit; the lookup allows 1e-6 m.
    A replacement keyed on the header's own height would add a second 1.75 m field."""
    _solved(conn)
    outcome, _ = db.reprobe_field(conn, CASE, "case_000", umag(REPROBED, height=1.75 + 1e-9, **CPWM), by="ada")
    assert outcome == "ok", outcome
    (only,) = db.case_fields(conn, CASE)
    assert only["height_m"] == 1.75 and only["umag_max"] == pytest.approx(5.9)


def test_a_dry_run_checks_everything_and_stores_nothing(conn):
    old = _solved(conn)
    outcome, info = db.reprobe_field(conn, CASE, "case_000", umag(REPROBED, **CPWM), by="ada", dry_run=True)
    assert outcome == "ok" and info["replaced_sha256"] == old["sha256"]
    assert db.case_field(conn, CASE, "case_000")["sha256"] == old["sha256"] and _reprobed(conn) == []
    outcome, _ = db.reprobe_field(conn, CASE, "case_000", umag([1.0] * 6, **CPWM), by="ada", dry_run=True)
    assert outcome.startswith("differs:"), "a dry run refuses what the real one would"


def test_a_field_stored_gzip_wrapped_is_replaced_like_any_other(conn):
    """Rows from before 0.28.0 hold the gzip stream the node sent."""
    _solved(conn)
    gz = umag(VALUES)
    conn.execute("UPDATE case_fields SET blob = ?, bytes = ? WHERE case_id = ?", (gz, len(gz), CASE))
    outcome, info = db.reprobe_field(conn, CASE, "case_000", umag(REPROBED, **CPWM), by="ada")
    assert outcome == "ok" and info["replaced_bytes"] == len(gz), outcome
    assert db.case_field(conn, CASE, "case_000")["blob"][:4] == b"UMAG"


def test_the_reprobe_route_is_an_admins(tmp_path):
    """Admin only: it replaces what a solve stored, and the replaced bytes are not kept."""
    app = create_app(db_path=str(tmp_path / "rp.sqlite"), tokens=["w"], readonly_tokens=["r"])
    side = db.connect(app.state.db_path)
    for name, role in (("ada", "admin"), ("opal", "operator"), ("vic", "viewer")):
        db.create_user(side, name, auth.hash_password(PW), role=role)
    node = TestClient(app)
    r = node.post("/v1/cases", headers=W, json=[{"lat": 33.8, "lon": -84.4, "recipe": V4, "city_cluster": "atl"}])
    assert r.status_code == 200, r.text
    lease = node.post("/v1/lease", headers=W, json={"worker_id": "foam-1"}).json()[0]
    case = lease["case_id"]
    old = umag(VALUES, case_id=case)
    r = node.put(f"/v1/cases/{case}/fields/case_000", headers=W, params={"lease_id": lease["lease_id"]}, content=old)
    assert r.status_code == 200, r.text

    def logged_in(name):
        c = TestClient(app)
        assert c.post("/v1/auth/login", json={"username": name, "password": PW}).status_code == 200
        return c

    url = f"/v1/cases/{case}/fields/case_000/reprobe"
    new = umag(REPROBED, case_id=case, **CPWM)
    assert node.put(url, headers=W, content=new).status_code == 401, "a machine token is not enough"
    assert logged_in("opal").put(url, content=new).status_code == 403, "nor an operator"
    assert logged_in("vic").put(url, content=new).status_code == 403
    admin = logged_in("ada")
    r = admin.put(url, params={"dry_run": "true"}, content=new)
    assert r.status_code == 200 and r.json()["dry_run"] is True, r.text
    assert node.get(f"/v1/cases/{case}/fields/case_000", headers=R).content == gzip.decompress(old)

    r = admin.put(url, content=new)
    assert r.status_code == 200, r.text
    got = r.json()
    assert (got["unchanged"], got["replaced_sha256"], got["sha256"]) == (False, _sha(old), _sha(new))
    assert got["replaced_interpolation"] is None
    assert node.get(f"/v1/cases/{case}/fields/case_000", headers=R).content == gzip.decompress(new)
    assert admin.put(url, content=new).json()["unchanged"] is True, "a retry is safe"
    assert admin.put(url, content=umag([9.0] * 6, case_id=case, **CPWM)).status_code == 409
    assert admin.put(url, content=umag(REPROBED, case_id=case)).status_code == 422, "it says it is no re-probe"
    assert admin.put(url, content=b"").status_code == 422
    one = umag(REPROBED, case_id=case, direction="case_001", **CPWM)
    assert admin.put(f"/v1/cases/{case}/fields/case_001/reprobe", content=one).status_code == 404
    nobody = umag(REPROBED, case_id="v2-nobody", **CPWM)
    assert admin.put("/v1/cases/v2-nobody/fields/case_000/reprobe", content=nobody).status_code == 404

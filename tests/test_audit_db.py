"""What the 2026-12 audit found in db.py, one test per fix."""
from __future__ import annotations

import json
import pathlib
import struct
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from casebroker import db, ids  # noqa: E402

V4, V5 = "cyl-1008/of12-v4", "cyl-1008/of12-v5"
A, B = "1.14.0.827+aaaaaaaa", "1.14.0.827+bbbbbbbb"
T0 = 1_800_000_000


def _case(case_id: str, recipe: str = V4, lat: float = 1.0, **extra) -> dict:
    return {"case_id": case_id, "spec": {"lat": lat, "lon": 2.0, "recipe": recipe},
            "recipe": recipe, "city_cluster": "x", "split": "train", **extra}


@pytest.fixture()
def conn(tmp_path):
    return db.connect(str(tmp_path / "audit.sqlite"))


def test_a_second_kill_switch_in_a_row_does_not_block_the_whole_fleet(conn):
    db.set_target(conn, A, now=T0)
    db.set_target(conn, B, now=T0 + 1)
    assert db.roll_back(conn, block=True, now=T0 + 2) == A
    # Back would be B, which is blocked: refused, and A is NOT blocked as well.
    with pytest.raises(ValueError, match="blocked"):
        db.roll_back(conn, block=True, now=T0 + 3)
    with pytest.raises(ValueError, match="blocked"):
        db.set_target(conn, B, now=T0 + 4)
    got = db.list_releases(conn, now=T0 + 5)
    assert (got["target_build"], got["blocked_builds"]) == (A, [B])


def test_the_build_a_rollback_returns_to_cannot_be_deleted(conn):
    db.set_target(conn, A, now=T0)
    db.set_target(conn, B, now=T0 + 1)
    assert "rollback returns to" in db.release_in_use(conn, A, now=T0 + 2)


def test_a_purged_case_added_again_starts_with_nothing(conn):
    db.add_cases(conn, [_case("c1")])
    lease = db.lease(conn, "w")[0]
    sha = "a1" * 32
    assert db.report_part(conn, lease.lease_id, "c1", "mesh", "c1.mesh.tar.gz", sha, 100, sha) == "ok"
    db.record_blob(conn, "c1", "mesh", sha, 100)
    conn.execute("INSERT INTO case_fields (case_id, direction, height_m, nx, ny, x0, y0, spacing_m,"
                 " sha256, bytes, blob, reported_at) VALUES ('c1','case_000',1.75,1,1,0,0,1,'s',4,x'00',0)")
    conn.execute("INSERT INTO case_artifacts (case_id, kind, location, sha256, received_at)"
                 " VALUES ('c1','archive','somewhere','s',0)")
    assert db.complete(conn, lease.lease_id, "file:///c1.tar.gz")

    assert db.purge_cases(conn, recipe=V4, expect=1)["deleted"] == 1
    for table in ("case_parts", "case_blobs", "case_fields", "case_artifacts"):
        assert conn.execute(f"SELECT COUNT(*) n FROM {table}").fetchone()["n"] == 0, table
    db.add_cases(conn, [_case("c1")])
    assert db.lease(conn, "w2")[0].parts == ()


def test_a_respecced_case_still_waits_for_the_case_it_is_built_on(conn):
    db.add_cases(conn, [_case("S"), _case("M", lat=5.0, needs_case="S"), _case("carries-v5", V5, lat=9.0)])
    assert db.respec_cases(conn, V5, case_ids=["M"], dry_run=False)["moved"] == 1
    new = ids.case_id(5.0, 2.0, V5)
    assert db.get_case(conn, new)["needs_case"] == "S"
    assert new not in [g.case_id for g in db.lease(conn, "w", 10)]


def test_a_heartbeat_is_one_transaction_and_keeps_500_characters_of_detail(conn):
    db.add_cases(conn, [_case("c1")])
    lease = db.lease(conn, "w")[0]
    seen: list[str] = []
    conn.set_trace_callback(seen.append)
    assert db.heartbeat(conn, lease.lease_id, detail="x" * 2000)
    assert not db.heartbeat(conn, "no-such-lease")
    conn.set_trace_callback(None)
    assert [s for s in seen if s.startswith(("BEGIN", "COMMIT", "ROLLBACK"))] == [
        "BEGIN IMMEDIATE", "COMMIT", "BEGIN IMMEDIATE", "ROLLBACK"]
    assert not conn.in_transaction
    stored = conn.execute("SELECT detail FROM events WHERE event='progress'").fetchone()["detail"]
    assert len(stored) == 500


@pytest.mark.parametrize("bad", ['"nx":Infinity', '"nx":1,"x0":NaN', '"nx":1,"x0":1' + "0" * 400,
                                 '"nx":1,"height_m":Infinity'])
def test_a_field_header_with_a_non_finite_grid_is_invalid_not_a_crash(bad):
    header = ('{"format":"umag/1","case_id":"c","direction":"case_000","ny":1,"y0":0,'
              '"spacing_m":1,"height_m":1.75,"x0":0,%s}' % bad).encode()
    blob = b"UMAG" + struct.pack("<II", 1, len(header)) + header + b"\0" * 4
    with pytest.raises(ValueError):
        db.decode_umag(blob)


def test_solve_reports_cannot_grow_a_series_past_the_field_cap(conn):
    db.add_cases(conn, [_case("c1")])
    for i in range(3):       # each report names a fresh set of fields
        res = {"f%d_%d" % (i, k): 0.1 for k in range(db.RESIDUAL_MAX_FIELDS)}
        db._note_solve_report(conn, "c1", {"current": "case_000", "iteration": i + 1, "residuals": res},
                              "w", T0 + i)
    series = json.loads(conn.execute("SELECT series FROM case_residuals").fetchone()["series"])
    assert len(series["fields"]) == db.RESIDUAL_MAX_FIELDS
    assert all(len(col) == 3 for col in series["fields"].values())

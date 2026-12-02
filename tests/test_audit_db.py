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


# -- the small ones ---------------------------------------------------------------

def test_a_target_change_that_fails_half_way_changes_nothing(conn, monkeypatch):
    db.set_target(conn, A, now=T0)
    db.set_target(conn, B, now=T0 + 1)
    real = db._set_setting

    def fails_on_target(c, key, *a, **kw):
        if key == "target_build":
            raise RuntimeError("the session dropped")
        real(c, key, *a, **kw)

    monkeypatch.setattr(db, "_set_setting", fails_on_target)
    with pytest.raises(RuntimeError):
        db.set_target(conn, "1.14.0.827+cccccccc", now=T0 + 2)
    assert not conn.in_transaction
    assert (db._setting(conn, "target_build"), db._setting(conn, "previous_target")) == (B, A)


def test_a_pairing_resolved_meanwhile_is_not_overwritten(conn, monkeypatch):
    db.create_pairing(conn, "CODE-1", "node-1", "h" * 64, now=T0)

    def denied_meanwhile(c, *a, **kw):      # the other operator's deny, landing first
        c.execute("UPDATE pairings SET status='denied' WHERE user_code='CODE-1'")

    monkeypatch.setattr(db, "create_worker_token", denied_meanwhile)
    assert db.resolve_pairing(conn, "CODE-1", True, "ada", now=T0 + 1) != "approved"
    assert not conn.in_transaction


def test_heal_opens_no_transaction_for_a_case_it_cannot_complete(conn):
    db.add_cases(conn, [_case("c1")])
    lease = db.lease(conn, "w")[0]
    mesh, archive = "a1" * 32, "b2" * 32
    assert db.report_part(conn, lease.lease_id, "c1", "mesh", "c1.mesh.tar.gz", mesh, 100, mesh) == "ok"
    conn.execute("UPDATE cases SET state='done', result_sha256=? WHERE case_id='c1'", (archive.upper(),))
    blob = "INSERT INTO case_blobs (case_id, part, sha256, bytes, stored_at) VALUES ('c1',?,?,5,0)"
    conn.execute(blob, (db.BLOB_ARCHIVE, archive))
    seen: list[str] = []
    conn.set_trace_callback(seen.append)
    assert db.heal_blob_receipts(conn, ["c1"], now=T0) == []       # the mesh is not held
    conn.set_trace_callback(None)
    assert not [s for s in seen if s.startswith("BEGIN")]
    conn.execute(blob, ("mesh", mesh))
    assert db.heal_blob_receipts(conn, ["c1"], now=T0) == ["c1"]
    assert db.heal_blob_receipts(conn, ["c1"], now=T0) == []


def test_parts_wanted_counts_a_field_as_held_across_the_height_band(conn):
    db.add_cases(conn, [_case("c1")])
    for height in (1.74, 1.76):
        conn.execute("INSERT INTO case_fields (case_id, direction, height_m, nx, ny, x0, y0, spacing_m,"
                     " sha256, bytes, blob, reported_at) VALUES ('c1','case_000',?,1,1,0,0,1,'s',4,x'00',0)",
                     (height,))
    assert db.parts_wanted(conn, ["c1"])["c1"]["fields"] == ["case_000"]


def test_status_reads_every_workers_progress_in_one_query(conn):
    import time
    now = int(time.time())          # status() lists workers by the wall clock
    db.add_cases(conn, [_case("c1"), _case("c2", lat=2.0)])
    for w in ("w1", "w2"):
        lease = db.lease(conn, w, now=now - 5000)[0]
        db.heartbeat(conn, lease.lease_id, 3600, "solve 0/8 dirs · iter 0/2000", now=now - 4000)
        db.heartbeat(conn, lease.lease_id, 3600, "solve 2/8 dirs · iter 0/2000", now=now - 2000)
    seen: list[str] = []
    conn.set_trace_callback(seen.append)
    workers = db.status(conn, now=now)["workers"]
    conn.set_trace_callback(None)
    assert [w["current_eta"]["fraction"] for w in workers] == [0.25, 0.25]
    assert len([s for s in seen if s.startswith("SELECT case_id, ts, detail FROM events")]) == 1
    assert not [s for s in seen if s.startswith("SELECT ts, detail FROM events")]


def test_a_spent_case_ahead_in_the_queue_does_not_hide_the_work_behind_it(conn):
    db.add_cases(conn, [_case("spent", priority=1, max_attempts=1), _case("c2", lat=2.0, priority=2)])
    assert db.lease(conn, "w0", lease_seconds=1, now=T0)[0].case_id == "spent"
    got = db.lease(conn, "w1", now=T0 + 10)      # its lease expired and its one attempt is used
    assert [g.case_id for g in got] == ["c2"]
    assert db.get_case(conn, "spent")["state"] == "quarantined"


def _umag_header(**extra) -> bytes:
    header = json.dumps({"format": "umag/1", "case_id": "c", "direction": "case_000", "nx": 1, "ny": 1,
                         "x0": 0, "y0": 0, "spacing_m": 1, "height_m": 1.75, **extra}).encode()
    return b"UMAG" + struct.pack("<II", 1, len(header)) + header + b"\0" * 4


def test_a_field_header_value_no_float4_holds_is_invalid_or_dropped():
    with pytest.raises(ValueError):
        db.decode_umag(_umag_header(x0=1e300))
    got = db.decode_umag(_umag_header(u_ref=1e300, coverage=0.5))
    assert (got["u_ref"], got["coverage"]) == (None, 0.5)


def test_an_outage_is_recorded_on_a_push_subscription_without_counting(conn):
    conn.execute("INSERT INTO push_subscriptions (endpoint, p256dh, auth, subscriber_kind, subscriber,"
                 " events, created_at) VALUES ('e','k','a','user','ada','[]',0)")
    for _ in range(3):
        assert db.note_push_delivery(conn, "e", error="503", drop_after=2, count=False) == "failed"
    row = conn.execute("SELECT failures, last_error FROM push_subscriptions").fetchone()
    assert (row["failures"], row["last_error"]) == (0, "503")


def test_a_header_value_too_small_for_a_float4_is_stored_as_zero():
    # Postgres answers "out of range for type real" for 1e-300 as it does for 1e300.
    h = db.decode_umag(_umag_header(x0=1e-300, deg=-1e-300))
    assert h["x0"] == 0.0 and h["deg"] == 0.0
    with pytest.raises(ValueError, match="spacing_m"):
        db.decode_umag(_umag_header(spacing_m=1e-300))


def test_blocking_the_target_is_refused_in_the_same_step_that_reads_it(conn):
    db.register_release(conn, "b1", "linux-x64", "f", "a" * 64, None)
    db.set_target(conn, "b1")
    with pytest.raises(ValueError, match="fleet's target"):
        db.set_blocked_builds(conn, ["b0", "b1"])
    assert db.get_settings(conn).get("blocked_builds") is None
    db.set_blocked_builds(conn, ["b0", "b0"])
    assert json.loads(db.get_settings(conn)["blocked_builds"]) == ["b0"]

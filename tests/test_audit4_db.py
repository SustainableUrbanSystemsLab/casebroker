"""The third 2026-12 audit's findings in db.py, one test per fix."""
from __future__ import annotations

import pathlib
import sys
import time

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from casebroker import db  # noqa: E402
from test_case_fields import VALUES, umag  # noqa: E402

V4 = "cyl-1008/of12-v4"
T0 = 1_800_000_000


def _case(case_id: str) -> dict:
    return {"case_id": case_id, "spec": {"lat": 1.0, "lon": 2.0, "recipe": V4},
            "recipe": V4, "city_cluster": "x", "split": "train"}


@pytest.fixture()
def conn(tmp_path):
    c = db.connect(str(tmp_path / "audit4.sqlite"))
    db.add_cases(c, [_case("c0"), _case("c1"), _case("c2")])
    return c


def test_an_id_that_cannot_be_resumed_does_not_use_up_the_place_of_one_that_can(conn):
    done = db.lease(conn, "A", now=T0)[0]
    assert db.complete(conn, done.lease_id, "file:///r", now=T0 + 1)
    held = db.lease(conn, "A", now=T0 + 2)[0]
    got = db.lease(conn, "A", count=1, resume_case_ids=[done.case_id, held.case_id], now=T0 + 3)
    assert [(g.case_id, g.attempt) for g in got] == [(held.case_id, held.attempt)]


def test_the_node_s_own_live_lease_is_resumed_before_a_pending_id(conn):
    held = db.lease(conn, "A", now=T0)[0]
    assert held.case_id == "c0"
    conn.execute("UPDATE cases SET case_id = 'zz' WHERE case_id = 'c0'")   # sorts after the pending ones
    got = db.lease(conn, "A", count=1, resume_case_ids=["c1", "zz"], now=T0 + 1)
    assert [g.case_id for g in got] == ["zz"]


def test_a_case_pulled_off_a_node_does_not_go_straight_back_to_it(conn):
    first = db.lease(conn, "A", now=T0)[0]
    assert db.cancel_case(conn, first.case_id, "ada", now=T0 + 10)["state"] == "pending"
    again = db.lease(conn, "A", resume_case_ids=[first.case_id], now=T0 + 12)
    assert [g.case_id for g in again] and first.case_id not in [g.case_id for g in again]
    later = db.lease(conn, "A", count=3, now=T0 + 12 + db.HANDOFF_COOLDOWN_SECONDS)
    assert first.case_id in [g.case_id for g in later], "past the cooldown it may"


def test_a_docker_message_the_event_does_not_keep_is_not_refunded(conn):
    # The cap counts events, and an event keeps error[:500]: past that, no refund at all.
    lease = db.lease(conn, "A", now=T0)[0]
    error = "x" * 600 + ' "--platform" is only supported on a Docker daemon'
    assert db.fail(conn, lease.lease_id, error, now=T0 + 1)
    assert conn.execute("SELECT attempts FROM cases WHERE case_id = ?",
                        (lease.case_id,)).fetchone()["attempts"] == 1


def test_a_handed_off_case_is_released_not_running_in_the_worker_s_list(conn):
    lease = db.lease(conn, "A", now=T0)[0]
    assert db.release(conn, lease.lease_id, "chunk done", now=T0 + 1, handoff=True)
    out = db.worker_cases(conn, "A")
    assert (out["counts"]["released"], out["counts"]["running"]) == (1, 0)
    assert out["cases"][0]["outcome"] == "released"
    assert db.worker_cases(conn, "A", outcome="released")["total"] == 1
    assert db.worker_cases(conn, "A", outcome="running")["total"] == 0


def _field_row(conn, case_id: str) -> None:
    conn.execute("INSERT INTO case_fields (case_id, direction, height_m, nx, ny, x0, y0, spacing_m,"
                 " sha256, bytes, blob, reported_at) VALUES (?,'case_000',1.75,1,1,0,0,1,'s',4,x'00',0)",
                 (case_id,))


def test_a_new_mesh_after_an_admin_parts_reset_drops_the_old_mesh_s_fields(conn):
    lease = db.lease(conn, "A", now=T0)[0]
    cid = lease.case_id
    assert db.report_part(conn, lease.lease_id, cid, "mesh", cid + ".mesh.tar.gz", "a1" * 32, 9, "a1" * 32) == "ok"
    _field_row(conn, cid)
    assert db.reset_parts(conn, cid, by="ada") == 1
    assert conn.execute("SELECT COUNT(*) n FROM case_fields").fetchone()["n"] == 1, "a reset alone keeps them"
    assert db.report_part(conn, lease.lease_id, cid, "mesh", cid + ".mesh.tar.gz", "b2" * 32, 9, "b2" * 32) == "ok"
    assert conn.execute("SELECT COUNT(*) n FROM case_fields").fetchone()["n"] == 0


def test_a_case_holds_only_so_many_field_rows(conn, monkeypatch):
    monkeypatch.setattr(db, "FIELD_MAX_ROWS", 2)
    lease = db.lease(conn, "A", now=T0)[0]
    cid = lease.case_id

    def put(direction, height=1.75):
        return db.put_field(conn, lease.lease_id, cid, direction,
                            umag(VALUES, direction=direction, case_id=cid, height=height))

    assert put("case_000") == "ok" and put("case_001") == "ok"
    assert put("case_002") == "invalid: too many fields for one case"
    assert put("case_000", height=1.751) == "invalid: too many fields for one case"
    assert put("case_001") == "ok", "a row the case has is still replaced"
    assert db.complete(conn, lease.lease_id, "file:///r")
    assert db.backfill_field(conn, cid, "case_002", umag(VALUES, direction="case_002", case_id=cid)) \
        == "invalid: too many fields for one case"
    assert conn.execute("SELECT COUNT(*) n FROM case_fields").fetchone()["n"] == 2


def test_custody_lists_a_part_the_store_does_not_hold_with_the_reported_hash(conn):
    lease = db.lease(conn, "A", count=3, now=T0)
    for i, part_sha in enumerate(["AB" * 32, "cd" * 32, None]):     # held, wrong hash, no blob
        cid = lease[i].case_id
        assert db.report_part(conn, lease[i].lease_id, cid, "mesh", cid + ".mesh.tar.gz", "ab" * 32, 7, "ab" * 32) == "ok"
        if part_sha:
            conn.execute("INSERT INTO case_blobs (case_id, part, sha256, bytes, stored_at) VALUES (?,?,?,?,?)",
                         (cid, "mesh", part_sha, 7, T0))
        assert db.complete(conn, lease[i].lease_id, "file:///r/" + cid, now=T0 + 1)
    out = db.custody(conn, now=T0 + 2)
    assert out["missing_parts"] == 2 and out["missing_parts_bytes"] == 14
    assert {c["case_id"]: c["parts_missing"] for c in out["cases"]} == {
        lease[0].case_id: [], lease[1].case_id: ["mesh"], lease[2].case_id: ["mesh"]}


def test_a_node_that_only_asks_stays_in_a_workers_list_that_is_cut(conn):
    db.node_release(conn, "unfit-1", "win-x64", "1.0+a", unfit="the disk is full")
    conn.execute("UPDATE workers SET last_seen = ? WHERE worker_id = 'unfit-1'", (int(time.time()) - 3600,))
    conn.executemany(
        "INSERT INTO workers (worker_id, first_seen, last_seen) VALUES (?, ?, ?)",
        [("w%03d" % i, int(time.time()) - 600, int(time.time()) - 600) for i in range(500)])
    workers = db.status(conn)["workers"]
    assert len(workers) == 500 and workers[0]["worker_id"] == "unfit-1"


class _PgRaw:
    """A psycopg-shaped connection: records the SQL and answers no rows."""

    rowcount = 0

    def __init__(self):
        self.sql = []

    def cursor(self):
        return self

    def execute(self, sql, params=None):
        self.sql.append(sql)

    def fetchone(self):
        return None

    def fetchall(self):
        return []


@pytest.mark.parametrize("change", [lambda c: db.set_target(c, "1.0+a"),
                                    lambda c: db.set_blocked_builds(c, ["1.0+a"]),
                                    lambda c: db.set_worker_target(c, "w", "1.0+a")])
def test_a_policy_change_takes_the_postgres_advisory_lock_inside_its_transaction(change):
    raw = _PgRaw()
    change(db.PgConnection(raw))
    assert raw.sql[0] == "BEGIN" and "pg_advisory_xact_lock" in raw.sql[1]
    assert raw.sql[-1] == "COMMIT"

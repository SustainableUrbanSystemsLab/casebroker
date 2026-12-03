"""What was left of the second 2026-12 audit in db.py, one test per fix."""
from __future__ import annotations

import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from casebroker import db  # noqa: E402

V4 = "cyl-1008/of12-v4"
T0 = 1_800_000_000


def _case(case_id: str, **extra) -> dict:
    return {"case_id": case_id, "spec": {"lat": 1.0, "lon": 2.0, "recipe": V4},
            "recipe": V4, "city_cluster": "x", "split": "train", **extra}


@pytest.fixture()
def conn(tmp_path):
    return db.connect(str(tmp_path / "audit3.sqlite"))


class _PgRaw:
    """A psycopg-shaped connection: records the SQL, answers one row, dies on request."""

    def __init__(self, row=None):
        self.sql, self.row, self.dead, self.closed, self.rowcount = [], row, False, False, 1

    def cursor(self):
        return self

    def execute(self, sql, params=None):
        if self.dead:
            import psycopg
            raise psycopg.OperationalError("server closed the connection")
        self.sql.append(sql)

    def fetchone(self):
        return self.row

    def close(self):
        self.closed = True


@pytest.mark.parametrize("change", [lambda c: db.set_role(c, "ada", "viewer"),
                                    lambda c: db.delete_user(c, "ada")])
def test_demoting_or_deleting_an_admin_locks_the_admin_rows_in_one_postgres_transaction(change):
    raw = _PgRaw({"id": 1, "role": "admin", "n": 2})
    assert change(db.PgConnection(raw))
    assert raw.sql[0] == "BEGIN" and "role = 'admin' FOR UPDATE" in raw.sql[1]
    assert raw.sql[-1] == "COMMIT"


def test_the_last_admin_is_still_refused_and_a_missing_user_is_still_false(conn):
    db.create_user(conn, "ada", "h", role="admin")
    with pytest.raises(ValueError, match="only admin"):
        db.set_role(conn, "ada", "viewer")
    with pytest.raises(ValueError, match="only admin"):
        db.delete_user(conn, "ada")
    assert not db.set_role(conn, "nobody", "viewer") and not db.delete_user(conn, "nobody")
    assert not conn.in_transaction, "a refusal rolls its transaction back"


def test_the_land_audit_frees_the_whole_lease_and_counts_only_the_cases_it_parked(conn):
    db.add_cases(conn, [_case("held"), _case("finished")])
    db.lease(conn, "w3", count=2, now=T0)

    def finished_meanwhile(lat, lon):
        # A node completes one case between the scan and the write.
        conn.execute("UPDATE cases SET state='done' WHERE case_id='finished'")
        return False

    out = db.quarantine_not_on_land(conn, finished_meanwhile, dry_run=False)
    assert out["quarantined"] == 1
    held = db.get_case(conn, "held")
    assert (held["state"], held["lease_worker"], held["lease_expires"], held["leased_at"]) == (
        "quarantined", None, None, None)
    assert not conn.execute("SELECT 1 FROM events WHERE case_id='finished'"
                            " AND event='quarantined'").fetchall()


def test_a_canary_cannot_be_put_on_a_blocked_build_and_blocking_a_build_frees_its_canaries(conn):
    db.lease(conn, "w9", build="A", now=T0)
    db.lease(conn, "w8", build="A", now=T0)
    db.set_blocked_builds(conn, ["B"])
    with pytest.raises(ValueError, match="B is blocked"):
        db.set_worker_target(conn, "w9", "B")
    assert db.worker_target(conn, "w9") == (True, None)
    assert db.set_worker_target(conn, "w9", "C") and db.set_worker_target(conn, "w8", "D")
    db.set_blocked_builds(conn, ["B", "C"], by="ada")
    assert db.worker_target(conn, "w9") == (True, None)
    assert db.worker_target(conn, "w8") == (True, "D"), "a canary on another build stays"
    assert conn.execute("SELECT detail FROM events WHERE event='worker-target'"
                        " ORDER BY id DESC").fetchone()["detail"] == "w9 -> (fleet): C is blocked"


def test_a_release_reason_is_cut_to_500_characters_in_the_event_trail(conn):
    db.add_cases(conn, [_case("c1")])
    assert db.release(conn, db.lease(conn, "w", now=T0)[0].lease_id, "x" * 3000, now=T0 + 1)
    assert conn.execute("SELECT MAX(LENGTH(detail)) n FROM events").fetchone()["n"] == 500


def test_a_single_postgres_connection_reconnects_after_it_died_inside_a_transaction():
    pytest.importorskip("psycopg")
    raw = _PgRaw()
    conn = db.PgConnection(raw, dsn="postgresql://unused")
    reconnects = []
    conn._reconnect = lambda: (reconnects.append(1), setattr(raw, "dead", False))[0]

    conn.execute("BEGIN IMMEDIATE")
    raw.dead = True
    for sql in ("UPDATE cases SET state='leased'", "ROLLBACK"):
        with pytest.raises(Exception):
            conn.execute(sql)
    assert not reconnects, "never inside the transaction"
    conn.execute("BEGIN IMMEDIATE")
    assert reconnects == [1] and raw.sql[-1] == "BEGIN"


def test_a_worker_is_handed_pending_work_behind_five_spent_cases(conn):
    db.add_cases(conn, [_case("c%02d" % i, max_attempts=1) for i in range(6)])
    for i in range(5):
        assert db.lease(conn, "dead-%d" % i, now=T0, lease_seconds=60)
    got = db.lease(conn, "healthy", now=T0 + 100_000)
    assert [x.case_id for x in got] == ["c05"]


def test_a_reconnect_keeps_the_sslmode_the_first_connect_required(monkeypatch):
    psycopg = pytest.importorskip("psycopg")
    asked = []
    monkeypatch.setattr(psycopg, "connect", lambda dsn, **kw: (asked.append((dsn, kw)), _PgRaw())[1])
    monkeypatch.setattr(db, "apply_schema", lambda *a, **kw: None)
    conn = db.connect("postgresql://u:pw@db.example.com/casebroker", pool=2)
    conn._idle[0]._reconnect()
    conn._connect_raw()         # what the pool opens a further session with
    assert len(asked) == 3
    assert all("sslmode=require" in dsn and "sslmode" not in kw for dsn, kw in asked)
    asked.clear()
    db.connect("postgresql://u:pw@db.example.com/casebroker?sslmode=disable")._reconnect()
    assert [dsn for dsn, _ in asked] == ["postgresql://u:pw@db.example.com/casebroker?sslmode=disable"] * 2


def test_a_resume_waits_for_the_case_it_is_built_on_like_a_fresh_lease_does(conn):
    db.add_cases(conn, [_case("base"), _case("mrt", needs_case="base")])
    assert db.lease(conn, "w", resume_case_ids=["mrt"], splits=["none"], now=T0) == []
    done = db.lease(conn, "other", now=T0)[0]
    assert done.case_id == "base"
    assert db.complete(conn, done.lease_id, "s3://x", now=T0 + 1)
    assert [x.case_id for x in db.lease(conn, "w", resume_case_ids=["mrt"], now=T0 + 2)] == ["mrt"]


class _Counting:
    def __init__(self, conn):
        self._conn, self.n = conn, 0

    def execute(self, sql, params=()):
        self.n += 1
        return self._conn.execute(sql, params)


def test_listing_release_files_to_drop_costs_the_same_however_many_old_builds_there_are(conn):
    def statements(builds):
        for i in range(builds):
            db.register_release(conn, "b%02d" % i, "win-x64", "f.exe", "%064d" % i, by="ada", now=T0 + i)
        counted = _Counting(conn)
        return db.release_files_to_drop(counted, 1, now=T0 + 100), counted.n

    db.lease(conn, "runs-b01", build="b01", now=T0 + 50)
    db.lease(conn, "canary", build="b05", now=T0 + 50)
    db.set_worker_target(conn, "canary", "b02", now=T0 + 50)
    db.set_target(conn, "b03", now=T0 + 50)
    db.set_target(conn, "b04", now=T0 + 51)
    few, n_few = statements(8)
    # Kept: the newest (b07), a live worker's (b01, b05), a canary's (b02), the
    # target before (b03) and the target (b04).
    assert few == ["%064d" % 0, "%064d" % 6]
    assert statements(16)[1] == n_few

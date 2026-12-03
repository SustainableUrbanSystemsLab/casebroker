"""What the second 2026-12 audit found in db.py, one test per fix."""
from __future__ import annotations

import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from casebroker import db  # noqa: E402

V4 = "cyl-1008/of12-v4"
A = "1.14.0.827+aaaaaaaa"
T0 = 1_800_000_000


def _case(case_id: str, lat: float = 1.0) -> dict:
    return {"case_id": case_id, "spec": {"lat": lat, "lon": 2.0, "recipe": V4},
            "recipe": V4, "city_cluster": "x", "split": "train"}


@pytest.fixture()
def conn(tmp_path):
    return db.connect(str(tmp_path / "audit2.sqlite"))


def test_the_kill_switch_does_not_block_the_target_when_the_remembered_build_is_the_same_one(conn):
    db.set_target(conn, A, now=T0)
    db.set_target(conn, None, now=T0 + 1)
    db.set_target(conn, A, now=T0 + 2)
    with pytest.raises(ValueError, match="nothing to roll back to"):
        db.roll_back(conn, block=True, now=T0 + 3)
    got = db.list_releases(conn, now=T0 + 4)
    assert (got["target_build"], got["blocked_builds"]) == (A, [])


def test_a_case_parked_by_cancel_is_reopened_by_its_reason_and_not_by_an_older_failure(conn):
    db.add_cases(conn, [_case("c1")])
    assert db.fail(conn, db.lease(conn, "w", now=T0)[0].lease_id, "disk full", now=T0 + 1)
    assert db.lease(conn, "w2", now=T0 + 100_000)[0].case_id == "c1"
    db.cancel_case(conn, "c1", "ada", "bad site, keep parked", park=True, now=T0 + 100_001)
    assert db.reopen_cases(conn, error_contains="disk full")["matched"] == 0
    assert db.reopen_cases(conn, error_contains="bad site, keep parked")["matched"] == 1


class _LeasesAfterTheFirstDelete:
    """A connection on which another session leases c1 right after purge's first DELETE."""

    def __init__(self, conn):
        self._conn, self._done = conn, False

    def execute(self, sql, params=()):
        cur = self._conn.execute(sql, params)
        if sql.startswith("DELETE") and not self._done:
            self._done = True
            self._conn.execute("UPDATE cases SET state='leased' WHERE case_id='c1'")
        return cur


def test_a_purge_never_strips_a_case_it_does_not_delete(conn):
    db.add_cases(conn, [_case("c1"), _case("c2", lat=5.0)])
    out = db.purge_cases(_LeasesAfterTheFirstDelete(conn), state="pending", expect=2)
    left = {r["case_id"] for r in conn.execute("SELECT case_id FROM cases")}
    with_events = {r["case_id"] for r in conn.execute("SELECT DISTINCT case_id FROM events")}
    assert left == with_events and out["deleted"] == 2 - len(left)
    assert db.purge_cases(conn, state="pending", dry_run=True) == {
        "matched": 0, "with_results": 0, "deleted": 0, "dry_run": True}


@pytest.mark.parametrize("metrics", [{"wall_seconds": float("nan")}, {"wall_seconds": float("inf")},
                                     {"wall_seconds": 1e300, "eddy3d_build": A},
                                     {"eddy3d_build": ["x"]}])
def test_a_bad_metric_does_not_lose_the_finished_case(conn, metrics):
    db.add_cases(conn, [_case("c1")])
    lease = db.lease(conn, "w", now=T0, build=A)[0]
    assert db.complete(conn, lease.lease_id, "file:///c1.tar.gz", metrics=metrics, now=T0 + 60)
    assert db.get_case(conn, "c1")["state"] == "done"

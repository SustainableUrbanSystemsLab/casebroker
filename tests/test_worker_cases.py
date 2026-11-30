"""GET /v1/workers/{id}/cases: every case one worker took, and how each go ended.

For debugging a machine. `fail` and `complete` null cases.lease_worker, so the only
record of who solved or failed what is the events trail; this reads it.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from casebroker.app import create_app

CASE = {"lat": 34.0, "lon": -84.0, "recipe": "fixed-box-1008/of12", "city_cluster": "atlanta"}


def _client(tmp_path):
    c = TestClient(create_app(db_path=str(tmp_path / "w.sqlite"), tokens=["t"]))
    c.headers.update({"Authorization": "Bearer t"})
    return c


def _take(c, worker):
    return c.post("/v1/lease", json={"worker_id": worker, "count": 1}).json()[0]


def _posted(c, n):
    c.post("/v1/cases", json=[{**CASE, "lat": 34.0 + i / 100} for i in range(n)])


def test_a_worker_lists_what_it_finished_and_what_it_failed(tmp_path):
    c = _client(tmp_path)
    _posted(c, 3)
    ok, bad, running = _take(c, "w1"), _take(c, "w1"), _take(c, "w1")
    assert c.post("/v1/complete", json={"lease_id": ok["lease_id"], "result_uri": "s3://x/1.tar"}).status_code == 200
    assert c.post("/v1/fail", json={"lease_id": bad["lease_id"], "error": "disk full",
                                    "retryable": False}).status_code == 200
    body = c.get("/v1/workers/w1/cases").json()
    assert body["total"] == 3
    by = {r["case_id"]: r for r in body["cases"]}
    assert by[ok["case_id"]]["outcome"] == "done"
    assert by[bad["case_id"]]["outcome"] == "quarantined"
    assert by[bad["case_id"]]["detail"] == "disk full"
    assert by[running["case_id"]]["outcome"] == "running"
    assert by[running["case_id"]]["held_by"] == "w1"
    assert body["counts"] == {"done": 1, "failed": 0, "quarantined": 1, "released": 0,
                              "stale-released": 0, "cancelled": 0, "running": 1}
    assert body["errors"][0]["error"] == "disk full" and body["errors"][0]["n"] == 1


def test_another_workers_cases_are_not_in_the_list(tmp_path):
    c = _client(tmp_path)
    _posted(c, 2)
    mine, theirs = _take(c, "w1"), _take(c, "w2")
    ids = [r["case_id"] for r in c.get("/v1/workers/w1/cases").json()["cases"]]
    assert ids == [mine["case_id"]] and theirs["case_id"] not in ids


def test_outcome_filter_and_paging(tmp_path):
    c = _client(tmp_path)
    _posted(c, 4)
    for i in range(4):
        lease = _take(c, "w1")
        if i % 2:
            c.post("/v1/complete", json={"lease_id": lease["lease_id"], "result_uri": f"s3://x/{i}.tar"})
        else:
            c.post("/v1/fail", json={"lease_id": lease["lease_id"], "error": "boom", "retryable": False})
    done = c.get("/v1/workers/w1/cases", params={"outcome": "done"}).json()
    assert done["total"] == 2 and {r["outcome"] for r in done["cases"]} == {"done"}
    first = c.get("/v1/workers/w1/cases", params={"limit": 3}).json()
    rest = c.get("/v1/workers/w1/cases", params={"limit": 3, "offset": 3}).json()
    assert len(first["cases"]) == 3 and len(rest["cases"]) == 1
    assert len({r["case_id"] for r in first["cases"] + rest["cases"]}) == 4
    # a stale bookmark's unknown filter shows rows rather than none
    assert c.get("/v1/workers/w1/cases", params={"outcome": "nonsense"}).json()["total"] == 4


def test_an_unknown_worker_is_404_and_a_known_one_without_cases_is_empty(tmp_path):
    c = _client(tmp_path)
    assert c.get("/v1/workers/nobody/cases").status_code == 404
    _posted(c, 1)
    _take(c, "w1")
    c.post("/v1/lease", json={"worker_id": "idle", "count": 1})
    empty = c.get("/v1/workers/idle/cases").json()
    assert empty["total"] == 0 and empty["cases"] == [] and empty["worker"]["worker_id"] == "idle"


# -- a cluster: every job of a SLURM pool leases under an id of its own ---------------

def _take_on(c, worker, cluster):
    return c.post("/v1/lease", json={"worker_id": worker, "cluster": cluster, "count": 1}).json()[0]


def test_a_cluster_lists_the_cases_of_every_one_of_its_jobs(tmp_path):
    """Phoenix's jobs are phoenix-<job>, one worker row per shift: a cluster's cases
    were spread over all of them, and gone from the Workers table a day after each
    job ended. The cluster's page gathers them, and says which job said what."""
    c = _client(tmp_path)
    _posted(c, 4)
    a = _take_on(c, "phoenix-101", "Phoenix")
    b = _take_on(c, "phoenix-102", "Phoenix")
    ice = _take_on(c, "ice-7", "ICE")
    desk = _take(c, "lab-ws-02")
    assert c.post("/v1/complete", json={"lease_id": a["lease_id"], "result_uri": "s3://x/a.tar"}).status_code == 200
    assert c.post("/v1/fail", json={"lease_id": b["lease_id"], "error": "podman: no subuid range",
                                    "retryable": True}).status_code == 200
    body = c.get("/v1/clusters/Phoenix/cases").json()
    by = {r["case_id"]: r for r in body["cases"]}
    assert set(by) == {a["case_id"], b["case_id"]}
    assert ice["case_id"] not in by and desk["case_id"] not in by
    assert by[a["case_id"]]["outcome"] == "done" and by[a["case_id"]]["worker_id"] == "phoenix-101"
    assert by[b["case_id"]]["outcome"] == "failed" and by[b["case_id"]]["worker_id"] == "phoenix-102"
    assert body["counts"]["done"] == 1 and body["counts"]["failed"] == 1 and body["total"] == 2
    assert body["errors"][0]["error"] == "podman: no subuid range"
    assert body["cluster"]["cluster"] == "Phoenix" and body["cluster"]["workers"] == 2
    assert body["cluster"]["live"] == 2
    assert [r["case_id"] for r in c.get("/v1/clusters/ICE/cases").json()["cases"]] == [ice["case_id"]]


def test_a_pace_cluster_counts_its_jobs_however_they_named_the_cluster(tmp_path):
    """PACE's history has three spellings of one pool: an E3D node's --cluster
    Phoenix, the retired Python worker's SLURM_CLUSTER_NAME (lowercase), and an
    E3D build from before --cluster, which declared none. Every one of those jobs
    leased as phoenix-<job>. Matched as spelled, the page showed the first only."""
    c = _client(tmp_path)
    _posted(c, 6)
    e3d = _take_on(c, "phoenix-301", "Phoenix")
    python = _take_on(c, "phoenix-4711-3", "phoenix")
    unnamed = _take_on(c, "phoenix-302", None)
    ice = _take_on(c, "ice-55", "ICE")
    desk = _take_on(c, "phoenixlab-ws", None)          # no dash: a machine's own name, not a job
    puma = _take_on(c, "yang-24315048-0", "Puma")
    for name in ("Phoenix", "phoenix", "PHOENIX"):
        body = c.get(f"/v1/clusters/{name}/cases").json()
        got = {r["case_id"] for r in body["cases"]}
        assert got == {e3d["case_id"], python["case_id"], unnamed["case_id"]}, name
        assert body["cluster"]["workers"] == 3
    assert {r["case_id"] for r in c.get("/v1/clusters/ICE/cases").json()["cases"]} == {ice["case_id"]}
    assert {r["case_id"] for r in c.get("/v1/clusters/ice/cases").json()["cases"]} == {ice["case_id"]}
    assert desk["case_id"] not in {r["case_id"] for r in c.get("/v1/clusters/Phoenix/cases").json()["cases"]}
    # A cluster whose jobs are not named after it is found by what it declared.
    assert [r["case_id"] for r in c.get("/v1/clusters/Puma/cases").json()["cases"]] == [puma["case_id"]]


def test_a_cluster_name_is_not_a_pattern(tmp_path):
    """The prefix is compared as text: a '_' or '%' in a name matches only itself."""
    c = _client(tmp_path)
    _posted(c, 2)
    _take_on(c, "pace-ice-9", None)
    _take_on(c, "pace_ice-9", None)
    got = c.get("/v1/clusters/pace_ice/cases").json()
    assert [r["worker_id"] for r in got["cases"]] == ["pace_ice-9"]
    assert c.get("/v1/clusters/p%25/cases").status_code == 404


def test_a_case_handed_from_one_job_to_the_next_is_one_row(tmp_path):
    """A chunk hand-off or a preemption releases the case and the next job takes it:
    the cluster's page shows the case once, with the last job's word and every take."""
    c = _client(tmp_path)
    _posted(c, 1)
    first = _take_on(c, "phoenix-201", "Phoenix")
    assert c.post("/v1/release", json={"lease_id": first["lease_id"]}).status_code == 200
    second = _take_on(c, "phoenix-202", "Phoenix")
    assert second["case_id"] == first["case_id"]
    body = c.get("/v1/clusters/Phoenix/cases").json()
    assert body["total"] == 1
    row = body["cases"][0]
    assert row["outcome"] == "running" and row["worker_id"] == "phoenix-202"
    assert row["held_by"] == "phoenix-202" and row["takes"] == 2


def test_a_cluster_filters_and_pages_like_a_worker(tmp_path):
    c = _client(tmp_path)
    _posted(c, 4)
    for i in range(4):
        lease = _take_on(c, f"ice-{i}", "ICE")
        if i % 2:
            c.post("/v1/complete", json={"lease_id": lease["lease_id"], "result_uri": f"s3://x/{i}.tar"})
    running = c.get("/v1/clusters/ICE/cases", params={"outcome": "running"}).json()
    assert running["total"] == 2 and {r["outcome"] for r in running["cases"]} == {"running"}
    first = c.get("/v1/clusters/ICE/cases", params={"limit": 3}).json()
    rest = c.get("/v1/clusters/ICE/cases", params={"limit": 3, "offset": 3}).json()
    assert len({r["case_id"] for r in first["cases"] + rest["cases"]}) == 4


def test_an_unknown_cluster_is_404_and_one_that_ran_nothing_is_empty(tmp_path):
    c = _client(tmp_path)
    assert c.get("/v1/clusters/Phoenix/cases").status_code == 404
    c.post("/v1/lease", json={"worker_id": "phoenix-1", "cluster": "Phoenix", "count": 1})
    empty = c.get("/v1/clusters/Phoenix/cases").json()
    assert empty["total"] == 0 and empty["cases"] == [] and empty["cluster"]["workers"] == 1

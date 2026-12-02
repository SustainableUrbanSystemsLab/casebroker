"""Audit fixes in app.py that had no test of their own."""
from __future__ import annotations

import hashlib
import os
import pathlib
import sys

from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from casebroker import partstore  # noqa: E402
from casebroker.app import create_app  # noqa: E402

W = {"Authorization": "Bearer w"}


def test_a_chunk_announced_over_the_limit_is_refused_before_its_body_is_read(tmp_path, monkeypatch):
    monkeypatch.setenv("CASEBROKER_PARTS_RESERVE_GB", "0")
    c = TestClient(create_app(db_path=str(tmp_path / "a.sqlite"), tokens=["w"], readonly_tokens=[],
                              parts_dir=str(tmp_path / "parts")))
    assert c.post("/v1/cases", headers=W, json=[{"lat": 33.8, "lon": -84.4, "recipe": "cyl-1008/of12-v4",
                                                 "city_cluster": "atl"}]).status_code == 200
    lease = c.post("/v1/lease", headers=W, json={"worker_id": "foam-1"}).json()[0]
    case, mesh = lease["case_id"], os.urandom(30)
    sha = hashlib.sha256(mesh).hexdigest()
    assert c.post("/v1/parts", headers=W, json={
        "lease_id": lease["lease_id"], "case_id": case, "part": "mesh", "archive": f"{case}.mesh.tar.gz",
        "sha256": sha, "bytes": len(mesh)}).status_code == 200
    url = f"/v1/cases/{case}/parts/mesh/upload"
    assert c.post(url, headers=W, json={"sha256": sha, "bytes": len(mesh)}).status_code == 200
    monkeypatch.setattr(partstore, "MAX_CHUNK", 10)

    # The body itself is small, so only the header can be what refused it.
    def body():
        yield mesh[:5]
    r = c.put(url, headers={**W, "Content-Length": "11"}, params={"offset": 0, "bytes": len(mesh)},
              content=body())
    assert r.status_code == 413, r.text
    r = c.put(url, headers=W, params={"offset": 0, "bytes": len(mesh)}, content=mesh[:5])
    assert r.status_code == 200 and r.json()["offset"] == 5, "nothing of the refused chunk stayed"


PW = "a-sufficiently-long-passphrase"


def _admin(tmp_path):
    c = TestClient(create_app(db_path=str(tmp_path / "a.sqlite"), tokens=["w"], readonly_tokens=[]))
    assert c.post("/v1/auth/setup", json={"username": "ada", "password": PW, "setup_token": "w"}).status_code == 200
    return c


def test_the_policy_cannot_block_the_fleets_target_and_writes_nothing_when_it_tries(tmp_path):
    c, build = _admin(tmp_path), "1.14.0.827+bbbbbbbb"
    assert c.post("/v1/releases", json={"build": build, "platform": "win-x64", "file": "f.exe",
                                        "sha256": "ab" * 32}).status_code == 200
    assert c.put("/v1/releases/target", json={"build": build}).status_code == 200
    r = c.put("/v1/releases/policy", json={"require_build": True, "blocked_builds": [build]})
    assert r.status_code == 409 and "target" in r.json()["detail"], r.text
    got = c.put("/v1/releases/policy", json={}).json()
    assert got["blocked_builds"] == [] and not got["require_build"], "nothing of the refused request stuck"
    assert c.post("/v1/lease", headers=W, json={"worker_id": "n", "build": build}).status_code == 200


def test_a_batch_limit_below_one_is_refused(tmp_path):
    c = _admin(tmp_path)
    for path in ("/v1/cases/reopen?error_contains=x", "/v1/cases/park?case_id=a&reason=r",
                 "/v1/cases/respec?recipe=r", "/v1/cases/land-audit?"):
        assert c.post(path + "&limit=-1", headers=W).status_code == 422, path
    assert c.get("/v1/errors?limit=0", headers=W).status_code == 422
    assert c.get("/v1/workers/n/cases?offset=-1", headers=W).status_code == 422


def test_a_field_announced_over_the_limit_is_refused_before_its_body_is_read(tmp_path, monkeypatch):
    from casebroker import db
    c = _admin(tmp_path)
    monkeypatch.setattr(db, "FIELD_MAX_BYTES", 10)

    def body():     # small, so only the header can be what refused it
        yield b"12345"
    for url in ("/v1/cases/x/fields/0?lease_id=l", "/v1/cases/x/fields/0/backfill"):
        r = c.put(url, headers={**W, "Content-Length": "11"}, content=body())
        assert r.status_code == 413 and "11 bytes" in r.json()["detail"], r.text


def test_a_database_failure_is_not_reported_as_a_name_clash(tmp_path, monkeypatch):
    from casebroker import db
    c = TestClient(_admin(tmp_path).app, raise_server_exceptions=False)
    c.post("/v1/auth/login", json={"username": "ada", "password": PW})
    assert c.post("/v1/workers/tokens", json={"name": "foam-1"}).status_code == 200
    assert c.post("/v1/workers/tokens", json={"name": "foam-1"}).status_code == 409    # the real clash
    assert c.post("/v1/users", json={"username": "ada", "password": PW}).status_code == 409

    def down(*a, **k):
        raise RuntimeError("the database is away")
    monkeypatch.setattr(db, "create_worker_token", down)
    monkeypatch.setattr(db, "create_user", down)
    assert c.post("/v1/workers/tokens", json={"name": "foam-2"}).status_code == 500
    assert c.post("/v1/users", json={"username": "bob", "password": PW}).status_code == 500

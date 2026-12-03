"""Second audit: fixes in app.py that had no test of their own."""
from __future__ import annotations

import pathlib
import sys

from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from casebroker.app import create_app  # noqa: E402

W = {"Authorization": "Bearer w"}
PW = "a-sufficiently-long-passphrase"


def _admin(tmp_path):
    c = TestClient(create_app(db_path=str(tmp_path / "a.sqlite"), tokens=["w"], readonly_tokens=[]))
    assert c.post("/v1/auth/setup", json={"username": "ada", "password": PW, "setup_token": "w"}).status_code == 200
    return c


def test_an_operator_cannot_purge_with_a_machine_token_they_issued_themselves(tmp_path):
    admin = _admin(tmp_path)
    assert admin.post("/v1/users", json={"username": "bob", "password": PW, "role": "operator"}).status_code == 200
    assert admin.post("/v1/cases", json=[{"lat": 33.8, "lon": -84.4, "recipe": "cyl-1008/of12-v4",
                                          "city_cluster": "atl"}]).status_code == 200
    op = TestClient(admin.app)
    assert op.post("/v1/auth/login", json={"username": "bob", "password": PW}).status_code == 200
    minted = op.post("/v1/workers/tokens", json={"name": "anything"})
    assert minted.status_code == 200, minted.text

    bare = TestClient(admin.app)        # no cookie: only the token speaks
    r = bare.delete("/v1/cases?dry_run=false&expect=1", headers={"Authorization": "Bearer " + minted.json()["token"]})
    assert r.status_code == 403 and "machine credential" in r.json()["detail"], r.text
    assert admin.get("/v1/cases").json()["total"] == 1, "nothing may have been removed"
    # The environment write token, which only the deployer holds, still purges.
    assert bare.delete("/v1/cases?dry_run=false&expect=1", headers=W).json()["deleted"] == 1


def test_a_refused_release_target_or_policy_call_changes_no_setting(tmp_path):
    c = _admin(tmp_path)
    before = c.put("/v1/releases/policy", json={}).json()

    r = c.put("/v1/releases/target", json={"apply": "direction", "build": "9.9.9+nope"})
    assert r.status_code == 409, r.text         # no published file for that build
    r = c.put("/v1/releases/policy", json={"require_build": True, "release_repo": "not a repo"})
    assert r.status_code == 422, r.text
    r = c.put("/v1/releases/policy", json={"require_build": True, "undeclared_recipes": [""]})
    assert r.status_code == 422, r.text

    assert c.put("/v1/releases/policy", json={}).json() == before, "nothing of a refused request stuck"
    assert c.post("/v1/lease", headers=W, json={"worker_id": "n"}).status_code == 200, "no build is still allowed"

"""Fourth audit pass: the fixes in app.py (findings 5-10, 22, 25/31)."""
from __future__ import annotations

import os
import pathlib
import sys
import time

from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from casebroker import db  # noqa: E402
from casebroker.app import create_app  # noqa: E402
from test_part_store import _report, _start, _upload  # noqa: E402

W = {"Authorization": "Bearer w"}
PW = "a-sufficiently-long-passphrase"
V4 = "cyl-1008/of12-v4"
CASE = {"lat": 33.8, "lon": -84.4, "recipe": V4, "city_cluster": "atl"}
SHA = "ab" * 32


def _admin(tmp_path, readonly_tokens=(), **kw):
    c = TestClient(create_app(db_path=str(tmp_path / "a.sqlite"), tokens=["w"],
                              readonly_tokens=list(readonly_tokens), **kw))
    assert c.post("/v1/auth/setup", json={"username": "ada", "password": PW, "setup_token": "w"}).status_code == 200
    return c


def _operator(admin):
    assert admin.post("/v1/users", json={"username": "bob", "password": PW, "role": "operator"}).status_code == 200
    op = TestClient(admin.app)
    assert op.post("/v1/auth/login", json={"username": "bob", "password": PW}).status_code == 200
    return op


def _machine(admin, name="box"):
    return {"Authorization": "Bearer " + admin.post("/v1/workers/tokens", json={"name": name}).json()["token"]}


def test_a_name_that_cannot_be_a_path_segment_is_refused_and_a_good_one_is_revocable(tmp_path):
    c = _admin(tmp_path)
    for bad in ("lab/pc1", " ", "-x"):
        assert c.post("/v1/workers/tokens", json={"name": bad}).status_code == 422, bad
        assert c.post("/v1/users", json={"username": bad, "password": PW}).status_code == 422, bad
    box = _machine(c, "lab-pc1.gt")
    assert TestClient(c.app).get("/v1/whoami", headers=box).json()["scope"] == "write"
    assert c.delete("/v1/workers/tokens/lab-pc1.gt").status_code == 200
    assert TestClient(c.app).get("/v1/status", headers=box).status_code == 401
    assert c.post("/v1/users", json={"username": "eve@lab.edu", "password": PW}).status_code == 200
    assert c.delete("/v1/users/eve@lab.edu").status_code == 200


def test_a_broker_with_only_a_read_token_does_not_hand_out_its_admin_account(tmp_path):
    def broker(**kw):
        return TestClient(create_app(db_path=str(tmp_path / f"{len(kw)}.sqlite"), tokens=[],
                                     readonly_tokens=["r"], **kw))
    body = {"username": "eve", "password": PW}
    c = broker()
    assert c.get("/v1/auth/state").json()["setup_token_required"] is True
    for extra in ({}, {"setup_token": "r"}):
        r = c.post("/v1/auth/setup", json={**body, **extra})
        assert r.status_code == 403 and "CASEBROKER_SETUP_TOKEN" in r.json()["detail"], r.text
    assert c.get("/v1/auth/state").json()["needs_setup"] is True
    # The way out the refusal names.
    assert broker(setup_token="s").post("/v1/auth/setup", json={**body, "setup_token": "s"}).status_code == 200


def test_the_env_read_token_is_not_handed_to_a_credential_that_can_be_revoked(tmp_path):
    admin = _admin(tmp_path, readonly_tokens=["r"])
    anon = TestClient(admin.app)
    assert anon.get("/v1/share-token", headers=_machine(admin)).status_code == 403
    r = _operator(admin).get("/v1/share-token")
    assert r.status_code == 403 and "share link" in r.json()["detail"]
    assert admin.get("/v1/share-token").json() == {"token": "r"}
    assert anon.get("/v1/share-token", headers=W).json() == {"token": "r"}


def test_an_operator_does_not_inherit_the_apply_mode_now(tmp_path):
    admin = _admin(tmp_path)
    for b in ("build-1", "build-2", "build-3"):
        assert admin.post("/v1/releases", json={"build": b, "platform": "win-x64", "file": "f.exe",
                                                "sha256": SHA}).status_code == 200
    op = _operator(admin)
    assert admin.post("/v1/lease", headers=W, json={"worker_id": "n1", "build": "build-1"}).status_code == 200

    def now():
        got = admin.put("/v1/releases/target", json={"build": "build-1", "apply": "now", "force": True})
        assert got.status_code == 200 and got.json()["target_apply"] == "now", got.text

    now()
    # An admin's own later change keeps the mode they chose.
    assert admin.put("/v1/releases/target", json={"build": "build-2", "force": True}).json()["target_apply"] == "now"
    for call in (lambda: op.put("/v1/releases/target", json={"build": "build-3", "force": True}),
                 lambda: op.post("/v1/releases/rollback", json={}),
                 lambda: op.put("/v1/workers/n1/target", json={"build": "build-2", "force": True})):
        now()
        r = call()
        assert r.status_code == 200, r.text
        assert admin.get("/v1/releases").json()["target_apply"] == "case"
    now()
    assert op.post("/v1/releases/promote", json={"worker_id": "n1", "force": True}).status_code == 200
    assert admin.get("/v1/releases").json()["target_apply"] == "case"


def test_a_machine_token_cannot_park_reopen_or_audit_the_campaign(tmp_path):
    admin = _admin(tmp_path)
    box, anon = _machine(admin), TestClient(admin.app)
    paths = ("/v1/cases/reopen?error_contains=x", "/v1/cases/park?case_id=a&reason=r", "/v1/cases/land-audit")
    for path in paths:
        r = anon.post(path, headers=box)
        assert r.status_code == 403 and "machine credential" in r.json()["detail"], path
        assert anon.post(path).status_code == 401, path
    op = _operator(admin)
    for who, headers in ((anon, W), (op, {}), (admin, {})):
        assert who.post(paths[0], headers=headers).status_code == 200
    # What a node does, and what the admit scripts post, still goes through.
    assert anon.post("/v1/cases", headers=box, json=[CASE]).status_code == 200
    assert anon.post("/v1/lease", headers=box, json={"worker_id": "box"}).status_code == 200


def test_healthz_names_the_database_only_to_who_runs_the_broker(tmp_path):
    admin = _admin(tmp_path, readonly_tokens=["r"])
    link = admin.post("/v1/shares", json={"label": "a friend"}).json()
    anon = TestClient(admin.app)
    share = {"Authorization": "Bearer " + link["token"]}
    assert anon.get("/v1/status", headers=share).status_code == 200, "the link is a live credential"
    for headers in ({}, share, {"Authorization": "Bearer r"}):
        body = anon.get("/healthz", headers=headers).json()
        assert body["ok"] is True and body["db"] is None, headers
    assert anon.get("/healthz", headers=W).json()["db"]
    assert _operator(admin).get("/healthz").json()["db"]
    # Open auth: everyone may write, and still nobody is told.
    opened = TestClient(create_app(db_path=str(tmp_path / "open.sqlite"), tokens=[], readonly_tokens=[]))
    assert opened.get("/healthz").json()["db"] is None


def test_an_empty_worker_id_makes_no_worker_row_through_the_release_ask(tmp_path):
    c = _admin(tmp_path)
    assert c.get("/v1/node/release", headers=W, params={"worker_id": "", "unfit": "disk full"}).status_code == 422
    assert c.get("/v1/node/release", headers=W, params={"worker_id": "x" * 201}).status_code == 422
    assert c.get("/v1/status").json()["workers"] == []
    assert c.get("/v1/node/release", headers=W, params={"worker_id": "n1", "unfit": "disk full"}).status_code == 200
    assert [w["worker_id"] for w in c.get("/v1/status").json()["workers"]] == ["n1"]


def _store_broker(tmp_path, monkeypatch):
    monkeypatch.setenv("CASEBROKER_PARTS_RESERVE_GB", "0")
    c = _admin(tmp_path, parts_dir=str(tmp_path / "parts"))
    assert c.post("/v1/cases", headers=W, json=[CASE]).status_code == 200
    lease = c.post("/v1/lease", headers=W, json={"worker_id": "foam-1"}).json()[0]
    content = b"a mesh, as bytes"
    _report(c, lease["case_id"], lease["lease_id"], "mesh", content)
    _upload(c, lease["case_id"], "mesh", content)
    path = next((tmp_path / "parts" / "objects").glob("*/*"))
    return c, lease["case_id"], content, path


def test_a_sweep_keeps_a_file_whose_row_was_written_while_it_walked(tmp_path, monkeypatch):
    c, _case, _content, path = _store_broker(tmp_path, monkeypatch)
    old = time.time() - 7200
    os.utime(path, (old, old))
    real, calls = db.referenced_blobs, []

    def row_lands_during_the_walk(conn):
        calls.append(1)
        return set() if len(calls) == 1 else real(conn)

    monkeypatch.setattr(db, "referenced_blobs", row_lands_during_the_walk)
    got = c.post("/v1/parts/sweep?dry_run=false").json()
    assert path.is_file() and got["orphans"] == 0, got


def test_a_part_whose_file_was_lost_is_asked_for_again(tmp_path, monkeypatch):
    c, case, content, path = _store_broker(tmp_path, monkeypatch)
    assert _start(c, case, "mesh", content).json()["state"] == "stored"
    path.unlink()
    assert _start(c, case, "mesh", content).json()["state"] == "absent"
    _upload(c, case, "mesh", content)
    assert path.is_file()

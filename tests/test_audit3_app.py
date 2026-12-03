"""Third audit pass: the fixes in app.py (findings 23, 25-28)."""
from __future__ import annotations

import pathlib
import sys

from fastapi.testclient import TestClient

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from casebroker import db  # noqa: E402
from casebroker.app import create_app  # noqa: E402
from casebroker.partstore import PartStore  # noqa: E402

W = {"Authorization": "Bearer w"}
PW = "a-sufficiently-long-passphrase"
CASE = {"lat": 33.8, "lon": -84.4, "recipe": "cyl-1008/of12-v4", "city_cluster": "atl"}


def _admin(tmp_path, **kw):
    c = TestClient(create_app(db_path=str(tmp_path / "a.sqlite"), tokens=["w"], readonly_tokens=[], **kw))
    assert c.post("/v1/auth/setup", json={"username": "ada", "password": PW, "setup_token": "w"}).status_code == 200
    return c


def test_whoami_tells_an_operator_they_can_write_because_the_write_gate_lets_them(tmp_path):
    admin = _admin(tmp_path)
    assert admin.post("/v1/users", json={"username": "bob", "password": PW, "role": "operator"}).status_code == 200
    op = TestClient(admin.app)
    assert op.post("/v1/auth/login", json={"username": "bob", "password": PW}).status_code == 200
    assert op.get("/v1/whoami").json()["scope"] == "write"
    assert op.post("/v1/cases", json=[CASE]).status_code == 200


def test_case_lease_and_fleet_bodies_refuse_values_that_only_break_later(tmp_path):
    c = _admin(tmp_path)
    assert c.post("/v1/cases", json=[{**CASE, "max_attempts": 0}]).status_code == 422
    assert c.post("/v1/cases", json=[{**CASE, "priority": 10**30}]).status_code == 422
    assert c.post("/v1/lease", json={"worker_id": ""}, headers=W).status_code == 422
    assert c.post("/v1/fleet", json={"cluster": "phoenix", "queued": 10**30}, headers=W).status_code == 422
    # What real callers send still goes through.
    assert c.post("/v1/cases", json=[{**CASE, "max_attempts": 1, "priority": -5}]).status_code == 200
    assert c.post("/v1/lease", json={"worker_id": "w1"}, headers=W).status_code == 200


def test_the_storage_page_does_not_walk_the_part_store_on_every_open(tmp_path, monkeypatch):
    walks, real = [], PartStore.usage

    def counted(self):
        walks.append(1)
        return real(self)

    monkeypatch.setattr(PartStore, "usage", counted)
    c = _admin(tmp_path, parts_dir=str(tmp_path / "parts"))
    walks.clear()
    for _ in range(3):
        assert c.get("/v1/storage").json()["parts_store"]["enabled"] is True
    assert len(walks) <= 1


def test_guessing_your_own_current_password_is_throttled_like_login(tmp_path):
    c = _admin(tmp_path)
    codes = [c.post("/v1/users/ada/password",
                    json={"current_password": f"wrong-guess-number-{i}", "new_password": PW + "2"}).status_code
             for i in range(12)]
    assert codes == [403] * 10 + [429] * 2
    # Even the right password waits now, so the count cannot be probed around.
    assert c.post("/v1/users/ada/password",
                  json={"current_password": PW, "new_password": PW + "2"}).status_code == 429


def test_a_right_current_password_clears_the_count_of_wrong_ones(tmp_path):
    c = _admin(tmp_path)
    for i in range(9):
        assert c.post("/v1/users/ada/password",
                      json={"current_password": f"wrong-guess-number-{i}", "new_password": PW + "2"}).status_code == 403
    assert c.post("/v1/users/ada/password", json={"current_password": PW, "new_password": PW + "2"}).status_code == 200
    assert c.post("/v1/users/ada/password",
                  json={"current_password": "wrong-once-more-x", "new_password": PW}).status_code == 403


def test_a_canary_target_the_database_refuses_answers_409_with_its_reason(tmp_path, monkeypatch):
    c = _admin(tmp_path)

    def refuse(*a, **kw):
        raise ValueError("build B is blocked")

    monkeypatch.setattr(db, "set_worker_target", refuse)
    r = c.put("/v1/workers/w9/target", json={"build": None})
    assert r.status_code == 409 and "blocked" in r.json()["detail"], r.text

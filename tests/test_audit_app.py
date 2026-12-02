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

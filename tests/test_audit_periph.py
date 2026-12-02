"""Audit fixes at the edges: push delivery, the done folder's archives, the CLI's
DSN handling and the export's card. Each test is one case that went wrong."""

from __future__ import annotations

import pathlib
import sys
import time
from types import SimpleNamespace

import pytest

from casebroker import archives, cli, db, push
from test_push import Outbox, _env, admin, app, browser, conn, subscribe  # noqa: F401 -- fixtures

CASE = "v2-00e76e426bea6d52"


@pytest.mark.parametrize("answer", [503, 429, None])
def test_a_push_service_that_is_down_does_not_cost_the_subscription(app, admin, conn, answer):  # noqa: F811
    sub, _, _ = browser()
    subscribe(admin, sub, ["queue_empty"])
    notice = [push.Notice("queue_empty", "Queue empty", "x", "/")]
    for _ in range(push.DROP_AFTER + 1):
        assert push.deliver(conn, notice, int(time.time()), send=Outbox(answer))["failed"] == 1
    assert push.send_test(conn, db.push_subscription(conn, sub["endpoint"]), send=Outbox(answer))["dropped"] is False
    assert db.push_subscription(conn, sub["endpoint"])["failures"] == 0


@pytest.mark.parametrize("cut", [0, 40])
def test_an_archive_that_is_empty_or_cut_short_is_corrupt_not_complete(tmp_path, cut, capsys):
    import io
    import tarfile
    whole = tmp_path / "whole.tar.gz"
    with tarfile.open(whole, "w:gz") as tf:
        data = b"x" * 4096
        info = tarfile.TarInfo(f"{CASE}/U")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    (tmp_path / "done").mkdir()
    (tmp_path / "done" / f"{CASE}.tar.gz").write_bytes(whole.read_bytes()[:cut])
    (found,) = archives.scan(tmp_path / "done")
    assert found.state == "corrupt"


def test_a_manifest_part_with_no_archive_name_is_skipped(tmp_path):
    import io
    import json
    import tarfile
    with tarfile.open(tmp_path / f"{CASE}.tar.gz", "w:gz") as tf:
        data = json.dumps({"parts": [{"sha256": "0" * 64}]}).encode()
        info = tarfile.TarInfo(f"{CASE}/manifest.json")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    assert archives.status(tmp_path, CASE, verify=True).state == "complete"


def test_a_dsn_keeps_its_query_string_and_its_own_sslmode(monkeypatch, tmp_path):
    dsn = "postgresql://admin:pw@postgres:5432/case-broker?sslmode=disable"
    # One folder down: doctor also reads ../*/.env, and pytest's tmp folders are siblings.
    (tmp_path / "w").mkdir()
    monkeypatch.chdir(tmp_path / "w")
    for name in cli.DSN_ENV:
        monkeypatch.delenv(name, raising=False)
    pathlib.Path(".env").write_text(f'CASEBROKER_DB="{dsn}"\n')
    assert cli._dsn_candidates(None) == [(".env", dsn)]
    assert cli._dsn_candidates(f"it is {dsn}.") == [("--dsn", dsn)], "a sentence's full stop"
    assert "pw" not in cli._redact(dsn) and cli._redact(dsn).endswith("?sslmode=disable")

    asked = []

    def connect(d, **kw):
        asked.append(d)
        raise RuntimeError("no database in this test")

    monkeypatch.setitem(sys.modules, "psycopg", SimpleNamespace(connect=connect))
    cli._check_dsn(dsn)
    cli._check_dsn(dsn.split("?")[0])
    assert asked == [dsn, dsn.split("?")[0] + "?sslmode=require"]


def test_an_export_that_stops_half_way_leaves_no_card(tmp_path, monkeypatch):
    pytest.importorskip("pyarrow")
    import test_export
    from casebroker import export
    from fastapi.testclient import TestClient
    from casebroker.app import create_app

    broker = create_app(db_path=str(tmp_path / "b.sqlite"), tokens=["w"], readonly_tokens=["r"])
    test_export._seed(TestClient(broker))
    http = TestClient(broker, headers={"Authorization": "Bearer r"})
    out = tmp_path / "ds"
    assert export.run(test_export.opts(out), http, say=lambda _m: None) == 0
    assert (out / export.CARD).is_file()

    def stop(*a, **kw):
        raise KeyboardInterrupt

    monkeypatch.setattr(export, "_write_parquet", stop)
    with pytest.raises(KeyboardInterrupt):
        export.run(test_export.opts(out), http, say=lambda _m: None)
    assert not (out / export.CARD).exists()


def test_a_manifest_that_is_not_json_is_corrupt_not_complete(tmp_path):
    import io
    import tarfile
    with tarfile.open(tmp_path / f"{CASE}.tar.gz", "w:gz") as tf:
        data = b'{"parts": [{"archive"'
        info = tarfile.TarInfo(f"{CASE}/manifest.json")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    assert archives.status(tmp_path, CASE).state == "corrupt"


def test_a_verified_part_leaves_the_incoming_count_and_a_vanished_file_is_not_an_error(tmp_path, monkeypatch):
    import hashlib
    from casebroker import partstore
    store = partstore.PartStore(tmp_path, reserve_bytes=0, max_bytes=50)
    a, b = b"a" * 30, b"b" * 20
    sha_a, sha_b = hashlib.sha256(a).hexdigest(), hashlib.sha256(b).hexdigest()
    store.admit(sha_a, 30)
    store.append(sha_a, 30, 0, [a])
    store._usage = None                                 # the 60 s walk comes round mid-upload
    store._failed[sha_a] = "an earlier try"
    assert store._usage_cached().incoming_bytes == 30
    assert store.complete(sha_a, 30) == "stored"
    assert store._usage_cached().incoming_bytes == 0 and sha_a not in store._failed
    assert store.admit(sha_b, 20) == 0, "30 stored + 20 to come is the limit, not past it"

    (store.incoming / "gone").symlink_to(tmp_path / "nowhere")   # stat() raises, as a file moved away does
    assert store.usage().bytes == 30


def test_a_field_record_with_no_grid_is_one_problem_not_a_traceback():
    np = pytest.importorskip("numpy")
    from casebroker import export
    rec = {"direction": "case_000", "x0": None, "y0": 0.0, "spacing_m": 2.0}
    with pytest.raises(export._Failed):
        export._write_array(None, CASE, rec, np.zeros((2, 3)), "0" * 64)

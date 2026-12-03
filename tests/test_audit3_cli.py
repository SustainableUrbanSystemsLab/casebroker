"""Third audit, the CLI: an error is named for what it is, one password rule,
and a broker that is not there is an answer, not a traceback."""
from __future__ import annotations

import io
import pathlib
import sys
import urllib.error

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from casebroker import cli, db  # noqa: E402


def _create(monkeypatch, path, password="correct horse battery\n"):
    monkeypatch.setattr(sys, "stdin", io.StringIO(password))
    return cli.main(["account", "create", "--db", str(path), "--username", "ada",
                     "--role", "admin", "--password-stdin"])


def test_account_create_says_already_exists_only_for_a_name_that_is_taken(
        tmp_path, monkeypatch, capsys):
    path = tmp_path / "broker.db"
    assert _create(monkeypatch, path) == 0
    assert _create(monkeypatch, path) == 1
    assert "already exists" in capsys.readouterr().err

    def lost(*a, **kw):
        raise OSError("connection lost")

    monkeypatch.setattr(db, "create_user", lost)
    with pytest.raises(OSError):
        _create(monkeypatch, path)
    assert "already exists" not in capsys.readouterr().err


def test_an_account_made_from_a_file_with_windows_line_ends_can_log_in(tmp_path, monkeypatch):
    from casebroker import auth
    path = tmp_path / "broker.db"
    assert _create(monkeypatch, path, "correct horse battery\r\n") == 0
    stored = db.connect(str(path)).execute("SELECT password_hash FROM users").fetchone()[0]
    assert auth.verify_password("correct horse battery", stored)


class _Unreachable:
    addheaders: list = []

    def open(self, req, timeout=None):
        raise urllib.error.URLError("connection refused")


def test_an_unreachable_broker_is_status_zero_with_the_reason_not_a_traceback(capsys):
    assert cli._call(_Unreachable(), "http://x", "GET", "/v1/releases") == (
        0, {"detail": "connection refused"})
    assert cli._put_bytes(_Unreachable(), "http://x", "/up", b"x") == (
        0, {"detail": "connection refused"})


def test_release_list_against_an_unreachable_broker_says_so(monkeypatch, capsys):
    monkeypatch.setattr(cli.urllib.request, "build_opener", _Unreachable)
    assert cli.main(["release", "list", "--broker", "http://x"]) != 0
    assert "connection refused" in capsys.readouterr().err


def test_an_admin_command_against_an_unreachable_broker_says_why_it_cannot_reach_it(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_cookie_opener", _Unreachable)
    assert cli.main(["release", "rollback", "--broker", "http://x", "--username", "ada"]) == 1
    assert "cannot reach http://x (connection refused)" in capsys.readouterr().err

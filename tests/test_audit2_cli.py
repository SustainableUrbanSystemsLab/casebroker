"""Second audit, the CLI: a write command must not guess its database, and a
rotation check must actually send the token it is checking."""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from casebroker import cli, db  # noqa: E402


def test_account_and_init_db_commands_do_not_take_a_dsn_from_a_file_nearby(
        tmp_path, monkeypatch, capsys):
    mine = tmp_path / "mine"
    mine.mkdir()
    (tmp_path / "shop").mkdir()
    (tmp_path / "shop" / ".env").write_text(
        "DATABASE_URL=postgres://shop:secret@db.example:5432/shop\n")
    (mine / ".env").write_text("CASEBROKER_DB=postgres://old:secret@db.example:5432/old\n")
    monkeypatch.chdir(mine)
    for env in cli.DSN_ENV:
        monkeypatch.delenv(env, raising=False)
    opened = []
    monkeypatch.setattr(db, "connect", lambda dsn: opened.append(dsn))

    assert cli.main(["init-db"]) != 0
    assert cli.main(["account", "delete", "--username", "ada"]) != 0
    assert opened == []
    assert "pass --db" in capsys.readouterr().err


def test_token_check_expect_none_sends_the_token_from_the_environment(monkeypatch):
    monkeypatch.setenv("CASEBROKER_WRITE_TOKENS", "old-token")
    sent = []

    def whoami(broker, path, token, timeout=30.0):
        sent.append(token)
        return {"scope": "write", "auth": "token"}

    monkeypatch.setattr(cli, "_get", whoami)
    # The old token still works, so "prove it is dead" has to fail.
    assert cli.main(["token", "check", "--broker", "http://x", "--expect", "none"]) == 1
    assert sent == ["old-token"]

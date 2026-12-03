"""Third audit, the scripts: each test fails without its fix.

The shell scripts run under bash with the stand-ins of test_pace_scripts.py (sbatch, squeue,
sleep, ...) plus a fake podman, rsync and CLI where a script needs one.
"""
from __future__ import annotations

import re
import shutil

import pytest

from casebroker import db, push
from test_pace_scripts import BASH, ROOT, _run, _submissions, cluster  # noqa: F401 -- cluster is a fixture
from test_push import Outbox, _env, add_cases, admin, app, browser, conn, later, subscribe  # noqa: F401 -- fixtures

needs_bash = pytest.mark.skipif(BASH is None, reason="bash is not installed")


def _stub(cluster, name, text):  # noqa: F811
    p = cluster["tmp"] / "stubs" / name
    p.write_text("#!/bin/bash\n" + text)
    p.chmod(0o755)


@needs_bash
def test_broker_admin_passes_the_password_as_written(cluster):  # noqa: F811
    """admin.env is read as text: `$3`, spaces and a trailing space are part of the password."""
    tmp = cluster["tmp"]
    (tmp / "scripts").mkdir()
    shutil.copy(ROOT / "scripts" / "broker-admin.sh", tmp / "scripts")
    py = tmp / ".venv" / "bin" / "python"
    py.parent.mkdir(parents=True)
    py.write_text('#!/bin/bash\nprintf "%s\\n" "$@" > "$CALLS"\ncat > "$CALLS.stdin"\n')
    py.chmod(0o755)
    password = "Tr0ub4 dor$3xyz#9`id` "
    env = tmp / "admin.env"
    env.write_text(f"# a comment\nCASEBROKER_URL=https://broker.test\r\nCASEBROKER_RELEASE_USER=ada\n"
                   f"OTHER=$(touch {tmp}/ran)\nCASEBROKER_RELEASE_PASSWORD={password}\n")
    r = _run(cluster, tmp / "scripts" / "broker-admin.sh", "release", "target", "1.2.3",
             CASEBROKER_ADMIN_ENV=env)
    assert r.returncode == 0, r.stderr
    assert (tmp / "calls.log.stdin").read_text() == password + "\n"
    assert (tmp / "calls.log").read_text().splitlines() == [
        "-m", "casebroker.cli", "release", "target", "1.2.3",
        "--broker", "https://broker.test", "--username", "ada", "--password-stdin"]
    assert not (tmp / "ran").exists(), "no line of admin.env is run"


@needs_bash
@pytest.mark.parametrize("template", ["standalone_solve_template.sbatch", "standalone_solve_template_ice.sbatch"])
def test_a_solver_that_only_logs_an_error_does_not_chain_forever(cluster, template):  # noqa: F811
    tmp = cluster["tmp"]
    persist = tmp / "persist"
    (persist / "mesh").mkdir(parents=True)
    (persist / "case_270").mkdir()
    script = tmp / "solve.sbatch"
    script.write_text(re.sub(r'(?m)^PERSIST=.*$', f'PERSIST="{persist}"',
                             (ROOT / "slurm" / template).read_text()))
    # The solver dies at start: its error text still lands in 12.log (>> on a resume).
    _stub(cluster, "podman", 'case " $* " in *" run "*) echo "${SOLVER_SAYS:-FOAM FATAL ERROR: cannot read latestTime}"'
                             ' >> "$TMPDIR/CASETAG/case_270/12.log"; exit 1 ;; esac\n')
    _stub(cluster, "rsync", 'cp -R "${@: -2:1}." "${@: -1}"\n')

    def chunk(n, **extra):
        scratch = tmp / f"scratch{n}"          # node-local scratch is new on every job
        scratch.mkdir()
        return _run(cluster, script, TMPDIR=scratch, **extra).stdout

    assert "made no progress (attempt 1/2)" in chunk(1)
    out = chunk(2)
    assert "FAILED: 2 consecutive chunks" in out and "NOT re-chaining" in out
    assert len(_submissions(cluster)) == 1, "one retry, then the breaker holds"
    # A real solver step is progress: the chain goes on and the count starts again.
    assert "made progress this chunk" in chunk(3, SOLVER_SAYS="Time = 5s")
    assert len(_submissions(cluster)) == 2 and not (persist / ".failcount").exists()


@needs_bash
def test_submit_workers_takes_a_relative_script_as_the_puma_header_says(cluster):  # noqa: F811
    shutil.copy(ROOT / "slurm" / "puma_e3d_node.sbatch", cluster["bin"])
    documented = re.search(r"submit_workers\.sh (chain \d+ --script puma_e3d_node\.sbatch)`",
                           (ROOT / "slurm" / "puma_e3d_node.sbatch").read_text())
    assert documented, "the header's example puts the mode first"
    # From the folder above bin: the script changes to ~/windcomfort before it calls sbatch.
    r = _run(cluster, ROOT / "slurm" / "submit_workers.sh", "chain", "2",
             "--script", "home/windcomfort/bin/puma_e3d_node.sbatch")
    assert r.returncode == 0, r.stderr
    subs = _submissions(cluster)
    assert len(subs) == 2 and all(s[-1] == str(cluster["bin"] / "puma_e3d_node.sbatch") for s in subs)


def test_a_park_sweep_is_not_announced_and_a_lease_time_quarantine_is(app, admin, conn):  # noqa: F811
    sub, _, _ = browser()
    subscribe(admin, sub, ["case_quarantined"])
    push.tick(conn, later(), send=Outbox())
    add_cases(conn, 3)
    db.park_cases(conn, ["c0", "c1"], "wrong latitude: mirrored tile", dry_run=False)
    out = Outbox()
    push.tick(conn, later(), send=out)
    assert out.sent == [], "an operator's own sweep"
    # No worker either, but nobody asked for this one.
    assert push._from_event({"event": "quarantined", "case_id": "c2", "worker_id": None,
                             "detail": "attempts exhausted (3); found by w1"}) is not None

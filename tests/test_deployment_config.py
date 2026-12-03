"""What the shipped deployment files actually configure.

These are text assertions over compose.yaml and .env.example rather than
behaviour tests, because the bug they exist for lived entirely in configuration
and no amount of application testing could have caught it: compose forwarded a
variable to the container only by NAMING it -- there was no `env_file:` on the
broker service -- so dropping a name silently stopped that credential reaching
the service, while every test that constructs the app directly kept passing.

That is a fail-OPEN. Every deployment predating the write/read rename has
`CASEBROKER_TOKENS` in its `.env`, since it is the only name the old compose
would accept; forwarding only the new spellings means `docker compose up -d`
after a pull restarts the broker with no tokens at all, on a public TLS
endpoint, while the live workers carry on as though nothing had changed.
"""

from __future__ import annotations

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
COMPOSE = (ROOT / "compose.yaml").read_text()
ENV_EXAMPLE = (ROOT / ".env.example").read_text()


def _forwarded(text: str) -> set[str]:
    """Environment names compose actually passes to the broker service."""
    service = text.split("services:", 1)[1].split("caddy:", 1)[0]
    body = service.split("environment:", 1)[1]
    return {m.group(1) for m in re.finditer(r"^\s+(CASEBROKER_\w+):", body, re.M)}


def test_compose_forwards_every_credential_variable_the_app_reads():
    """Including the DEPRECATED spellings. app.py collapses canonical-or-legacy
    and refuses the both-set-to-different-values case, so forwarding both is
    safe -- and not forwarding the legacy pair disarms every deployment that
    still uses it."""
    assert {
        "CASEBROKER_DB",
        "CASEBROKER_WRITE_TOKENS",
        "CASEBROKER_READ_TOKENS",
        "CASEBROKER_TOKENS",
        "CASEBROKER_READONLY_TOKENS",
        "CASEBROKER_SETUP_TOKEN",
    } <= _forwarded(COMPOSE)


def test_compose_requires_no_credential_to_start():
    """A `:?` on a token variable made compose refuse to start without it. That
    was the old guard against an unauthenticated broker; an ACCOUNT is the guard
    now, so the variable is optional -- but every one of them must then carry a
    `:-` default, or compose fails on a deployment that legitimately sets none."""
    for name in _forwarded(COMPOSE) - {"CASEBROKER_DB"}:
        assert re.search(r"%s: \$\{%s:-" % (name, name), COMPOSE), name
        assert not re.search(r"%s: \$\{%s:\?" % (name, name), COMPOSE), name


def test_the_documented_first_command_needs_nothing_uncommented():
    """`cp .env.example .env && docker compose up -d` is the documented
    sequence. It died before starting when compose demanded a variable
    .env.example did not define, so nothing in .env.example may be required."""
    required = {m.group(1) for m in
                re.finditer(r"\$\{(\w+):\?", COMPOSE)}
    uncommented = {m.group(1) for m in
                   re.finditer(r"^([A-Z_]+)=", ENV_EXAMPLE, re.M)}
    assert required <= uncommented, (
        "compose requires %s, which .env.example does not set"
        % sorted(required - uncommented))


def test_env_example_names_only_variables_the_app_actually_reads():
    """A stale name in the shipped example is a credential an operator believes
    they set and the service never sees.

    Scanned across the whole package rather than `app.py` alone: the memory
    ceilings the footprints path needs are read in `footprints.py`, and a check
    that only knew about `app.py` would have called them stale.
    """
    pkg = "\n".join(f.read_text() for f in sorted((ROOT / "casebroker").glob("*.py")))
    for name in re.findall(r"^#?([A-Z_]*CASEBROKER\w+)=", ENV_EXAMPLE, re.M):
        assert name in pkg or name in COMPOSE, name


def test_every_casebroker_variable_in_env_example_reaches_the_broker_under_both_compose_files():
    """Setting CASEBROKER_PG_POOL=8 in .env did nothing, with no error: neither
    compose file named it. `env_file:` carries every name; an `environment:`
    entry wins over it, so one that does not read ${NAME} would drop the .env
    value again."""
    names = set(re.findall(r"^#? ?(CASEBROKER_\w+)=", ENV_EXAMPLE, re.M))
    assert "CASEBROKER_PG_POOL" in names
    for path in ("compose.yaml", "deploy/self-hosted/compose.yaml"):
        broker = re.split(r"\n  \w+:\n", (ROOT / path).read_text().split("\n  broker:\n", 1)[1])[0]
        # Not the `path:`/`required:` form: Compose older than 2.24 rejects it.
        assert re.search(r"^    env_file: \.env$", broker, re.M), path
        for name, value in re.findall(r"^\s+(CASEBROKER_\w+): (.*)$", broker, re.M):
            # The self-hosted database is this project's own Postgres service.
            if name in names and (path, name) != ("deploy/self-hosted/compose.yaml", "CASEBROKER_DB"):
                assert "${%s:-" % name in value, (path, name)


def test_only_the_tip_of_main_moves_the_latest_image():
    """Two pushes a minute apart finished out of order, and the older commit's
    job pushed :latest last -- Watchtower then ran old code until the next push."""
    wf = (ROOT / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
    before, guarded = wf.split('if [ "$(git rev-parse FETCH_HEAD)" = "$GITHUB_SHA" ]; then', 1)
    assert 'docker push "$image:latest"' not in before
    assert 'docker push "$image:latest"' in guarded
    assert "git fetch -q origin main" in before


# -- the production-database CI job: what an unusable credential must do -----
#
# Run as a SUBPROCESS pytest rather than by calling the fixture, because the
# thing being pinned is the exit code of the whole run -- that is what turns a
# CI job red or green, and it is not observable from inside the session the
# fixture belongs to.

def _pg_suite(env_extra: dict) -> "tuple[int, str]":
    import os
    import subprocess
    import sys
    env = dict(os.environ)
    # A DSN that cannot possibly connect, pointed at a port nothing listens on,
    # so this test never touches a real database of any kind.
    env["CASEBROKER_TEST_PG_DSN"] = "postgresql://nobody:wrong@127.0.0.1:5/nothing"
    env.pop("CASEBROKER_TEST_PG_REQUIRED", None)
    env.pop("GITHUB_STEP_SUMMARY", None)
    env.update(env_extra)
    r = subprocess.run(
        [sys.executable, "-m", "pytest", str(ROOT / "tests" / "test_db_postgres.py"),
         "-rs", "-p", "no:cacheprovider"],
        capture_output=True, text=True, env=env, cwd=str(ROOT), timeout=300)
    return r.returncode, r.stdout + r.stderr


def test_an_unusable_production_credential_skips_rather_than_failing():
    """A stale DBSTRING said nothing about the commit under test, and turned
    main red anyway -- on a branch that gates deploys, which trains people to
    ignore a red X. It is also inconsistent: with the secret ABSENT the same
    job went green having tested exactly as much (nothing), because the
    module's skipif fires. The line belongs at "did this coverage run", not at
    "is a secret set"."""
    code, out = _pg_suite({})
    assert code == 0, out[-3000:]
    assert "19 skipped" in out or "skipped" in out


def test_the_skip_says_why_rather_than_passing_silently():
    """The real hazard of a skip is coverage that quietly stops running. -rs is
    what makes the reason visible: with -v alone pytest prints a bare SKIPPED,
    and a print() inside the fixture is swallowed by pytest's own capture and
    discarded for a skip -- so the reason has to travel this way."""
    code, out = _pg_suite({})
    assert code == 0
    assert "Postgres tests did not run" in out, out[-3000:]


def test_github_gets_the_reason_on_the_run_page(tmp_path):
    """$GITHUB_STEP_SUMMARY is a FILE, so it survives the output capture that
    eats a printed annotation."""
    summary = tmp_path / "summary.md"
    code, _ = _pg_suite({"GITHUB_ACTIONS": "true", "GITHUB_STEP_SUMMARY": str(summary)})
    assert code == 0
    written = summary.read_text(encoding="utf-8")
    assert "Postgres coverage skipped" in written
    assert "Postgres tests did not run" in written


def test_required_turns_an_unusable_credential_back_into_a_failure():
    """The escape hatch for a deployment that would rather CI enforce this
    coverage than report on it."""
    code, out = _pg_suite({"CASEBROKER_TEST_PG_REQUIRED": "1"})
    assert code == 1, out[-3000:]
    assert "refused the pre-flight connection" in out


def test_the_server_image_waits_for_the_postgres_suite():
    """Production is Postgres. Before publish-image waited for the throwaway
    Postgres job, a change that broke only the Postgres branch of db.py was
    pushed to GHCR, and Watchtower put it live, while that job was red."""
    wf = (ROOT / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
    publish = wf.split("publish-image:", 1)[1]
    needs = publish.split("needs:", 1)[1].split("\n", 1)[0]
    for job in ("sqlite", "postgres-throwaway", "docker", "version"):
        assert job in needs, f"publish-image must wait for {job}"
    assert "secrets.DBSTRING" not in wf, "no CI job points the suite at the production database"
    # A skip exits 0: connect() applies the schema, so DDL Postgres refuses looked
    # like "unreachable" and the gate went green without running one test.
    gate = wf.split("postgres-throwaway:", 1)[1].split("\n  docker:", 1)[0]
    assert 'CASEBROKER_TEST_PG_REQUIRED: "1"' in gate, "the Postgres gate must fail, not skip"


def test_a_pull_request_is_held_to_the_push_rule_before_it_merges():
    """A branch of two commits and one bump passed the pull request check, then
    failed commit by commit on main after a merge commit -- and the image was not
    published. A red tip that skips :latest must at least say so."""
    wf = (ROOT / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
    pr = wf.split('if [ "$EVENT" = "pull_request" ]; then', 1)[1].split("else", 1)[0]
    assert '--check --range "origin/$BASE..HEAD"' in pr
    assert "::warning::not main's tip" in wf

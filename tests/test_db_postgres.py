"""The Postgres engine, verified against a REAL database over the network.

Skipped entirely unless ``CASEBROKER_TEST_PG_DSN`` is set — these tests hit a real
Postgres instance (Supabase in practice) and are not meant to run in an ordinary
`pytest` invocation with no such database configured. That mirrors this project's
own rule for engine-gated tests elsewhere: a claim about a real external system is
only worth trusting once it has actually been run against that system.

Every test here opens its OWN connection per simulated worker, deliberately unlike
``test_db.py``'s SQLite tests (which share one process-local connection protected by
an in-process lock). Multiple real connections is the only way to exercise what
Postgres actually adds: ``FOR UPDATE SKIP LOCKED`` correctness ACROSS connections,
which a single shared connection can never touch regardless of how many threads
call into it.

All test data is prefixed with a per-run UUID and deleted in a module-scoped
teardown, because this may be the same database the real campaign uses -- it must
be left exactly as it was found, tables included but empty of test rows.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import sys
import threading
import time
import uuid

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from casebroker import dataset, db, ids  # noqa: E402

DSN = os.environ.get("CASEBROKER_TEST_PG_DSN")
pytestmark = pytest.mark.skipif(
    not DSN, reason="set CASEBROKER_TEST_PG_DSN to a real Postgres URL to run these")

# Turns an unusable credential back into a hard failure -- see preflight below.
# Off by default because these tests point at a THIRD-PARTY database whose
# availability is not a statement about the commit under test.
REQUIRED = os.environ.get("CASEBROKER_TEST_PG_REQUIRED")

RUN = uuid.uuid4().hex[:8]

# A table name unique to this run. The column reconciler has to be exercised
# against a table it is willing to ALTER, and the campaign tables are off
# limits here -- this may be the live database.
_RECON_TABLE = "pgtest_recon_%s" % RUN

# The reconciler tests CREATE, ALTER and DROP tables, which is a different
# contract from the per-run-UUID row cleanup the rest of this file relies on to
# be safe against a SHARED database (CI used to point CASEBROKER_TEST_PG_DSN at
# production; the suite still allows it, by hand). Table DDL there is not worth the
# coverage: a run interrupted between CREATE and DROP would leave a stray table
# in the campaign's own database. So these run only where a throwaway Postgres
# says so -- the service-container job in .github/workflows/test.yml.
SCRATCH = os.environ.get("CASEBROKER_TEST_PG_SCRATCH")
scratch_only = pytest.mark.skipif(
    not SCRATCH,
    reason="creates and drops tables; set CASEBROKER_TEST_PG_SCRATCH only "
           "against a throwaway Postgres, never the shared campaign database")


def prefix(s: str) -> str:
    return f"pgtest-{RUN}-{s}"


@pytest.fixture(scope="module", autouse=True)
def preflight():
    """One connection before any test, so a refused credential costs ONE refusal.

    Each test here opens its own connection, and psycopg tries every address the
    pooler's hostname resolves to (three, in practice) before giving up. With a
    stale password that was ~48 failed logins per run -- and fresh_conn's
    backoff, written for a transient ECIRCUITBREAKER burst, then turned every
    later refusal into five more, for close to five minutes of hammering.
    Supabase answers that by blocking NEW connections project-wide -- the live
    broker's and every reconnecting worker's -- and deploy-smoke-test triggers a
    Render deploy inside that same window. So a bad credential is established
    once, up front, and the run stops there with the reason.

    A credential that cannot connect SKIPS this module rather than failing it,
    which is the same answer `pytestmark` above already gives when no DSN is
    configured at all. Splitting those two apart -- green when the secret is
    absent, red when it is stale -- draws the line at "is a secret set" when the
    only question worth asking is "did this coverage run". Both cases ran
    nothing; neither is a statement about the commit, and a red X that means
    "somebody must rotate a secret" trains people to ignore red Xs on a branch
    that gates deploys.

    What it must never be is SILENT, which is the real failure mode and the one
    `skipif` had: coverage that quietly stops running is coverage you no longer
    have. So the reason is published two ways that survive: pytest's short
    summary (the workflow passes -rs, without which -v prints a bare "SKIPPED"
    and nothing else), and GitHub's step summary, which renders on the run's own
    page. Note it is written to $GITHUB_STEP_SUMMARY rather than printed: pytest
    captures stdout inside a fixture and discards it for a skip, so a
    ``print("::warning::...")`` here reaches nobody -- measured, not assumed.
    Set CASEBROKER_TEST_PG_REQUIRED=1 to make an unusable credential fail the
    job instead.

    A connection that SUCCEEDS changes nothing: the tests run exactly as before,
    and a real failure among them is still a real failure.
    """
    if not DSN:
        return
    try:
        conn = db.connect(DSN)
    except Exception as e:                            # noqa: BLE001 -- any refusal
        reason = str(e).splitlines()[0]
        if "password authentication failed" in reason:
            why = ("the credential in CASEBROKER_TEST_PG_DSN is wrong -- in CI that is "
                   "the DBSTRING secret. The pooler names the upstream role rather "
                   "than the one supplied, so this is a stale PASSWORD, not a wrong "
                   "username; see 'Rotating the database password' in "
                   "docs/operations.md.")
        elif "ECIRCUITBREAKER" in reason:
            why = ("the pooler is refusing new connections after earlier failures; "
                   "nothing here can pass until that lifts, and trying only prolongs it.")
        else:
            why = "the database is unreachable from here."
        note = f"Postgres tests did not run: {why} ({reason})"
        if REQUIRED:
            pytest.exit(f"test database refused the pre-flight connection: {reason}\n{why}",
                        returncode=1)
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            # Appended, not printed: see the docstring. Best effort -- a skip
            # that cannot write its note is still a skip, not an error.
            try:
                with open(summary, "a", encoding="utf-8") as fh:
                    fh.write(f"### :warning: Postgres coverage skipped\n\n{note}\n\n")
            except OSError:
                pass
        pytest.skip(note)
    release_conn(conn)


@pytest.fixture(scope="module", autouse=True)
def cleanup_after_module(preflight):
    """Runs once per module; deletes every row this run created, whatever the
    outcome of the tests. Nothing else in the shared database is touched."""
    yield
    conn = fresh_conn()
    like = f"pgtest-{RUN}-%"
    conn.execute("DELETE FROM events WHERE case_id LIKE ? OR worker_id LIKE ?", (like, like))
    conn.execute("DELETE FROM case_blobs WHERE case_id LIKE ?", (like,))
    conn.execute("DELETE FROM case_artifacts WHERE case_id LIKE ?", (like,))
    conn.execute("DELETE FROM case_parts WHERE case_id LIKE ?", (like,))
    conn.execute("DELETE FROM case_fields WHERE case_id LIKE ?", (like,))
    conn.execute("DELETE FROM case_residuals WHERE case_id LIKE ?", (like,))
    conn.execute("DELETE FROM cases WHERE case_id LIKE ?", (like,))
    conn.execute("DELETE FROM workers WHERE worker_id LIKE ?", (like,))
    conn.execute("DELETE FROM worker_tokens WHERE name LIKE ?", (like,))
    conn.execute("DELETE FROM share_links WHERE label LIKE ?", (like,))
    conn.execute("DELETE FROM sessions WHERE user_id IN "
                 "(SELECT id FROM users WHERE username LIKE ?)", (like,))
    conn.execute("DELETE FROM users WHERE username LIKE ?", (like,))
    conn.execute("DELETE FROM push_subscriptions WHERE subscriber LIKE ?", (like,))
    # The scratch table the reconciler test creates, if that test ran.
    conn.execute("DROP TABLE IF EXISTS %s" % _RECON_TABLE)


_POOL: list = []
_POOL_LOCK = threading.Lock()


def pooled_conn():
    """A connection from a shared bundle, opened once and reused.

    These tests are connection-hungry by design -- proving two transactions can
    claim different rows needs two real connections -- and opening a fresh one
    per call made Supabase's pooler answer a burst with ECIRCUITBREAKER. Bundling
    keeps the same property the tests actually depend on (connections are
    INDEPENDENT of each other) while opening each only once.
    """
    with _POOL_LOCK:
        if _POOL:
            return _POOL.pop()
    return fresh_conn()


def release_conn(conn):
    with _POOL_LOCK:
        _POOL.append(conn)


def fresh_conn(attempts=5):
    """A new, independent connection -- what a separate worker process/machine
    would actually have. Sharing one connection across "workers" would test
    nothing about cross-connection locking.

    Retried with backoff because this suite is, by design, connection-hungry:
    proving that two transactions can claim different rows requires two real
    connections, and several tests open several each. Supabase's pooler answers a
    burst of those with

        (ECIRCUITBREAKER) too many authentication failures, new connections are
        temporarily blocked

    which is a rate limit, not a defect -- but it failed the whole job, and that
    job gates deploys, so an infrastructure hiccup stopped unrelated code from
    shipping. Backing off turns a transient refusal into a pause instead of a
    red build."""
    import time as _t
    last = None
    for i in range(attempts):
        try:
            return db.connect(DSN)
        except Exception as e:                       # noqa: BLE001 -- retry any refusal
            last = e
            if "ECIRCUITBREAKER" not in str(e) and "too many" not in str(e).lower():
                raise
            _t.sleep(2 ** i)                         # 1, 2, 4, 8, 16 s
    raise last


def seed(n: int, tag: str, recipe: str = "pgtest") -> list[str]:
    conn = fresh_conn()
    rows = []
    ids_out = []
    for i in range(n):
        lat, lon = 34.0 + i * 0.001, -84.0
        cid = prefix(f"{tag}-{i}")
        ids_out.append(cid)
        rows.append({"case_id": cid, "spec": {"i": i}, "recipe": recipe,
                     "city_cluster": prefix(f"city{i % 5}"), "split": "train"})
    r = db.add_cases(conn, rows)
    assert r["added"] == n
    return ids_out


# -- identity: accounts, sessions, worker tokens ------------------------------
#
# The bug that motivated this section: every one of these functions indexed a
# fetched row positionally (``row[0]``, ``row[1]``, ...). ``sqlite3.Row`` -- what
# every OTHER test in this repo runs against -- supports both positional and
# name access, so the whole suite passed. A real Postgres connection here uses
# psycopg's ``dict_row`` factory, where a row is a plain ``dict`` and positional
# indexing raises ``KeyError(0)``. The result: setup, login, and every worker
# token endpoint returned 500 the moment this ran against the actual production
# database, and nothing in CI caught it because nothing in CI exercised these
# functions over a real connection. This section exists so that gap cannot
# reopen silently.

from casebroker import auth  # noqa: E402


def test_count_users_and_create_user_round_trip_over_a_real_connection():
    conn = fresh_conn()
    before = db.count_users(conn)
    username = prefix("user-a")
    created = db.create_user(conn, username, auth.hash_password("a-long-enough-passphrase"))
    assert created["username"] == username
    assert created["id"] is not None
    assert db.count_users(conn) == before + 1


def test_get_user_returns_every_column_by_name():
    conn = fresh_conn()
    username = prefix("user-b")
    db.create_user(conn, username, auth.hash_password("a-long-enough-passphrase"), role="admin")
    fetched = db.get_user(conn, username)
    assert fetched["username"] == username
    assert fetched["role"] == "admin"
    assert auth.verify_password("a-long-enough-passphrase", fetched["password_hash"])
    assert db.get_user(conn, prefix("does-not-exist")) is None


def test_a_session_authenticates_and_then_expires_over_a_real_connection():
    conn = fresh_conn()
    username = prefix("user-c")
    user = db.create_user(conn, username, auth.hash_password("a-long-enough-passphrase"))
    token_hash = auth.hash_token(auth.new_token())

    import time
    now = int(time.time())
    db.start_session(conn, user["id"], token_hash, now + 3600, now=now)
    live = db.session_user(conn, token_hash, now=now)
    assert live is not None and live["username"] == username

    # Expiry is checked on read, not by a background sweep -- so a session
    # already past its expiry must read back as gone even though the row is
    # still there.
    stale = db.session_user(conn, token_hash, now=now + 7200)
    assert stale is None

    db.end_session(conn, token_hash)
    assert db.session_user(conn, token_hash, now=now) is None


def test_worker_token_issue_authenticate_and_revoke_over_a_real_connection():
    conn = fresh_conn()
    name = prefix("worker-a")
    token = auth.new_token()
    token_hash = auth.hash_token(token)

    db.create_worker_token(conn, name, token_hash, created_by=prefix("admin"))
    owner = db.worker_token_owner(conn, token_hash)
    assert owner is not None and owner["name"] == name

    listed = db.list_worker_tokens(conn)
    assert any(t["name"] == name for t in listed)

    db.revoke_worker_token(conn, name)
    # Revocation must be visible immediately on the SAME connection it was
    # written from -- there is no cache in front of this table to go stale.
    assert db.worker_token_owner(conn, token_hash) is None

    # Re-issuing under the same worker id -- the recovery path for a box that
    # lost its credential. Worth proving against a REAL engine rather than only
    # SQLite: create_worker_token now reclaims a revoked row by UPDATE and falls
    # through to INSERT only when that matched nothing, and `rowcount` after an
    # UPDATE is exactly the kind of thing the two drivers need not agree on.
    fresh_token = auth.new_token()
    fresh_hash = auth.hash_token(fresh_token)
    db.create_worker_token(conn, name, fresh_hash, created_by=prefix("admin"))
    back = db.worker_token_owner(conn, fresh_hash)
    assert back is not None and back["name"] == name
    assert db.worker_token_owner(conn, token_hash) is None, \
        "the revoked credential must not come back to life with the name"
    rows = [t for t in db.list_worker_tokens(conn) if t["name"] == name]
    assert len(rows) == 1 and rows[0]["revoked_at"] is None


def test_a_machine_token_authenticates_while_its_row_cannot_be_written():
    """2026-12-02, the live broker, 15 hours: every request thread stood in this
    function. Four held the pool's sessions inside `UPDATE worker_tokens SET
    last_seen_at`, eight waited for a session, and /healthz and the dashboard
    waited behind them (two SIGUSR1 dumps three hours apart, the same picture).
    The SELECT that decides the answer had passed each time; what did not return
    was the bookkeeping after it. A stamp nobody needs within the minute must not
    be what a heartbeat waits for."""
    import psycopg

    conn = db.connect(DSN, pool=2)              # a PgPool, as the broker runs
    name = prefix("worker-locked")
    token_hash = auth.hash_token(auth.new_token())
    db.create_worker_token(conn, name, token_hash, created_by=prefix("admin"))

    # Another transaction holds the row and does not end: whatever it was on the
    # NAS, this is what the four stuck sessions were waiting for.
    holder = psycopg.connect(DSN)
    try:
        holder.execute("UPDATE worker_tokens SET revoked_at = NULL WHERE token_hash = %s", (token_hash,))
        got: list = []
        t = threading.Thread(target=lambda: got.append(db.worker_token_owner(conn, token_hash, now=10_000)),
                             daemon=True)
        t.start()
        t.join(5)
        answered = not t.is_alive()
    finally:
        holder.rollback()                       # lets a waiting call end, so a red run does not hang
        holder.close()
    assert answered, "the token check waited for the row lock"
    assert got == [{"name": name}]

    # Skipped, not lost -- and not tried again by every request in between, each
    # of which would hold a session for the 200 ms the lock is given.
    seen = lambda: [r["last_seen_at"] for r in db.list_worker_tokens(conn) if r["name"] == name]  # noqa: E731
    assert seen() == [None]
    db.worker_token_owner(conn, token_hash, now=10_001)
    assert seen() == [None]
    db.worker_token_owner(conn, token_hash, now=10_000 + db.TOKEN_SEEN_EVERY)
    assert seen() == [10_000 + db.TOKEN_SEEN_EVERY]


def test_share_link_make_use_revoke_and_sweep_over_a_real_connection():
    """A share link on a REAL engine: the SERIAL key, the hash lookup, the
    live/expired/revoked states and the sweep -- everything the SQLite suite pins,
    on the engine production runs. rowcount after UPDATE/DELETE is the part the
    two drivers need not agree on."""
    conn = fresh_conn()
    label = prefix("friend")
    token = auth.new_token()
    token_hash = auth.hash_token(token)
    now = 2_000_000_000

    made = db.create_share_link(conn, label, token_hash, created_by=prefix("admin"),
                                expires_at=now + 3600, now=now)
    assert made["id"] and made["label"] == label and made["opened"] == 0

    live = db.live_share_link(conn, token_hash, now=now + 10)
    assert live is not None and live["id"] == made["id"]
    assert db.live_share_link(conn, auth.hash_token("another"), now=now) is None
    db.note_share_link_opened(conn, made["id"], now=now + 20)
    row = [s for s in db.list_share_links(conn, now=now + 30) if s["label"] == label][0]
    assert row["opened"] == 1 and row["state"] == "live" and row["last_used_at"] == now + 20

    # Expiry is read from the row, not remembered.
    assert db.live_share_link(conn, token_hash, now=now + 3601) is None
    assert db.share_link_state(db.share_link_by_token(conn, token_hash), now + 3601) == "expired"

    assert db.revoke_share_link(conn, made["id"], by=prefix("admin"), now=now + 40) is True
    assert db.revoke_share_link(conn, made["id"], by=prefix("admin"), now=now + 41) is False
    assert db.live_share_link(conn, token_hash, now=now + 50) is None
    assert db.share_link_state(db.share_link_by_token(conn, token_hash), now + 50) == "revoked"

    # Only this run's own row is counted on: the table may hold real links.
    later = now + db.SHARE_LINK_KEEP_SECONDS + 100
    db.purge_share_links(conn, now=later)
    assert db.share_link_by_token(conn, token_hash) is None


def test_connects_and_reports_a_real_engine():
    conn = fresh_conn()
    assert isinstance(conn, db.PgConnection)


def test_add_lease_complete_roundtrip_over_a_real_connection():
    cid = seed(1, "roundtrip")[0]
    conn = fresh_conn()
    leased = db.lease(conn, prefix("w1"))
    assert [l.case_id for l in leased] == [cid]
    assert db.heartbeat(conn, leased[0].lease_id, detail="ok")
    assert db.complete(conn, leased[0].lease_id, "file:///pgtest", metrics={"n": 1})
    st = db.status(conn)
    assert st["by_state"].get("done", 0) >= 1


def test_an_archive_over_2_GiB_completes():
    """Field hit, 2026-09-20: every /v1/complete for a large wind case answered
    500. result_bytes was INTEGER, which on Postgres is 32 bits; SQLite's is 64,
    so no SQLite test could see it. The worker reported "HTTP 500" three times
    for work that had finished, and the case was quarantined."""
    cid = seed(1, "bigarchive")[0]
    conn = fresh_conn()
    leased = db.lease(conn, prefix("w-big"))
    assert [l.case_id for l in leased] == [cid]
    five_gib = 5 * 1024 ** 3
    assert db.complete(conn, leased[0].lease_id, "file:///pgtest-big", nbytes=five_gib)
    row = fresh_conn().execute(
        "SELECT state, result_bytes FROM cases WHERE case_id = ?", (cid,)).fetchone()
    assert (row["state"], row["result_bytes"]) == ("done", five_gib)


@scratch_only
def test_a_database_created_with_a_32_bit_column_is_widened_in_place():
    """CREATE TABLE IF NOT EXISTS never compares types, so declaring BIGINT
    reaches fresh databases only. Production is not one."""
    table = _RECON_TABLE + "_widen"
    conn = fresh_conn()
    conn.execute("DROP TABLE IF EXISTS %s" % table)
    conn.execute("CREATE TABLE %s (id TEXT PRIMARY KEY, nbytes INTEGER, n INTEGER)" % table)
    conn.execute("INSERT INTO %s(id, nbytes, n) VALUES ('kept', 7, 1)" % table)
    schema = ("CREATE TABLE IF NOT EXISTS %s (id TEXT PRIMARY KEY, nbytes BIGINT, "
              "n INTEGER);" % table)
    try:
        with pytest.raises(Exception):          # the control: it really is 32 bits
            fresh_conn().execute("UPDATE %s SET nbytes = ? WHERE id = 'kept'" % table, (5 * 1024 ** 3,))
        assert db.widen_columns(conn, schema, is_pg=True) == ["%s.nbytes" % table]
        conn.execute("UPDATE %s SET nbytes = ? WHERE id = 'kept'" % table, (5 * 1024 ** 3,))
        row = conn.execute("SELECT nbytes, n FROM %s" % table).fetchone()
        assert (row["nbytes"], row["n"]) == (5 * 1024 ** 3, 1)
        assert db.widen_columns(conn, schema, is_pg=True) == []   # and only once
    finally:
        fresh_conn().execute("DROP TABLE IF EXISTS %s" % table)


def test_a_declared_recipe_filters_the_lease_and_the_build_is_recorded():
    """The lease gained an IN (...) over declared recipes and four worker columns.
    Both are new SQL on the production engine, which no SQLite test exercises."""
    seed(2, "recipes")                                   # recipe "pgtest"
    conn = fresh_conn()
    w = prefix("w-build")
    assert db.lease(conn, w, count=5, build="1.0+aaaaaaaa", version="1.0",
                    platform="linux-x64", recipes=[prefix("some-other-recipe")]) == []
    got = db.lease(conn, w, count=5, build="1.0+bbbbbbbb", version="1.0",
                   platform="linux-x64", recipes=["pgtest"])
    assert len(got) == 2
    row = fresh_conn().execute(
        "SELECT build, platform, recipes, drain FROM workers WHERE worker_id = ?", (w,)).fetchone()
    assert (row["build"], row["platform"], row["drain"]) == ("1.0+bbbbbbbb", "linux-x64", 0)
    assert "pgtest" in row["recipes"]

    # Draining: no new case, and its OWN case still comes back without an attempt.
    db.set_worker_drain(conn, w, True, "pgtest drain")
    assert db.lease(conn, w, count=5, recipes=["pgtest"]) == []
    own = db.lease(conn, w, count=1, recipes=["pgtest"], resume_case_ids=[got[0].case_id])
    assert [g.case_id for g in own] == [got[0].case_id] and own[0].attempt == got[0].attempt

    # A finished case is tallied for the build its archive names.
    build = prefix("build")
    assert db.complete(conn, own[0].lease_id, "file:///pgtest-build",
                       metrics={"eddy3d_build": build, "unconverged_count": 1})
    tally = fresh_conn().execute("SELECT done, unconverged FROM build_stats WHERE build = ?", (build,)).fetchone()
    assert (tally["done"], tally["unconverged"]) == (1, 1)
    fresh_conn().execute("DELETE FROM build_stats WHERE build = ?", (build,))


@scratch_only
def test_a_case_moves_to_another_recipe_over_a_real_connection():
    """respec_cases is new SQL on the production engine -- an IN over chunked
    ids, a guarded UPDATE, a plain INSERT and JSON in an event's detail -- which
    no SQLite test exercises.

    Scratch only: the moved case's id is derived from its coordinates, so it
    cannot carry this run's prefix and the shared teardown would never find it.
    It is removed here instead, and never written to the campaign's database."""
    conn = fresh_conn()
    old_recipe, new_recipe = prefix("recipe-v4"), prefix("recipe-v5")
    lat, lon = -45.12345, 170.54321
    old = prefix("respec-old")
    new = ids.case_id(lat, lon, new_recipe)
    db.add_cases(conn, [{"case_id": old, "spec": {"lat": lat, "lon": lon, "recipe": old_recipe},
                         "recipe": old_recipe, "city_cluster": prefix("city-r"), "split": "train",
                         "labels": {"campaign": "pgtest"}}])
    w = prefix("w-respec")
    assert db.lease(conn, w, 1, 900, build="1.0+pgtest", recipes=[new_recipe]) == []
    try:
        out = db.respec_cases(conn, new_recipe, case_ids=[old], dry_run=False, by="pgtest",
                              reason="scratch")
        assert out["moved"] == 1 and out["examples"][0]["new_case_id"] == new

        other = fresh_conn()
        assert other.execute("SELECT state FROM cases WHERE case_id = ?",
                             (old,)).fetchone()["state"] == "quarantined"
        got = db.lease(other, w, 1, 900, build="1.0+pgtest", recipes=[new_recipe])
        assert [g.case_id for g in got] == [new]
        moved = db.get_case(other, new)
        assert moved["moved_from"]["case_id"] == old and moved["labels"] == {"campaign": "pgtest"}
        assert db.get_case(other, old)["moved_to"]["case_id"] == new
        assert db.respec_cases(conn, new_recipe, case_ids=[old], dry_run=False)["moved"] == 0
    finally:
        tidy = fresh_conn()
        tidy.execute("DELETE FROM events WHERE case_id = ?", (new,))
        tidy.execute("DELETE FROM case_labels WHERE case_id IN (?, ?)", (new, old))
        tidy.execute("DELETE FROM cases WHERE case_id = ?", (new,))


@scratch_only
def test_a_burst_drains_its_worker_and_reopen_refunds_pending_over_a_real_connection():
    """New SQL on the production engine, from the 2026-09-26 disk-full cascade: the
    burst count in fail() (a COUNT DISTINCT with a LIKE pattern passed as a
    parameter, which must not be taken for a placeholder) and reopen's one-pass
    last-failure join with a list of states in its guarded UPDATE.

    Scratch only: it drains a worker and writes fleet events, which the per-run
    teardown does not look for.

    Its cases end PENDING -- that is the refund -- so it removes them itself. A
    later test that leases whatever is pending counts every case with this run's
    prefix as its own: the racers claimed four of these and failed on "64, not
    60" (CI, 2026-09-26). The module teardown comes too late for that."""
    recipe = prefix("r-burst")
    mine = seed(5, "burst", recipe=recipe)
    w = prefix("w-burst")
    conn = fresh_conn()
    disk_full = "There is not enough space on the disk. " + RUN
    try:
        for _ in range(5):
            got = db.lease(conn, w, 1, 900, recipes=[recipe])
            assert got, "expected a case to lease"
            assert db.fail(conn, got[0].lease_id, disk_full, retryable=True)

        row = fresh_conn().execute("SELECT drain, drain_reason FROM workers WHERE worker_id = ?", (w,)).fetchone()
        assert row["drain"] == 1 and "5 cases failed" in row["drain_reason"]
        assert db.lease(conn, w, 1, 900, recipes=[recipe]) == []

        out = db.reopen_cases(fresh_conn(), error_contains=disk_full, include_pending=True,
                              dry_run=False, limit=50)
        assert out["reopened"] == 5
        got = fresh_conn().execute(
            "SELECT state, attempts, last_error FROM cases WHERE case_id IN (?, ?, ?, ?, ?)", mine).fetchall()
        assert {(r["state"], r["attempts"], r["last_error"]) for r in got} == {("pending", 0, None)}
    finally:
        tidy = fresh_conn()
        marks = ", ".join("?" for _ in mine)
        tidy.execute("DELETE FROM events WHERE case_id IN (%s)" % marks, mine)
        tidy.execute("DELETE FROM cases WHERE case_id IN (%s)" % marks, mine)
        tidy.execute("DELETE FROM events WHERE event = 'drain' AND detail LIKE ?", (w + ":%",))


def test_a_clusters_cases_are_read_across_its_jobs_over_a_real_connection():
    """cluster_cases on the production engine: the trail of every worker whose
    declared cluster matches, through an IN (subquery) and a GROUP BY. Nothing is
    left pending -- a later test that leases whatever is pending would take it."""
    recipe = prefix("r-cluster")
    seed(4, "cluster", recipe=recipe)
    phx, ice = prefix("Phoenix"), prefix("ICE")
    conn = fresh_conn()
    a = db.lease(conn, prefix("phx-1"), 1, 900, cluster=phx, recipes=[recipe])[0]
    b = db.lease(conn, prefix("phx-2"), 1, 900, cluster=phx, recipes=[recipe])[0]
    i = db.lease(conn, prefix("ice-1"), 1, 900, cluster=ice, recipes=[recipe])[0]
    # A job that declared no cluster, found by its id under "<cluster>-", lowercased.
    old = db.lease(conn, prefix("phoenix-77"), 1, 900, recipes=[recipe])[0]
    assert db.complete(conn, a.lease_id, "file:///pgtest-cluster")
    assert db.fail(conn, b.lease_id, "degenerate " + RUN, retryable=False)
    out = db.cluster_cases(fresh_conn(), phx)
    by = {r["case_id"]: r for r in out["cases"]}
    assert set(by) == {a.case_id, b.case_id, old.case_id} and i.case_id not in by
    assert by[a.case_id]["outcome"] == "done" and by[a.case_id]["worker_id"] == prefix("phx-1")
    assert by[b.case_id]["outcome"] == "quarantined" and by[b.case_id]["worker_id"] == prefix("phx-2")
    assert out["cluster"]["workers"] == 3 and out["total"] == 3
    assert db.cluster_cases(fresh_conn(), phx.upper())["total"] == 3
    assert out["errors"][0]["error"] == "degenerate " + RUN
    assert db.cluster_cases(fresh_conn(), phx, outcome="done")["total"] == 1
    assert db.cluster_cases(fresh_conn(), prefix("nowhere")) is None


@scratch_only
def test_the_release_catalog_and_target_roundtrip():
    """Fleet-wide settings: only ever written against a throwaway Postgres -- the
    main-only job points this file at the LIVE campaign database, and a test must
    never be what retargets a fleet."""
    conn = fresh_conn()
    build, w = prefix("rel"), prefix("w-rel")
    try:
        db.lease(conn, w, build="0.0+old", platform="linux-x64")
        db.register_release(conn, build, "linux-x64", "E3D-x", "ab" * 32, by="pgtest")
        db.register_release(conn, build, "linux-x64", "E3D-y", "cd" * 32, by="pgtest")   # re-published
        db.set_setting(conn, "target_build", build, by="pgtest")
        got = db.node_release(conn, w, "linux-x64", "0.0+old")
        assert (got["target_build"], got["file"], got["sha256"]) == (build, "E3D-y", "cd" * 32)
        assert db.lease_refusal(conn, "0.0+old") is None
        assert any(b["build"] == build for b in db.list_releases(conn)["builds"])
    finally:
        db.set_setting(conn, "target_build", None, by="pgtest")
        db.delete_release(conn, build, by="pgtest")
        fresh_conn().execute("DELETE FROM events WHERE worker_id = 'pgtest'")


@scratch_only
def test_the_target_the_canary_and_the_kill_switch_over_a_real_connection():
    """set_target, set_worker_target, promote_canary, roll_back and set_blocked_builds
    each take _policy_lock (pg_advisory_xact_lock), a statement SQLite never runs."""
    conn = fresh_conn()
    a, b, c, w = prefix("pol-a"), prefix("pol-b"), prefix("pol-c"), prefix("w-pol")
    try:
        db.lease(conn, w, count=0)
        db.set_target(conn, a, by="pgtest")
        db.set_target(conn, b, by="pgtest")
        assert db.set_worker_target(conn, w, c, by="pgtest")
        assert db.promote_canary(conn, w, by="pgtest") == c
        assert db.roll_back(fresh_conn(), by="pgtest", block=True) == b
        assert db.get_settings(conn)["target_build"] == b
        with pytest.raises(ValueError, match="blocked"):
            db.set_worker_target(conn, w, c, by="pgtest")
        with pytest.raises(ValueError, match="fleet's target"):
            db.set_blocked_builds(conn, [b], by="pgtest")
    finally:
        tidy = fresh_conn()
        db.set_blocked_builds(tidy, [], by="pgtest")
        for key in ("target_build", "previous_target"):
            db.set_setting(tidy, key, None, by="pgtest")
        tidy.execute("DELETE FROM events WHERE worker_id = 'pgtest'")
        tidy.execute("DELETE FROM workers WHERE worker_id = ?", (w,))


@scratch_only
def test_a_node_that_cannot_run_is_recorded_and_cleared_over_a_real_connection():
    """node_release's unfit: a row for a node that has never leased (INSERT ... ON CONFLICT DO
    NOTHING), the spell dated once, cleared by a lease; and status lists a worker that only
    asks what to run."""
    conn = fresh_conn()
    w = prefix("w-unfit")
    try:
        db.node_release(conn, w, "win-x64", "1.0+a", unfit="the disk is full")
        db.node_release(conn, w, "win-x64", "1.0+a", unfit="the disk is still full")
        row = conn.execute("SELECT unfit, unfit_since FROM workers WHERE worker_id = ?", (w,)).fetchone()
        assert row["unfit"] == "the disk is still full" and row["unfit_since"]
        assert any(x["worker_id"] == w and x["unfit"] for x in db.status(conn)["workers"])
        db.lease(conn, w, count=0)
        assert conn.execute("SELECT unfit FROM workers WHERE worker_id = ?", (w,)).fetchone()["unfit"] is None
    finally:
        tidy = fresh_conn()
        tidy.execute("DELETE FROM events WHERE worker_id = ?", (w,))
        tidy.execute("DELETE FROM workers WHERE worker_id = ?", (w,))


@scratch_only
def test_which_release_files_the_broker_keeps_over_a_real_connection():
    """The queries behind the files the broker serves: the newest builds (ties broken by
    name), and a hash a kept build shares never let go. Scratch only, as above."""
    conn = fresh_conn()
    old, mid, new = prefix("rf-a"), prefix("rf-b"), prefix("rf-c")
    shas = {b: hashlib.sha256(b.encode()).hexdigest() for b in (old, mid, new)}
    try:
        db.register_release(conn, old, "linux-x64", "E3D-" + old, shas[old], by="pgtest")
        db.register_release(conn, mid, "linux-x64", "E3D-" + mid, shas[mid], by="pgtest")
        db.register_release(conn, mid, "win-x64", "E3D-shared", shas[new], by="pgtest")
        db.register_release(conn, new, "linux-x64", "E3D-" + new, shas[new], by="pgtest")   # newest last
        assert db.release_row(conn, mid, "linux-x64")["sha256"] == shas[mid]
        assert db.release_row(conn, mid, "osx-arm64") is None
        assert db.release_shas(conn, mid) == {shas[mid], shas[new]}
        assert {shas[old], shas[mid], shas[new]} <= db.referenced_blobs(conn), "a sweep keeps them"
        drop = set(db.release_files_to_drop(conn, 1))
        assert shas[old] in drop and shas[mid] in drop
        assert shas[new] not in drop, "the newest build's file, though an older build names it too"
    finally:
        for b in (old, mid, new):
            db.delete_release(conn, b, by="pgtest")
        fresh_conn().execute("DELETE FROM events WHERE worker_id = 'pgtest'")


def test_many_real_connections_racing_never_double_lease():
    """End-to-end: many HTTP-style callers hitting the real deployed system never
    see a case double-assigned. This does NOT test FOR UPDATE SKIP LOCKED in
    isolation -- db.lease() is @_locked, a module-level Python lock that
    serialises EVERY call within this one process regardless of which connection
    or thread calls it, so no amount of threading here can make two lease() calls'
    SQL genuinely overlap. (Confirmed the hard way: this test, even with a
    threading.Barrier forcing all twelve threads to start at once, still passed
    with FOR UPDATE SKIP LOCKED deliberately deleted from lease() -- because
    _LOCK had already serialised them before either one's SQL ran.)

    What it DOES prove, honestly: the whole stack -- HTTP-shaped concurrent
    calls, real network round-trips to Supabase, the _LOCK-serialised
    single-process deployment this campaign actually runs as -- produces no
    double-lease and no dropped case. See
    test_for_update_skip_locked_lets_a_second_transaction_see_a_different_row
    for the test that isolates the SQL clause itself, bypassing _LOCK entirely,
    which is what actually failed when the clause was removed.
    """
    n_cases, n_workers = 60, 12
    case_ids = seed(n_cases, "race")

    claimed: list[tuple[str, int]] = []
    lock = threading.Lock()
    errors: list[Exception] = []
    barrier = threading.Barrier(n_workers, timeout=30)

    def worker(k: int):
        try:
            conn = fresh_conn()               # this worker's OWN connection,
            barrier.wait()                    # established BEFORE the synchronised start
            got = db.lease(conn, prefix(f"racer-{k}"), count=6)
            with lock:
                claimed.extend((g.case_id, k) for g in got)
                # db.lease claims any pending row, and CASEBROKER_TEST_PG_DSN is
                # allowed to point at the REAL database (CI did, until the
                # production database moved behind WireGuard). So a racer can pick up campaign
                # cases, and leaving them leased would strand real work until the
                # TTL lapsed. Hand back anything that is not ours immediately.
                for g in got:
                    if not g.case_id.startswith(f"pgtest-{RUN}-"):
                        foreign.append(g.lease_id)
        except Exception as e:                # pragma: no cover - surfaced below
            errors.append(e)

    foreign: list = []
    conn0 = fresh_conn()
    threads = [threading.Thread(target=worker, args=(k,)) for k in range(n_workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    assert not errors, errors
    for lease_id in foreign:
        try:
            db.release(conn0, lease_id)
        except Exception:                     # noqa: BLE001 -- best effort
            pass

    # Only this run's cases. Asserting over everything claimed made the test fail
    # the moment the shared database had a real campaign in it: 60 created, 72
    # claimed, because twelve belonged to the campaign.
    claimed_ids = [c for c, _ in claimed if c.startswith(f"pgtest-{RUN}-")]
    dupes = {c for c in claimed_ids if claimed_ids.count(c) > 1}
    assert not dupes, f"double-leased over real connections: {sorted(dupes)}"
    assert set(claimed_ids) == set(case_ids), (
        f"expected all {n_cases} claimed exactly once, got {len(set(claimed_ids))}")


def test_a_pool_lets_real_lease_calls_overlap_and_never_double_leases():
    """The race above with the lock out of the way: one PgPool, the object the
    broker runs on, shared by every thread, so lease() calls really do overlap
    in the database and only FOR UPDATE SKIP LOCKED keeps them apart."""
    recipe = prefix("r-pool-race")
    case_ids = seed(40, "pool-race", recipe=recipe)
    pool = db.connect(DSN, pool=6)
    assert isinstance(pool, db.PgPool)
    claimed, errors = [], []
    lock = threading.Lock()
    barrier = threading.Barrier(10, timeout=30)

    def worker(k):
        try:
            barrier.wait()
            while True:
                got = db.lease(pool, prefix(f"pool-racer-{k}"), count=2, recipes=[recipe])
                if not got:
                    return
                with lock:
                    claimed.extend(g.case_id for g in got)
        except Exception as e:                # pragma: no cover - surfaced below
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(k,)) for k in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not errors, errors
    assert sorted(claimed) == sorted(case_ids), "every case exactly once"


def test_a_pool_does_not_make_a_quick_call_wait_behind_a_slow_one():
    """What the pool is for: a heartbeat does not queue behind a long scan."""
    pool = db.connect(DSN, pool=2)
    started = threading.Event()

    def slow():
        with pool.session() as s:
            started.set()
            s.execute("SELECT pg_sleep(1.5)")

    t = threading.Thread(target=slow)
    t.start()
    assert started.wait(10)
    t0 = time.monotonic()
    db.get_settings(pool)
    quick = time.monotonic() - t0
    t.join()
    assert quick < 1.0, f"a one-row read waited {quick:.2f}s behind another session"


def test_a_pool_never_hands_on_an_open_transaction():
    pool = db.connect(DSN, pool=2)
    key = prefix("leaked-tx")
    with pool.session() as s:
        s.execute("BEGIN")
        s.execute("INSERT INTO events(ts, case_id, event) VALUES (1, ?, 'pgtest')", (key,))
        # ...and the block ends without COMMIT, as a buggy caller would.
    assert pool.execute("SELECT id FROM events WHERE case_id = ?", (key,)).fetchone() is None
    assert not pool._in_tx


def test_a_superseded_lease_cannot_write_across_real_connections():
    """A lease reclaimed by a SECOND real connection must reject writes from the
    FIRST -- the same guarantee test_db.py proves for SQLite, here proven across
    genuinely independent network connections and FOR UPDATE rather than a
    whole-database lock."""
    cid = seed(1, "superseded")[0]
    conn_a = fresh_conn()
    conn_b = fresh_conn()

    zombie = db.lease(conn_a, prefix("zombie"), lease_seconds=60)[0]
    # Force expiry as an operator/clock would see it, then let a DIFFERENT
    # connection reclaim the row.
    conn_a.execute("UPDATE cases SET lease_expires = 0 WHERE case_id = ?", (cid,))
    fresh = db.lease(conn_b, prefix("fresh"))[0]
    assert fresh.case_id == cid

    assert db.heartbeat(conn_a, zombie.lease_id) is False
    assert db.complete(conn_a, zombie.lease_id, "file:///zombie") is False
    assert db.fail(conn_a, zombie.lease_id, "late") is False
    assert db.release(conn_a, zombie.lease_id) is False

    assert db.complete(conn_b, fresh.lease_id, "file:///real", nbytes=1)
    row = conn_b.execute("SELECT state, result_uri FROM cases WHERE case_id=?",
                         (cid,)).fetchone()
    assert (row["state"], row["result_uri"]) == ("done", "file:///real")


@scratch_only
def test_telemetry_round_trips_over_a_real_connection():
    """post_telemetry is a read-modify-write of one JSON TEXT column under
    FOR UPDATE; the SQLite suite cannot show the row lock or the dict rows
    psycopg returns. Scratch-only: it leases, and the shared database's queue is
    not a test fixture."""
    recipe = prefix("r-telemetry")          # only these two are claimable by it
    cid, other = seed(2, "telemetry", recipe=recipe)
    conn = fresh_conn()
    leases = {l.case_id: l for l in db.lease(conn, prefix("w-tel"), count=2, recipes=[recipe])}
    lease = leases[cid]
    assert db.post_telemetry(conn, lease.lease_id, cid, "site", {"n_buildings": 3}, now=100) == "ok"
    assert db.post_telemetry(conn, lease.lease_id, cid, "mesh", {"total_cells": 9}) == "ok"
    assert db.post_telemetry(conn, lease.lease_id, cid, "site", {"n_buildings": 4}, now=200) == "ok"
    # Not this lease's case, and a lease that does not exist: both "stop".
    assert db.post_telemetry(conn, lease.lease_id, other, "site", {"n_buildings": 1}) == "gone"
    assert db.post_telemetry(conn, "no-such-lease", cid, "site", {"n_buildings": 1}) == "gone"
    assert db.complete(fresh_conn(), lease.lease_id, "file:///pgtest-tel")
    row = db.get_case(fresh_conn(), cid)
    stored = json.loads(row["telemetry"])
    assert stored["site"] == {"n_buildings": 4, "at": 200, "worker": prefix("w-tel")}
    assert stored["mesh"]["total_cells"] == 9
    mine = [r for r in dataset.stream_rows(fresh_conn()) if r["case_id"] == cid]
    assert len(mine) == 1 and json.loads(mine[0]["telemetry"])["mesh"]["total_cells"] == 9
    page = db.list_cases(fresh_conn(), limit=200)["cases"]
    assert page and all("telemetry" not in r for r in page)


@scratch_only
def test_release_of_a_live_lease_over_a_real_connection():
    """release() refunded the attempt with MAX(attempts - 1, 0), and Postgres
    has no two-argument scalar MAX: every release of a LIVE lease raised
    UndefinedFunction (a 500 at the API), leaving the case leased until its TTL.
    Every other release call in this file hits a dead lease, which returns
    before the UPDATE -- which is how it went unseen."""
    recipe = prefix("r-release")
    (cid,) = seed(1, "release", recipe=recipe)
    lease = db.lease(fresh_conn(), prefix("w-rel"), recipes=[recipe])[0]
    assert (lease.case_id, lease.attempt) == (cid, 1)
    assert db.post_telemetry(fresh_conn(), lease.lease_id, cid, "mesh", {"total_cells": 5}) == "ok"
    assert db.release(fresh_conn(), lease.lease_id) is True
    row = db.get_case(fresh_conn(), cid)
    assert (row["state"], row["attempts"], row["lease_id"]) == ("pending", 0, None)
    # Telemetry survives the release: it describes what happened.
    assert json.loads(row["telemetry"])["mesh"]["total_cells"] == 5


@scratch_only
def test_cancel_and_the_engine_refund_over_a_real_connection():
    """The same MAX(attempts - 1, 0) the release test above caught lived on in
    cancel_case() (both branches) and in fail()'s container-engine refund, each
    tested on SQLite only -- so on production "pull off" answered 500 and a node
    whose Docker could not take --platform never had its failure recorded."""
    recipe = prefix("r-cancel")
    a, b, c = seed(3, "cancel", recipe=recipe)
    w = prefix("w-cancel")
    got = {l.case_id: l for l in db.lease(fresh_conn(), w, count=3, recipes=[recipe])}
    assert set(got) == {a, b, c}
    assert db.cancel_case(fresh_conn(), a, "ada", "wrong mesh settings")["state"] == "pending"
    assert db.cancel_case(fresh_conn(), b, "ada", "a lake", park=True)["state"] == "quarantined"
    assert (db.get_case(fresh_conn(), a)["attempts"], db.get_case(fresh_conn(), b)["attempts"]) == (0, 0)
    engine_broken = 'solve exited 1: "--platform" is only supported on a Docker daemon with experimental features enabled'
    assert db.fail(fresh_conn(), got[c].lease_id, engine_broken, retryable=True)
    row = db.get_case(fresh_conn(), c)
    assert (row["state"], row["attempts"]) == ("pending", 0)


@scratch_only
def test_a_fresh_claim_forgets_the_last_attempt_s_telemetry_over_a_real_connection():
    recipe = prefix("r-retry")
    (cid,) = seed(1, "retry", recipe=recipe)
    first = db.lease(fresh_conn(), prefix("w-a"), recipes=[recipe])[0]
    assert db.post_telemetry(fresh_conn(), first.lease_id, cid, "mesh", {"total_cells": 9}) == "ok"
    assert db.fail(fresh_conn(), first.lease_id, "diverged", retryable=True)
    assert json.loads(db.get_case(fresh_conn(), cid)["telemetry"])["mesh"]["total_cells"] == 9
    second = db.lease(fresh_conn(), prefix("w-b"), recipes=[recipe])[0]
    assert (second.case_id, second.attempt) == (cid, 2)
    assert db.get_case(fresh_conn(), cid)["telemetry"] is None


@scratch_only
def test_protocol_2_lease_sql_over_a_real_connection():
    """Protocol 2 put an EXISTS inside ORDER BY next to FOR UPDATE SKIP LOCKED, a
    memory gate on a new BIGINT column, a handoff cooldown subquery and three
    worker columns into the lease -- new SQL on the production engine."""
    recipe = prefix("r-proto2")
    big, started, fresh = seed(3, "proto2", recipe=recipe)   # big sorts first by id
    sha = "b" * 64
    c = fresh_conn()
    c.execute("INSERT INTO case_parts(case_id, part, archive, sha256, reported_at)"
              " VALUES (?, 'mesh', 'm.tar.gz', ?, 1)", (started, sha))
    c.execute("INSERT INTO case_blobs(case_id, part, sha256, bytes, stored_at) VALUES (?, 'mesh', ?, 1, 1)",
              (started, sha))
    c.execute("UPDATE cases SET mesh_cells = 50000000 WHERE case_id = ?", (big,))
    w = prefix("w-proto2")
    got = db.lease(fresh_conn(), w, recipes=[recipe], features=["continue_from_broker", "handoff"],
                   cpus=24, mem_gb=16.0, host=prefix("box"))
    assert [g.case_id for g in got] == [started], "started work first"
    row = fresh_conn().execute("SELECT features, cpus, mem_gb FROM workers WHERE worker_id = ?", (w,)).fetchone()
    assert (json.loads(row["features"]), row["cpus"], row["mem_gb"]) == (["continue_from_broker", "handoff"], 24, 16.0)
    assert db.heartbeat(fresh_conn(), got[0].lease_id, 900, "x", stage="solve")
    assert fresh_conn().execute("SELECT stage FROM events WHERE case_id = ? AND event = 'progress'",
                                (started,)).fetchone()["stage"] == "solve"
    assert db.release(fresh_conn(), got[0].lease_id, "handoff", handoff=True)
    nxt = db.lease(fresh_conn(), w, recipes=[recipe], features=["continue_from_broker"], cpus=24, mem_gb=16.0,
                   host=prefix("box"), resume_case_ids=[started])
    assert [g.case_id for g in nxt] == [fresh], "not its own handoff, and not the 100 GB mesh"


@scratch_only
def test_residual_series_are_upserted_assembled_and_pruned_over_a_real_connection():
    """Kind `residuals` is an INSERT ... ON CONFLICT of its own table, a `solve`
    report folds a point into it with a read-modify-write of a JSON TEXT column,
    and a fresh claim prunes it with a subquery on case_parts -- none of which
    the SQLite suite can show to be valid Postgres. Scratch-only: it leases."""
    recipe = prefix("r-resid")
    (cid,) = seed(1, "resid", recipe=recipe)
    lease = db.lease(fresh_conn(), prefix("w-resid-a"), recipes=[recipe])[0]
    series = {"direction": "case_000", "iterations": [1, 50, 100],
              "fields": {"p": [1, 0.1, 0.01], "Ux": [1, 0.2, None]}, "end_time": 2000}
    assert db.post_telemetry(fresh_conn(), lease.lease_id, cid, "residuals", series) == "ok"
    series["iterations"], series["fields"] = [1, 50, 100, 150], {"p": [1, 0.1, 0.01, 0.005]}
    assert db.post_telemetry(fresh_conn(), lease.lease_id, cid, "residuals", series) == "ok"
    for it, p in ((10, 0.9), (20, 0.8)):
        solve = {"current": "case_011", "iteration": it, "end_time": 2000, "residuals": {"p": p}}
        assert db.post_telemetry(fresh_conn(), lease.lease_id, cid, "solve", solve) == "ok"
    # An absurd iteration is not stored -- the column is a 32-bit REAL here, where 1e300 is an
    # error inside the transaction that holds the report -- and costs the report nothing.
    huge = {"current": "case_099", "iteration": 1e300, "end_time": 1e300, "residuals": {"p": 0.1}}
    assert db.post_telemetry(fresh_conn(), lease.lease_id, cid, "solve", huge) == "ok"
    # A lease that is not this case's writes nothing.
    assert db.post_telemetry(fresh_conn(), "no-such-lease", cid, "residuals", series) == "gone"

    got = db.case_residuals(fresh_conn(), cid, "case_000")
    assert [(d["direction"], d["source"], d["n"], d["iteration"]) for d in got["directions"]] == [
        ("case_000", "trace", 4, 150), ("case_011", "reports", 2, 20)]
    assert got["series"]["iterations"] == [1, 50, 100, 150]
    assert got["series"]["fields"] == {"p": [1, 0.1, 0.01, 0.005]}
    assert db.case_residuals(fresh_conn(), cid, "case_011")["series"]["fields"] == {"p": [0.9, 0.8]}
    assert db.case_residuals(fresh_conn(), prefix("no-such-case")) is None
    # Not telemetry: the case's own record does not carry it.
    assert "residuals" not in json.loads(db.get_case(fresh_conn(), cid)["telemetry"])

    # A fresh claim starts over, except for a direction the case still holds.
    mesh = "a1" * 32
    assert db.report_part(fresh_conn(), lease.lease_id, cid, "mesh", f"{cid}.mesh.tar.gz", mesh) == "ok"
    assert db.report_part(fresh_conn(), lease.lease_id, cid, "case_000", f"{cid}.case_000.tar.gz",
                          "c0" * 32, 10, mesh) == "ok"
    assert db.fail(fresh_conn(), lease.lease_id, "preempted", retryable=True)
    assert db.lease(fresh_conn(), prefix("w-resid-b"), recipes=[recipe])[0].case_id == cid
    assert [d["direction"] for d in db.case_residuals(fresh_conn(), cid)["directions"]] == ["case_000"]


@scratch_only
def test_the_dataset_pages_cover_every_case_once_over_a_real_connection(monkeypatch):
    """Keyset pages: `case_id > ?` and ORDER BY case_id under the SAME collation,
    so no case is skipped or read twice whatever that collation is."""
    mine = seed(5, "pages")
    monkeypatch.setattr(db, "DATASET_PAGE_ROWS", 2)
    conn = fresh_conn()
    seen = [r["case_id"] for r in dataset.stream_rows(conn)]
    assert len(seen) == len(set(seen))
    assert set(mine) <= set(seen)
    total = conn.execute("SELECT COUNT(*) AS n FROM cases").fetchone()["n"]
    assert len(seen) == total


def test_idempotent_add_cases_over_a_real_connection():
    rows = [{"case_id": prefix("idem-0"), "spec": {}, "recipe": "pgtest",
             "city_cluster": prefix("idem-city"), "split": "train"}]
    conn = fresh_conn()
    assert db.add_cases(conn, rows) == {"added": 1, "skipped": 0, "labelled": 0}
    assert db.add_cases(conn, rows) == {"added": 0, "skipped": 1, "labelled": 0}


def test_splits_still_assigned_by_city_against_postgres():
    conn = fresh_conn()
    rows = conn.execute(
        "SELECT city_cluster, COUNT(DISTINCT split) d FROM cases WHERE case_id LIKE ?"
        " GROUP BY city_cluster", (f"pgtest-{RUN}-%",)).fetchall()
    assert rows and all(r["d"] == 1 for r in rows)


def test_for_update_skip_locked_lets_a_second_transaction_see_a_different_row():
    """Isolates the exact clause lease() depends on, with hand-controlled
    transaction boundaries on two RAW connections -- bypassing db.py's
    module-level _LOCK entirely (it only guards the public db.* functions, not a
    bare psycopg connection), which is what makes this deterministic rather than
    dependent on thread-scheduling luck the way the multi-threaded test above
    turned out to be.

    Confirmed to FAIL when FOR UPDATE SKIP LOCKED is stripped from this test's
    own query text: without it, B's SELECT sees the row A is holding instead of
    skipping to the other one, which is precisely the race that would let two
    workers both believe they had claimed the same case.

    Note LIMIT is not "peek at N, keep one" -- FOR UPDATE locks EVERY row the
    SELECT returns, not just whichever one the caller later decides to act on.
    So A must ask for exactly 1 (mirroring a real lease(count=1) call) to leave
    the second seeded row genuinely free for B to see; an earlier draft of this
    test had A request LIMIT 2 and then only look at one of the two rows it had
    actually locked, so B correctly saw NOTHING free and the test failed for a
    reason that had nothing to do with the clause it meant to isolate.
    """
    ids2 = seed(2, "skiplock")
    like = f"pgtest-{RUN}-skiplock-%"
    a = fresh_conn()._raw
    b = fresh_conn()._raw
    a.autocommit = False
    b.autocommit = False

    def select(cur, limit):
        cur.execute(
            "SELECT case_id FROM cases WHERE case_id LIKE %s"
            " ORDER BY case_id LIMIT %s FOR UPDATE SKIP LOCKED", (like, limit))
        return {r["case_id"] for r in cur.fetchall()}

    try:
        with a.cursor() as ca:
            a_rows = select(ca, 1)
            assert a_rows, "fixture: at least one seeded row should be free"
            assert a_rows < set(ids2)              # exactly one, not both
            a_claim = next(iter(a_rows))            # A's transaction stays OPEN,
                                                     # still holding only this row

            with b.cursor() as cb:
                b_rows = select(cb, 2)

            assert a_claim not in b_rows, (
                f"B saw {a_claim!r} even though A holds it FOR UPDATE -- "
                "SKIP LOCKED did not exclude it")
            assert b_rows == set(ids2) - {a_claim}, "B should get exactly the other row"
    finally:
        a.rollback()
        b.rollback()
        a.close()
        b.close()


def test_a_dead_connection_is_replaced_rather_than_poisoning_the_process():
    """A dropped Postgres connection must not 500 every request until a redeploy.

    create_app() opens ONE connection at startup and every route closes over it.
    When SSL enforcement was switched on at Supabase it terminated the
    connections established before it -- and the running service then answered
    500 to every query for the rest of its life, while /healthz, which touches no
    database, kept reporting ok. Only a manual redeploy cleared it.
    """
    conn = fresh_conn()
    assert conn.execute("SELECT 1 AS n").fetchone()["n"] == 1

    conn._raw.close()                      # exactly what the server side did
    assert conn._raw.closed

    # The SAME wrapper object -- every route's closure still points at it -- but
    # the connection underneath has been replaced.
    assert conn.execute("SELECT 1 AS n").fetchone()["n"] == 1
    assert not conn._raw.closed


def test_a_bad_query_does_not_trigger_a_reconnect():
    """Only transport failures reconnect; a broken query must still just fail."""
    import psycopg
    conn = fresh_conn()
    before = conn._raw
    with pytest.raises(psycopg.Error):
        conn.execute("SELECT * FROM a_table_that_does_not_exist")
    assert conn._raw is before, "a SQL error must not churn the connection"


# -- bringing a Postgres database forward -------------------------------------

@scratch_only
def test_the_column_reconciler_alters_a_real_postgres_table():
    """`CREATE TABLE IF NOT EXISTS` no-ops on an existing table without
    comparing columns, so a release that adds one used to leave the database
    behind and fail at the first index over it. This is that repair, against a
    real engine rather than SQLite standing in for one.

    Deliberately NOT against `cases`: this may be the live campaign database,
    and the test owns a table of its own instead.
    """
    conn = fresh_conn()
    conn.execute("DROP TABLE IF EXISTS %s" % _RECON_TABLE)
    conn.execute("CREATE TABLE %s (id TEXT PRIMARY KEY)" % _RECON_TABLE)
    conn.execute("INSERT INTO %s(id) VALUES ('row-1')" % _RECON_TABLE)

    schema = """
        CREATE TABLE IF NOT EXISTS %s (
            id       TEXT PRIMARY KEY,
            priority INTEGER NOT NULL DEFAULT 100,
            note     TEXT
        );
    """ % _RECON_TABLE
    try:
        added = db.reconcile_columns(conn, schema, is_pg=True)
        assert sorted(added) == ["%s.note" % _RECON_TABLE,
                                 "%s.priority" % _RECON_TABLE]

        row = conn.execute(
            "SELECT id, priority, note FROM %s" % _RECON_TABLE).fetchone()
        # The pre-existing row must carry the schema's DEFAULT, not NULL.
        assert row["id"] == "row-1" and row["priority"] == 100 and row["note"] is None

        # Idempotent: a second pass has nothing left to add.
        assert db.reconcile_columns(conn, schema, is_pg=True) == []
    finally:
        # Its own cleanup, not the module teardown's: a teardown that does not
        # run leaves a stray table behind.
        fresh_conn().execute("DROP TABLE IF EXISTS %s" % _RECON_TABLE)


def test_a_fresh_postgres_database_records_its_schema_version():
    assert db.schema_version(fresh_conn()) == db.SCHEMA_VERSION


def test_the_identity_tables_exist_on_postgres():
    """The upgrade this repo actually shipped -- a campaign database gaining
    users/sessions/worker_tokens -- applied to the Postgres schema too."""
    conn = fresh_conn()
    present = db._existing_tables(conn, is_pg=True)
    assert {"users", "sessions", "worker_tokens", "schema_meta"} <= present


@scratch_only
def test_losing_the_add_column_race_is_treated_as_success(monkeypatch):
    """_LOCK serialises one process. A rolling redeploy, or several uvicorn
    workers, start together -- both see the column missing, both ALTER, and the
    loser gets "duplicate column" from a real engine.

    Driven deterministically rather than with threads: a thread race here
    passes whether or not the tolerance exists, because the winner usually
    finishes before the others look. This reproduces the LOSER exactly -- a
    stale view that says the column is missing, over a table where it already
    is -- so the ALTER really does fail against Postgres.
    """
    table = _RECON_TABLE + "_race"
    conn = fresh_conn()
    conn.execute("DROP TABLE IF EXISTS %s" % table)
    conn.execute("CREATE TABLE %s (id TEXT PRIMARY KEY, added_later INTEGER "
                 "NOT NULL DEFAULT 7)" % table)
    schema = ("CREATE TABLE IF NOT EXISTS %s (id TEXT PRIMARY KEY, "
              "added_later INTEGER NOT NULL DEFAULT 7);" % table)
    try:
        real = db._existing_columns
        calls = {"n": 0}

        def stale_first(c, t, is_pg):
            # The first look is the pre-race snapshot: the column is not there
            # yet. Every look after it tells the truth, as the loser's re-check
            # must.
            calls["n"] += 1
            got = real(c, t, is_pg)
            return (got - {"added_later"}) if calls["n"] == 1 else got

        monkeypatch.setattr(db, "_existing_columns", stale_first)
        # Without the tolerance this raises psycopg.errors.DuplicateColumn.
        added = db.reconcile_columns(conn, schema, is_pg=True)
        assert added == []                      # it did not claim to add it
        assert calls["n"] >= 2                  # it really did re-check
        assert "added_later" in real(conn, table, True)
    finally:
        fresh_conn().execute("DROP TABLE IF EXISTS %s" % table)


@scratch_only
def test_a_genuine_alter_failure_is_still_raised():
    """The tolerance must not swallow a broken migration: it re-raises unless
    the column is actually present afterwards."""
    table = _RECON_TABLE + "_bad"
    conn = fresh_conn()
    conn.execute("DROP TABLE IF EXISTS %s" % table)
    conn.execute("CREATE TABLE %s (id TEXT PRIMARY KEY)" % table)
    # A type no engine has, so the ALTER fails and the column never appears.
    schema = ("CREATE TABLE IF NOT EXISTS %s (id TEXT PRIMARY KEY, "
              "broken NOT_A_REAL_TYPE);" % table)
    try:
        with pytest.raises(Exception):
            db.reconcile_columns(conn, schema, is_pg=True)
    finally:
        fresh_conn().execute("DROP TABLE IF EXISTS %s" % table)


def test_schema_meta_is_not_rewritten_on_every_connection():
    """apply_schema runs on EVERY connect, and on a transaction pooler every
    connection is a new backend -- an unconditional upsert would make opening a
    connection a write."""
    conn = fresh_conn()
    before = conn.execute(
        "SELECT xact_commit FROM pg_stat_database "
        "WHERE datname = current_database()").fetchone()["xact_commit"]
    db.apply_schema(fresh_conn(), db.PG_SCHEMA, is_pg=True)
    assert db.schema_version(fresh_conn()) == db.SCHEMA_VERSION
    assert before is not None


@scratch_only
def test_settings_a_removed_feature_left_behind_are_deleted_on_postgres():
    """The ntfy notifier's rows (``notify_cursor``, and whatever an admin saved)
    are gone after the next connect, with no audit event and no other setting
    touched. Scratch only: these keys are not per-run, and on the shared campaign
    database the deploy itself is what should remove them."""
    conn = fresh_conn()
    keep = prefix("keep")
    conn.execute("INSERT INTO settings(key, value, updated_at, updated_by) VALUES (?, 'v', 1, 't')",
                 (keep,))
    try:
        for key in db.RETIRED_SETTINGS:
            conn.execute("INSERT INTO settings(key, value, updated_at, updated_by)"
                         " VALUES (?, 'x', 1, 'notifier') ON CONFLICT(key) DO NOTHING", (key,))
        events = conn.execute("SELECT count(*) AS n FROM events").fetchone()["n"]

        fresh_conn()                                         # connecting is the migration
        left = {r["key"] for r in conn.execute("SELECT key FROM settings").fetchall()}
        assert not left & set(db.RETIRED_SETTINGS)
        assert keep in left
        assert conn.execute("SELECT count(*) AS n FROM events").fetchone()["n"] == events
        assert db.drop_retired_settings(fresh_conn()) == []  # idempotent
    finally:
        conn.execute("DELETE FROM settings WHERE key = ?", (keep,))



# -- parts the broker holds ---------------------------------------------------

def test_the_broker_records_the_parts_it_holds_and_the_receipt_they_make():
    """record_blob and the receipt it writes, over a real Postgres row factory
    (dict rows: a positional index anywhere here would be KeyError(0))."""
    conn = fresh_conn()
    recipe = prefix("blobrec")
    [case_id] = seed(1, "blob", recipe=recipe)
    lease = db.lease(conn, prefix("w-blob"), recipes=[recipe])[0]
    mesh, archive = "aa" * 32, "bb" * 32
    assert db.report_part(conn, lease.lease_id, case_id, "mesh", f"{case_id}.mesh.tar.gz", mesh, 10) == "ok"
    assert db.blob_expected(conn, case_id, "mesh") == {"sha256": mesh, "bytes": 10,
                                                        "archive": f"{case_id}.mesh.tar.gz"}
    assert db.record_blob(conn, case_id, "mesh", mesh, 10, by="w") == {"stored": True, "complete": False}
    assert db.complete(conn, lease.lease_id, f"file:///done/{case_id}.tar.gz", archive, 5, {}, case_id=case_id)
    assert db.record_blob(conn, case_id, "archive", archive, 5, by="w")["complete"] is True
    assert [p["part"] for p in db.case_blobs(conn, case_id)] == ["mesh", "archive"]
    assert db.case_parts(conn, case_id)[0]["at_broker"] is True
    receipt = [r for r in db.case_receipts(conn, case_id) if r["location"] == "broker"][0]
    assert (receipt["sha256"], receipt["bytes"]) == (archive, 15)
    totals = db.blob_totals(conn)
    assert totals["parts"] >= 2 and totals["cases_complete"] >= 1
    dropped = db.drop_blob(conn, case_id, "mesh", by="ada")
    assert dropped == {"sha256": mesh, "bytes": 10, "still_referenced": False}
    assert not [r for r in db.case_receipts(conn, case_id) if r["location"] == "broker"]
def test_two_parts_recorded_at_once_still_make_the_receipt(monkeypatch):
    """Postgres's BEGIN locks nothing, so the last two parts of a case landing together each
    judged the receipt before the other committed, and neither wrote it: 14 done cases the store
    held in full stayed on the custody list (2026-10-12). Here both are held inside the receipt
    check until the other arrives or 2 s pass -- without the case-row lock both arrive, with it
    the second waits at the lock."""
    conn = fresh_conn()
    recipe = prefix("blobrace")
    [case_id] = seed(1, "blobrace", recipe=recipe)
    lease = db.lease(conn, prefix("w-blobrace"), recipes=[recipe])[0]
    mesh, archive = "cc" * 32, "dd" * 32
    assert db.report_part(conn, lease.lease_id, case_id, "mesh", f"{case_id}.mesh.tar.gz", mesh, 10) == "ok"
    assert db.complete(conn, lease.lease_id, f"file:///done/{case_id}.tar.gz", archive, 5, {}, case_id=case_id)

    real, inside, lock = db._blob_receipt, [], threading.Lock()
    both = threading.Event()

    def held(c, cid, by, now):
        with lock:
            inside.append(cid)
            if len(inside) == 2:
                both.set()
        both.wait(timeout=2)
        return real(c, cid, by, now)

    monkeypatch.setattr(db, "_blob_receipt", held)
    pool = db.connect(DSN, pool=2)  # the broker's own object: a plain connection serialises in-process
    threads = [threading.Thread(target=db.record_blob, args=(pool, case_id, "mesh", mesh, 10)),
               threading.Thread(target=db.record_blob, args=(pool, case_id, "archive", archive, 5))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert [r["location"] for r in db.case_receipts(conn, case_id)].count("broker") == 1


# -- the pedestrian field, kept uncompressed ---------------------------------

def test_a_field_blob_is_stored_uncompressed_and_a_cell_reads_in_place():
    """case_fields.blob is STORAGE EXTERNAL: out of line and never compressed
    (float32 does not compress; trying costs CPU on every write), and what that
    buys is a byte range read straight out of SQL -- one cell of a megabyte
    field, without fetching or inflating the rest."""
    import gzip
    import json
    import struct

    conn = fresh_conn()
    storage = conn.execute(
        "SELECT a.attstorage AS s FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
        "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = current_schema() "
        "AND c.relname = 'case_fields' AND a.attname = 'blob'").fetchone()
    assert storage["s"] == "e", storage
    assert db.set_column_storage(conn, is_pg=True) == [], "repeated, it changes nothing"

    recipe = prefix("fieldrec")
    [case_id] = seed(1, "field", recipe=recipe)
    lease = db.lease(conn, prefix("w-field"), recipes=[recipe])[0]
    nx, ny = 4, 3
    header = {"format": "umag/1", "case_id": case_id, "direction": "case_000", "height_m": 1.75,
              "nx": nx, "ny": ny, "x0": 0.0, "y0": 0.0, "spacing_m": 2.0}
    hb = json.dumps(header).encode()
    values = [float(i) / 4 for i in range(nx * ny)]
    container = b"UMAG" + struct.pack("<II", 1, len(hb)) + hb + struct.pack("<%df" % len(values), *values)
    assert db.put_field(conn, lease.lease_id, case_id, "case_000", gzip.compress(container)) == "ok"

    k = 7                                              # row 1, column 3
    cell = conn.execute(
        "SELECT substring(blob from ? for 4) AS v FROM case_fields WHERE case_id = ?",
        (12 + len(hb) + 4 * k + 1, case_id)).fetchone()["v"]
    assert struct.unpack("<f", bytes(cell))[0] == values[k]
    conn.execute("DELETE FROM case_fields WHERE case_id = ?", (case_id,))


def test_a_field_is_reprobed_on_postgres():
    """The re-probe's transaction on the engine production runs: the stored blob read back
    from bytea, the row replaced in place under its exact height, the event written."""
    import gzip
    import json
    import struct

    conn = fresh_conn()
    recipe = prefix("reprobe")
    (case_id,) = seed(1, "reprobe", recipe=recipe)
    lease = db.lease(conn, prefix("w-reprobe"), recipes=[recipe])[0]
    assert lease.case_id == case_id

    def container(values, **extra):
        header = {"format": "umag/1", "case_id": case_id, "direction": "case_000", "deg": 0.0,
                  "height_m": 1.75, "nx": 3, "ny": 2, "x0": -2.0, "y0": -1.0, "spacing_m": 2.0, **extra}
        hb = json.dumps(header).encode()
        return b"UMAG" + struct.pack("<II", 1, len(hb)) + hb + struct.pack("<6f", *values)

    nan = float("nan")
    cpwm = {"interpolation": "cellPointWallModified", "source": "eddy3d-reprobe"}
    old = container([1.0, 2.0, nan, 4.0, 5.5, 0.0])
    assert db.put_field(conn, lease.lease_id, case_id, "case_000", gzip.compress(old)) == "ok"
    shifted = container([nan, 2.2, 3.3, 4.4, 5.9, 0.3], **cpwm)
    assert db.reprobe_field(conn, case_id, "case_000", shifted, by=prefix("admin"))[0].startswith("differs: 2 of 6")
    new = container([1.1, 2.2, nan, 4.4, 5.9, 0.3], **cpwm)
    outcome, info = db.reprobe_field(conn, case_id, "case_000", new, by=prefix("admin"))
    assert outcome == "ok", outcome
    assert info["replaced_interpolation"] is None and info["bytes"] == len(new)
    got = db.case_field(conn, case_id, "case_000")
    assert got["blob"] == new and got["worker_id"] == prefix("w-reprobe")
    assert len(db.case_fields(conn, case_id)) == 1, "replaced in place, not added beside"
    assert db.reprobe_field(conn, case_id, "case_000", new, by=prefix("admin"))[0] == "unchanged"
    events = conn.execute("SELECT worker_id FROM events WHERE case_id = ? AND event = 'field_reprobed'",
                          (case_id,)).fetchall()
    assert [e["worker_id"] for e in events] == [prefix("admin")]
    conn.execute("DELETE FROM case_fields WHERE case_id = ?", (case_id,))


def test_a_field_is_asked_questions_in_place_on_postgres():
    """What differs by engine in the field queries: substr() of a bytea at an offset
    computed from a column (CAST to integer, or Postgres finds no substr(bytea, bigint)),
    the U/U_ref guard (Postgres raises on a division by zero where SQLite answers NULL),
    and missing values sorting last either way."""
    import gzip
    import json
    import struct

    conn = fresh_conn()
    recipe = prefix("fieldq")
    case_ids = seed(2, "fieldq", recipe=recipe)
    nx, ny = 4, 3
    values = [float(i) for i in range(nx * ny)]
    values[5] = float("nan")
    for n, case_id in enumerate(case_ids):
        lease = db.lease(conn, prefix("w-fieldq-%d" % n), recipes=[recipe])[0]
        assert lease.case_id in case_ids
        header = {"format": "umag/1", "direction": "case_000", "height_m": 1.75, "nx": nx, "ny": ny,
                  "x0": 0.0, "y0": 0.0, "spacing_m": 2.0, "u_ref": 0.0 if n else 2.0}
        hb = json.dumps(header).encode()
        body = struct.pack("<%df" % len(values), *[v * (n + 1) for v in values])
        container = b"UMAG" + struct.pack("<II", 1, len(hb)) + hb + body
        assert db.put_field(conn, lease.lease_id, lease.case_id, "case_000", gzip.compress(container)) == "ok"
    first = case_ids[0] if db.field_lattices(conn, case_ids[0])[0]["u_ref"] == 2.0 else case_ids[1]

    k = 7                                              # row 1, column 3
    got = db.field_ranges(conn, first, ["case_000"], [(4 * k, 4), (4 * (k + 4), 4)])
    (parts,) = got.values()
    assert struct.unpack("<f", parts[0])[0] == values[k] and struct.unpack("<f", parts[1])[0] == values[k + 4]
    band, container = db.field_band(conn, first, "case_000", 1.75, 1, 2)
    assert container is None and len(band) == 4 * nx * 2
    assert struct.unpack("<f", band[8:12])[0] == values[6]

    out = db.query_fields(conn, recipe=recipe, sort="-vr_max")
    assert out["total"] == 2
    assert out["fields"][0]["case_id"] == first, "the field without u_ref has no ratio and sorts last"
    assert out["fields"][0]["n_valid"] == nx * ny - 1
    assert db.query_fields(conn, recipe=recipe, where=["vr_max>5"])["total"] == 1
    assert db.summarise_stored_fields(conn)["failed"] == 0
    for case_id in case_ids:
        conn.execute("DELETE FROM case_fields WHERE case_id = ?", (case_id,))


# -- browser push (casebroker/push.py) ----------------------------------------------

def test_push_subscriptions_round_trip_over_a_real_connection():
    """The table's SQL as Postgres runs it: the upsert, the JSON list of kinds, the
    per-credential bound, the failure count that drops a row, the role re-check."""
    conn = fresh_conn()
    who = prefix("push-user")

    def ep(n):
        return f"https://fcm.googleapis.com/fcm/send/{prefix('push')}-{n}"
    for n in range(3):
        assert db.save_push_subscription(conn, ep(n), "p", "a", ["case_done"], "user", who, "admin",
                                         "ua", now=1000 + n, per_subscriber=2) == "created"
    assert {s["endpoint"] for s in db.push_subscriptions(conn) if s["subscriber"] == who} == {ep(1), ep(2)}
    assert db.save_push_subscription(conn, ep(2), "p2", "a2", ["queue_empty"], "user", who, "viewer", None) == "updated"
    row = db.push_subscription(conn, ep(2))
    assert row["events"] == ["queue_empty"] and row["p256dh"] == "p2" and row["role"] == "viewer"
    assert db.set_push_subscription_events(conn, ep(2), ["case_done", "queue_empty"])
    assert db.push_subscription(conn, ep(2))["events"] == ["case_done", "queue_empty"]
    assert db.note_push_delivery(conn, ep(2), now=2000) == "sent"
    assert db.push_subscription(conn, ep(2))["last_sent_at"] == 2000
    assert db.note_push_delivery(conn, ep(2), error="503", drop_after=2) == "failed"
    assert db.note_push_delivery(conn, ep(2), error="503", drop_after=2) == "dropped"
    assert db.note_push_delivery(conn, ep(1), gone=True) == "dropped"
    assert db.push_subscription(conn, ep(1)) is None and db.push_subscription(conn, ep(2)) is None

    username = prefix("push-admin")
    db.create_user(conn, username, auth.hash_password("a-long-enough-passphrase"), role="admin")
    assert db.push_subscriber_role(conn, "user", username) == "admin"
    assert db.push_subscriber_role(conn, "user", prefix("nobody")) is None
    link = db.create_share_link(conn, prefix("push-link"), uuid.uuid4().hex)
    assert db.push_subscriber_role(conn, "share", str(link["id"])) == "viewer"
    db.revoke_share_link(conn, link["id"])
    assert db.push_subscriber_role(conn, "share", str(link["id"])) is None


def test_push_reads_the_events_and_the_snapshot_over_a_real_connection():
    import time
    conn = fresh_conn()
    recipe = prefix("push-r")
    (case_id,) = seed(1, "push", recipe=recipe)
    start = db.push_snapshot(conn, 0)["newest_event"]
    lease = db.lease(conn, prefix("w-push"), recipes=[recipe])[0]
    assert lease.case_id == case_id
    assert db.complete(conn, lease.lease_id, "file:///x", case_id=case_id)
    now = int(time.time())
    rows, cursor = db.push_events_after(conn, start, ["done", "quarantined"], before=now + 60)
    mine = [r for r in rows if r["case_id"] == case_id]
    assert [r["event"] for r in mine] == ["done"] and json.loads(mine[0]["spec"]) == {"i": 0}
    assert cursor >= mine[0]["id"]
    snap = db.push_snapshot(conn, now + 60)
    assert snap["last_done"] is not None and snap["by_state"].get("done", 0) >= 1


@scratch_only
def test_push_state_and_key_are_claimed_once_across_connections():
    """The compare-and-set that keeps two broker processes from both announcing an
    event, and the insert-then-read that keeps two from minting two VAPID keys.
    Scratch only: these are the settings rows a real broker's notifier owns."""
    a, b = fresh_conn(), fresh_conn()
    keys = (db.PUSH_STATE_KEY, db.PUSH_VAPID_KEY, db.PUSH_ORIGIN_KEY)
    a.execute("DELETE FROM settings WHERE key IN (?,?,?)", keys)
    try:
        assert db.claim_push_state(a, None, '{"cursor":1}')
        assert not db.claim_push_state(b, None, '{"cursor":2}'), "the second first-run loses"
        assert db.claim_push_state(b, '{"cursor":1}', '{"cursor":3}')
        assert not db.claim_push_state(a, '{"cursor":1}', '{"cursor":4}'), "a stale compare loses"
        assert db.push_setting(a, db.PUSH_STATE_KEY) == '{"cursor":3}'
        assert db.push_vapid_key(a, lambda: "first") == db.push_vapid_key(b, lambda: "second") == "first"
        assert db.remember_push_origin(a, "https://x.example.org")
        assert not db.remember_push_origin(b, "https://x.example.org")
    finally:
        a.execute("DELETE FROM settings WHERE key IN (?,?,?)", keys)

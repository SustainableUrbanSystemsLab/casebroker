"""Set up, manage and diagnose a case broker.

Two jobs. The first is credentials: generate a token, ask a deployment what a
given one can actually do, and manage the human accounts that log into the
dashboard. The second is diagnosis: `doctor` finds every connection string on
the box, says which one works, and names the broken piece rather than a symptom.

Existed as a dangling ``[project.scripts]`` entry pointing at a module that was
never written, so the installed command died with ``ModuleNotFoundError``. It was
removed; this is the version that earns the entry back, because "how do I get a
token, and what can this one do?" turned out to be the genuinely confusing part
of operating this service and had no tooling at all.

Deliberately dependency-free (``secrets``, ``urllib``, ``argparse``): the thing
you reach for when a deployment is misbehaving must not itself need an install
step, and this has to run on a login node where ``uv sync`` may not have happened.
The ``account`` and ``init-db`` commands import ``casebroker.db``, which is also
standard library only until it opens a Postgres DSN -- and they import it inside
the command, so the commands that do not need a database stay unaffected.
``export`` is the one command that needs more: it writes Parquet and Zarr, from
the ``export`` extra, and imports them (and httpx) inside the command too.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from . import USER_AGENT, __version__

# 32 bytes of urandom, base64url -> 43 chars. Same generator the .env.example has
# always recommended; having it in the tool means nobody has to remember it, and
# nobody reaches for a weaker source because the one-liner was inconvenient.
TOKEN_BYTES = 32

SCOPE_ENV = {
    "write": ("CASEBROKER_WRITE_TOKENS", "CASEBROKER_TOKENS"),
    "read": ("CASEBROKER_READ_TOKENS", "CASEBROKER_READONLY_TOKENS"),
}


def _get(broker: str, path: str, token: str | None, timeout: float = 30.0):
    req = urllib.request.Request(broker.rstrip("/") + path, headers={"User-Agent": USER_AGENT})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def _resolve_token(explicit: str | None, scope: str) -> str | None:
    """--token, else stdin, else the environment variable for that scope.

    Reading from stdin matters: a token passed as an argv value is visible in the
    process table and lands in shell history, which is precisely how a credential
    outlives the terminal it was typed into.
    """
    if explicit == "-":
        return sys.stdin.read().strip()
    if explicit:
        return explicit
    for name in SCOPE_ENV.get(scope, ()):
        raw = os.environ.get(name, "")
        if raw.strip():
            return raw.split(",")[0].strip()
    return None


def cmd_new(args) -> int:
    for _ in range(args.count):
        print(secrets.token_urlsafe(TOKEN_BYTES))
    if args.count and not args.quiet:
        canonical, legacy = SCOPE_ENV[args.scope]
        print(f"\n# Set as {canonical} on the service, then redeploy.", file=sys.stderr)
        print(f"# ({legacy} is the deprecated spelling and still works.)", file=sys.stderr)
        print("# Comma-separate to run several at once -- that is how you rotate",
              file=sys.stderr)
        print("# without stranding a worker mid-lease: add the new one, move the",
              file=sys.stderr)
        print("# workers over, then drop the old one.", file=sys.stderr)
    return 0


def cmd_check(args) -> int:
    """Ask the broker what a token can do, and optionally assert it."""
    # `--expect none` has no variable of its own: it asks "is this token dead?",
    # so the token to try is the write one, not no token at all.
    token = _resolve_token(args.token, args.expect if args.expect in SCOPE_ENV else "write")
    try:
        got = _get(args.broker, "/v1/whoami", token)
    except urllib.error.URLError as e:
        print(f"could not reach {args.broker}: {e}", file=sys.stderr)
        return 2
    scope = got.get("scope", "none")
    detail = got.get("detail")
    print(f"scope: {scope}" + (f"  ({detail})" if detail else ""))
    # Which credential answered, not just what it can do. A per-machine token
    # and a shared env token both report write, and "which one is this box
    # actually using?" is the question that matters when revoking one.
    kind = got.get("auth")
    # Only when something was actually recognised. `whoami` labels an
    # UNRECOGNISED credential `auth: "token"` too, so printing the kind
    # unconditionally told you a revoked machine token was a shared env one.
    if scope == "none":
        kind = None
    if kind == "machine":
        print(f"kind:  per-machine token for {got.get('machine')!r}")
    elif kind == "session":
        print(f"kind:  logged in as {got.get('user')!r} ({got.get('role')})")
    elif kind == "token":
        print("kind:  shared environment token")
    if not token:
        print("note: no token was sent (none given, none in the environment)",
              file=sys.stderr)
    if args.expect and scope != args.expect:
        print(f"FAILED: expected scope {args.expect!r}, got {scope!r}", file=sys.stderr)
        return 1
    return 0


def cmd_health(args) -> int:
    try:
        got = _get(args.broker, "/healthz", None)
    except urllib.error.URLError as e:
        print(f"could not reach {args.broker}: {e}", file=sys.stderr)
        return 2
    scopes = got.get("scopes", {})
    print(f"ok:      {got.get('ok')}")
    print(f"version: {got.get('version')}")
    print(f"auth:    {got.get('auth')}"
          f"  (write tokens: {scopes.get('write', '?')},"
          f" read tokens: {scopes.get('read', '?')})")
    print(f"db:      {got.get('db')}")
    if got.get("auth") == "accounts":
        print("         (secured by accounts -- no shared token configured)")
    if got.get("auth") == "OPEN":
        print("\nWARNING: auth is OFF -- every caller can lease, complete and add "
              "cases.\nOpen the dashboard and create an admin account, or run "
              "`casebroker account create`,\nbefore this faces a network. "
              "(CASEBROKER_WRITE_TOKENS still works too.)",
              file=sys.stderr)
        return 1
    return 0


def cmd_fleet(args) -> int:
    """Report what a scheduler is holding, from squeue, to the broker.

    Run on a login node -- that is the only place squeue exists. The broker
    cannot see SLURM itself: a queued worker has never contacted it, so until its
    first lease it does not exist there at all. Without this the dashboard can
    say "5,000 pending, 0 leased" while twenty workers sit third in the queue,
    and cannot tell that apart from nothing being scheduled.

    Intended for cron, e.g. every 5 minutes:
        */5 * * * * casebroker fleet --broker https://... --cluster Phoenix
    """
    import shutil
    if not shutil.which("squeue"):
        print("squeue not found — run this on a cluster login node", file=sys.stderr)
        return 2
    user = args.user or os.environ.get("USER") or ""
    cmd = ["squeue", "-h", "-u", user, "-o", "%T"]
    if args.name:
        cmd += ["-n", args.name]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except Exception as e:                       # noqa: BLE001
        print(f"squeue failed: {e}", file=sys.stderr)
        return 2
    if out.returncode != 0:
        print(f"squeue failed: {out.stderr.strip()[:300]}", file=sys.stderr)
        return 2

    states = [ln.strip().upper() for ln in out.stdout.splitlines() if ln.strip()]
    running = sum(1 for st in states if st == "RUNNING")
    # Everything not running and not finishing is waiting on the scheduler.
    # COMPLETING is counted as neither: it is on its way out, and counting it as
    # queued would show capacity that is actually leaving.
    queued = sum(1 for st in states if st in ("PENDING", "CONFIGURING", "REQUEUED",
                                              "RESIZING", "SUSPENDED"))
    token = _resolve_token(args.token, "write")
    body = json.dumps({"cluster": args.cluster, "queued": queued, "running": running,
                       "detail": args.detail}).encode("utf-8")
    req = urllib.request.Request(args.broker.rstrip("/") + "/v1/fleet", data=body,
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": USER_AGENT},
                                 method="POST")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            r.read()
    except urllib.error.HTTPError as e:
        print(f"broker rejected the report: {e.code} "
              f"{e.read()[:200].decode('utf-8', 'replace')}", file=sys.stderr)
        return 1
    except urllib.error.URLError as e:
        print(f"could not reach {args.broker}: {e}", file=sys.stderr)
        return 2
    print(f"{args.cluster}: {running} running, {queued} queued")
    return 0


# -- doctor -------------------------------------------------------------------

# Where a connection string plausibly lives. Every one found is tried and
# reported, which is the entire point: the failure this command exists for was
# three copies of the DSN in three files, two of them stale, with no way to tell
# which one the tooling was actually using.
DSN_ENV = ("CASEBROKER_DB", "DBSTRING")
DSN_FILES = (".env", "../.env", "DBSTRING.md", "DBSTRIG.md")

# Sibling checkouts. The copy that was ACTUALLY live during the 2026-09 rotation
# sat in a neighbouring repo's `.env`, not in this one -- so a doctor that looks
# only at its own working directory reports "no connection string found" while
# a working credential sits one directory over. A rotation runbook that says
# "doctor finds every copy" has to be true, or it quietly leaves a stale secret
# behind. Bounded to one level and to files named `.env`, so this stays a
# targeted look at where checkouts live rather than a scan of the disk.
DSN_GLOBS = ("../*/.env",)
MAX_SCANNED_BYTES = 1 << 20

# The query string is part of the DSN: without "?sslmode=disable" the self-hosted
# Postgres (no TLS) reads as broken. It does not end in the sentence's own "." or ",".
DSN_RE = r"postgres(?:ql)?://([^:\s]+):([^@\s]+)@([^:/\s]+):(\d+)/([\w-]+)(?:\?[^\s\"'`<>)]*[^\s\"'`<>).,;])?"


def _redact(dsn: str) -> str:
    import re
    return re.sub(r"(postgres(?:ql)?://[^:]+:)[^@]+(@)", r"\1***\2", dsn)


def _dsn_candidates(explicit):
    """[(origin, dsn)], de-duplicated, most explicit first."""
    import re
    out = []
    seen = set()

    def add(origin, text):
        for m in re.finditer(DSN_RE, text or ""):
            dsn = m.group(0)
            if dsn not in seen:
                seen.add(dsn)
                out.append((origin, dsn))

    if explicit:
        add("--dsn", explicit)
    for name in DSN_ENV:
        add("$" + name, os.environ.get(name, ""))
    paths = [pathlib.Path(rel) for rel in DSN_FILES]
    for pattern in DSN_GLOBS:
        try:
            paths.extend(sorted(pathlib.Path().glob(pattern)))
        except OSError:
            pass

    done = set()
    for path in paths:
        try:
            if not path.is_file():
                continue
            key = path.resolve()
            if key in done:
                continue
            done.add(key)
            if path.stat().st_size > MAX_SCANNED_BYTES:
                continue
            add(str(path), path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            pass
    return out


def _diagnose_pg(err, user):
    """Turn libpq's message into the thing that is actually wrong.

    Supabase's pooler answers a bad password with `password authentication
    failed for user "postgres"` -- naming the UPSTREAM role, not the
    `postgres.<project-ref>` that was actually supplied. That reads like a
    username problem and cost this project real time. The two failures ARE
    distinguishable and the distinction is the useful part: a recognised tenant
    with a bad password says "password authentication failed", while a tenant
    the pooler cannot resolve says "Tenant or user not found".
    """
    low = err.lower()
    if "tenant or user not found" in low or "enotenant" in low:
        return ("the pooler did not recognise the tenant -- for Supabase the user must keep its "
                "project suffix, e.g. postgres.<project-ref>, not bare postgres")
    if "password authentication failed" in low:
        return ("the tenant WAS recognised and the password was rejected. The message names the "
                "upstream role, not the " + repr(user) + " actually supplied -- so this is a "
                "stale password, not a wrong username")
    if "ssl connection is required" in low or "esslrequired" in low:
        return "the server demands TLS -- connect with sslmode=require"
    if "timeout" in low or "timed out" in low:
        return "no answer in time -- wrong host or port, or egress is blocked from here"
    if "could not translate host name" in low or "name or service not known" in low:
        return "the host name does not resolve"
    return err.strip().splitlines()[0][:200]


def _check_dsn(dsn):
    """(ok, [detail lines]) for one connection string."""
    import re
    lines = []
    m = re.match(DSN_RE, dsn)
    user = m.group(1)
    try:
        import psycopg
    except ImportError:
        lines.append("    psycopg not installed here, so the DSN cannot be tested "
                     "(the broker check below uses the service's own connection)")
        return None, lines
    try:
        # TLS unless the DSN says otherwise, as db.connect does.
        if "sslmode=" not in dsn:
            dsn += ("&" if "?" in dsn else "?") + "sslmode=require"
        with psycopg.connect(dsn, connect_timeout=20) as c:
            with c.cursor() as cur:
                cur.execute("SELECT current_user, version()")
                who, ver = cur.fetchone()
                lines.append("    connected as " + who + " -- " + ver.split(",")[0])
                # Campaign tables AND identity tables. Checking only the
                # five campaign ones reported "schema present" on a database
                # with no auth layer at all -- which is exactly the database
                # you get from a deployment that never finished upgrading.
                cur.execute("SELECT table_name FROM information_schema.tables "
                            "WHERE table_schema = 'public'")
                have = {r[0] for r in cur.fetchall()}
                campaign = {'cases', 'events', 'workers', 'fleet', 'footprints'}
                identity = {'users', 'sessions', 'worker_tokens'}
                if not have & campaign:
                    lines.append("    schema NOT present -- no campaign tables here")
                    return False, lines
                lines.append("    campaign tables: %d/%d" % (len(have & campaign), len(campaign)))
                missing_campaign = sorted(campaign - have)
                if missing_campaign:
                    lines.append("    MISSING: " + ", ".join(missing_campaign))
                if identity <= have:
                    cur.execute("SELECT count(*) FILTER (WHERE role = 'admin'), count(*) "
                                "FROM users")
                    admins, users = cur.fetchone()
                    if users == 0:
                        lines.append("    accounts: none -- this broker is still in "
                                     "first-run setup, and /v1/auth/setup is open to "
                                     "whoever reaches it first")
                    elif admins == 0:
                        lines.append("    accounts: %d, but NONE is an admin -- nobody "
                                     "can manage this broker" % users)
                    else:
                        lines.append("    accounts: %d (%d admin)" % (users, admins))
                else:
                    lines.append("    identity tables MISSING (%s) -- accounts, sessions "
                                 "and per-machine worker tokens cannot work; start the "
                                 "broker once, or run `casebroker init-db`, to create them"
                                 % ", ".join(sorted(identity - have)))
                if 'schema_meta' in have:
                    cur.execute("SELECT value FROM schema_meta WHERE key = 'version'")
                    row = cur.fetchone()
                    lines.append("    schema version: " + (row[0] if row else "unrecorded"))
                else:
                    lines.append("    schema version: predates the version marker")
                cur.execute("SELECT state, count(*) FROM cases GROUP BY state ORDER BY 2 DESC")
                rows = cur.fetchall()
                summary = ", ".join("%s %s" % (st, format(n, ",")) for st, n in rows)
                lines.append("    cases: " + (summary or "none"))
        return True, lines
    except Exception as e:                      # noqa: BLE001 -- reported, never fatal
        lines.append("    " + _diagnose_pg(str(e), user))
        return False, lines



# -- accounts, straight against the database ---------------------------------
#
# The browser flow (first visit -> "Set up this broker") is the pleasant path and
# stays the recommended one. This exists for the three cases it cannot serve:
# a broker already on the internet, where whoever reaches /v1/auth/setup first
# becomes the permanent admin; a forgotten password, which previously meant
# hand-writing an scrypt hash into production; and any headless deployment where
# there is no browser to open.
#
# These talk to the DATABASE, not to the broker's API, so they work when the
# service is down and need no credential beyond the one that reaches Postgres.


def _account_db(args):
    """Open the campaign database named by --db or the environment."""
    from . import db
    dsn = args.db
    if not dsn:
        # $CASEBROKER_DB first, and taken VERBATIM. _dsn_candidates finds
        # connection strings by matching DSN_RE, which only recognises
        # `postgres://` -- so a SQLite path, which is what the service itself
        # accepts and what every local deployment sets, was invisible to it and
        # these commands answered "no database given" with CASEBROKER_DB
        # plainly set. db.connect() decides the engine from the shape of the
        # string, exactly as the service does, so nothing here needs to.
        for env in DSN_ENV:
            value = os.environ.get(env, "").strip()
            if value:
                dsn = value
                print("using $%s: %s" % (env, _redact(dsn)), file=sys.stderr)
                break
    if not dsn:
        # No file search here, unlike `doctor`: these commands WRITE, and the
        # first DSN lying in a .env nearby may be a stale or foreign database.
        print("no database given and none found in " +
              ", ".join("$" + e for e in DSN_ENV) +
              "\n  -> pass --db <path-or-dsn>", file=sys.stderr)
        return None
    return db.connect(dsn)


def db_roles() -> tuple[str, ...]:
    """The role names, read from db.ROLES rather than restated here.

    Spelled out in argparse `choices`, a role the CLI had not heard of would be
    refused before the database ever saw it -- so the list has to come from the
    one place that defines it. Imported lazily like every other db use in this
    module, since building the parser must not need a database driver.
    """
    from . import db
    return db.ROLES


def _read_password(args, prompt: str) -> str | None:
    """From stdin when asked, otherwise an interactive double-entry prompt.

    Never from a command-line flag: an argv password lands in shell history, in
    `ps` output, and in any process listing the machine keeps.
    """
    if args.password_stdin:
        pw = sys.stdin.readline().rstrip("\r\n")   # as the login commands read it
        if len(pw) < 12:
            print("password must be at least 12 characters", file=sys.stderr)
            return None
        return pw
    import getpass
    first = getpass.getpass(prompt)
    if len(first) < 12:
        # Length over composition rules, matching the API: it is the only
        # property that reliably predicts a guessable password.
        print("password must be at least 12 characters", file=sys.stderr)
        return None
    if first != getpass.getpass("again: "):
        print("passwords do not match", file=sys.stderr)
        return None
    return first


def cmd_account_create(args) -> int:
    from . import auth, db
    conn = _account_db(args)
    if conn is None:
        return 2
    pw = _read_password(args, "password for %s: " % args.username)
    if pw is None:
        return 2
    try:
        user = db.create_user(conn, args.username, auth.hash_password(pw), role=args.role)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception as exc:                             # noqa: BLE001
        import sqlite3
        # Only the unique error means "exists"; a lost connection must not read as that.
        if not (isinstance(exc, sqlite3.IntegrityError) or getattr(exc, "sqlstate", None) == "23505"):
            raise
        print("an account named %r already exists" % args.username, file=sys.stderr)
        return 1
    print("created %s (%s)" % (user["username"], user["role"]))
    return 0


def cmd_account_list(args) -> int:
    from . import db
    conn = _account_db(args)
    if conn is None:
        return 2
    users = db.list_users(conn)
    if not users:
        print("no accounts yet -- this broker is still in first-run setup")
        return 0
    width = max(len(u["username"]) for u in users)
    for u in users:
        seen = u["last_login_at"]
        print("  %-*s  %-6s  last login %s"
              % (width, u["username"], u["role"],
                 _stamp(seen) if seen else "never"))
    return 0


def cmd_account_passwd(args) -> int:
    """Set a password without knowing the old one. This is the recovery path."""
    from . import auth, db
    conn = _account_db(args)
    if conn is None:
        return 2
    pw = _read_password(args, "new password for %s: " % args.username)
    if pw is None:
        return 2
    if not db.set_password(conn, args.username, auth.hash_password(pw)):
        print("no account named %r" % args.username, file=sys.stderr)
        return 1
    # Worth saying out loud: the operator may be doing this because a laptop was
    # lost, and "did that actually kick them out?" is the question they have.
    print("password changed for %s; every session it held is now revoked"
          % args.username)
    return 0


def cmd_account_role(args) -> int:
    from . import db
    conn = _account_db(args)
    if conn is None:
        return 2
    try:
        changed = db.set_role(conn, args.username, args.role)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if not changed:
        print("no account named %r" % args.username, file=sys.stderr)
        return 1
    print("%s is now %s" % (args.username, args.role))
    return 0


def cmd_account_delete(args) -> int:
    from . import db
    conn = _account_db(args)
    if conn is None:
        return 2
    try:
        removed = db.delete_user(conn, args.username)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if not removed:
        print("no account named %r" % args.username, file=sys.stderr)
        return 1
    print("deleted %s" % args.username)
    return 0


def cmd_initdb(args) -> int:
    """Create or bring forward the schema without starting the service.

    The broker already does this on its first connection, so this is not
    normally necessary. It is here for the two moments when doing it separately
    is the point: proving a new database and its credentials work before a
    deploy depends on them, and applying a column that a running service would
    hit mid-request.
    """
    from . import db
    conn = _account_db(args)
    if conn is None:
        return 2
    version = db.schema_version(conn)
    tables = sorted(db.parse_schema_columns(db.SCHEMA))
    print("schema applied -- version %s, %d tables" % (version, len(tables)))
    print("  " + ", ".join(tables))
    if db.count_users(conn) == 0:
        print("\nno accounts yet. Either open the dashboard and set one up, or:")
        print("  casebroker account create --username <you> --role admin")
    return 0


def _stamp(epoch) -> str:
    import datetime
    return datetime.datetime.fromtimestamp(
        int(epoch), datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")



# -- talking to a broker as an admin -----------------------------------------
#
# The release and parts commands authenticate as a HUMAN and throw the session
# away immediately: a password typed once leaves nothing behind but what the
# command did. (`casebroker worker setup`, which used the same helpers to enrol a
# Python worker, went with that worker; an E3D node pairs itself, E3D setup-sim-node.)


def _cookie_opener():
    """A urllib opener that keeps cookies, for the login -> issue -> logout run."""
    import http.cookiejar
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def _call(opener, broker: str, method: str, path: str, payload=None,
          timeout: float = 30.0):
    """(status, decoded body). Never raises on an HTTP error status -- the
    caller wants to explain a 401 or a 409, not print a traceback at someone
    who simply mistyped a password. A broker that cannot be reached is status 0."""
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        broker.rstrip("/") + path, data=data, method=method,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT})
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "{}")
        except Exception:                                    # noqa: BLE001
            return e.code, {}
    except OSError as exc:                           # URLError, a reset connection, a timeout
        return 0, {"detail": str(getattr(exc, "reason", None) or exc)}


# -- releases: the catalog from a terminal or a CI step ------------------------
#
# The E3D node build writes release.json ([{build, platform, file, sha256}]);
# until now the only way to register it was to paste it into the dashboard,
# which is a step someone has to remember after every build. These make it a
# line in a workflow, behind the same admin login the dashboard uses.

def _admin_session(args):
    """Log in as an admin and return the opener, or None after saying why not.

    The password comes from --password-stdin (a CI secret piped in) or a
    prompt; it is never taken from an argument, where `ps` would show it."""
    opener = _cookie_opener()
    status, body = _call(opener, args.broker, "GET", "/v1/auth/state")
    if status != 200:
        print("cannot reach %s (%s)" % (args.broker, body.get("detail", status)), file=sys.stderr)
        return None
    if body.get("needs_setup"):
        print("this broker has no account yet -- create the admin account first "
              "(`casebroker account create`, or the dashboard).", file=sys.stderr)
        return None
    username = args.username or input("broker username: ").strip()
    if getattr(args, "password_stdin", False):
        password = sys.stdin.readline().rstrip("\r\n")
    else:
        import getpass
        password = getpass.getpass("password for %s: " % username)
    status, body = _call(opener, args.broker, "POST", "/v1/auth/login",
                         {"username": username, "password": password})
    if status != 200:
        print("login failed: %s" % body.get("detail", status), file=sys.stderr)
        return None
    if body.get("role") != "admin":
        print("%r is a %s; changing what the fleet runs needs an admin."
              % (username, body.get("role")), file=sys.stderr)
        return None
    return opener


def cmd_reopen(args) -> int:
    """Put quarantined cases back in the pool with their attempts refunded (POST
    /v1/cases/reopen), as an admin. Says what matches first; reopens only with --apply,
    then in batches until nothing more matches. The cases a machine failed rather than
    the site: "its lease expired" (a node that lost its heartbeat), a stopped daemon."""
    if not args.error_contains and not args.case_id:
        print("say which cases: --error-contains <text> and/or --case-id <id> (repeatable)", file=sys.stderr)
        return 2
    opener = _admin_session(args)
    if opener is None:
        return 1

    def call(dry: bool):
        q = [("dry_run", "true" if dry else "false"), ("limit", str(args.limit))]
        if args.error_contains:
            q.append(("error_contains", args.error_contains))
        q += [("case_id", c) for c in args.case_id or []]
        return _call(opener, args.broker, "POST", "/v1/cases/reopen?" + urllib.parse.urlencode(q), timeout=120)

    try:
        status, got = call(True)
        if status != 200:
            print("refused: %s" % got.get("detail", status), file=sys.stderr)
            return 1
        print("%d quarantined case(s) match" % got.get("matched", 0))
        for ex in got.get("examples") or []:
            first = (ex.get("last_error") or "").splitlines()[0] if ex.get("last_error") else ""
            print("  %s  %s" % (ex.get("case_id"), first[:110]))
        if not args.apply:
            print("dry run: pass --apply to reopen them")
            return 0
        total = 0
        for _ in range(200):
            status, got = call(False)
            if status != 200:
                print("refused after %d reopened: %s" % (total, got.get("detail", status)), file=sys.stderr)
                return 1
            n = int(got.get("reopened") or 0)
            total += n
            if n == 0 or not got.get("capped"):
                break
        print("reopened %d case(s), their attempts refunded" % total)
    finally:
        _call(opener, args.broker, "POST", "/v1/auth/logout")
    return 0


def cmd_custody(args) -> int:
    """Is every finished case's data on the broker? Exit 0 only when it is.

    `done` is the node's word; this is what has ARRIVED (GET /v1/custody): the archive, every
    part the nodes shipped -- the mesh and each direction, which the archive leaves out -- and
    each direction's pedestrian field. Asked before a disk that still holds results is wiped
    (PACE purges its scratch at the end of a semester): `--under /storage/ice1` lists only the
    cases whose result was left there."""
    if args.username:
        opener = _cookie_opener()
        import getpass
        password = (sys.stdin.readline().rstrip("\r\n") if args.password_stdin
                    else getpass.getpass("password for %s: " % args.username))
        status, body = _call(opener, args.broker, "POST", "/v1/auth/login",
                             {"username": args.username, "password": password})
        if status != 200:
            print("login failed: %s" % body.get("detail", status), file=sys.stderr)
            return 2
    else:
        opener = urllib.request.build_opener()
        token = _resolve_token(args.token, "read")
        if token:
            opener.addheaders = [("Authorization", "Bearer " + token)]
    status, c = _call(opener, args.broker, "GET", "/v1/custody?limit=5000&older_than_hours=%g" % args.older_than_hours,
                      timeout=300)
    if status != 200:
        print("%s: %s" % (status, c.get("detail", "")), file=sys.stderr)
        return 2
    store = c.get("part_store") or {}
    print("done cases            : %s" % f"{c['done']:,}")
    print("with everything stored: %s" % f"{c['stored']:,}")
    print("without the archive   : %s" % f"{c['missing_archive']:,}")
    print("with parts not stored : %s (%.1f GB)" % (f"{c.get('missing_parts', 0):,}",
                                                    (c.get("missing_parts_bytes") or 0) / 1e9))
    print("without every field   : %s" % f"{c['missing_fields']:,}")
    if not store.get("enabled"):
        print("!! this broker keeps no parts (CASEBROKER_PARTS_DIR): nothing can arrive", file=sys.stderr)
    elif set(store.get("keeps") or []) != {"mesh", "direction", "archive"}:
        print("!! this broker keeps only %s (CASEBROKER_PARTS_KEEP): the other kinds stay on the nodes' disks"
              % ", ".join(store.get("keeps") or []), file=sys.stderr)
    where = c.get("by_location") or {}
    if where:
        print("\nincomplete, by where the result was left:")
        for loc, n in sorted(where.items(), key=lambda kv: -kv[1]):
            print("  %6s  %s" % (f"{n:,}", loc))
    cases = [x for x in c.get("cases", []) if not args.under or (x.get("result_uri") or "").find(args.under) >= 0]
    if cases:
        print("\n%-24s %-26s %s" % ("case", "missing", "result"))
        for x in cases:
            what = []
            for m in x["missing"]:
                if m == "fields" and x.get("fields_expected") is not None:
                    what.append("fields %s/%s" % (x["fields"], x["fields_expected"]))
                elif m == "parts":
                    what.append("parts " + ",".join(x.get("parts_missing") or [])[:60])
                else:
                    what.append(m)
            print("%-24s %-26s %s" % (x["case_id"], "; ".join(what)[:26], x.get("result_uri") or ""))
        if c.get("total", 0) > len(c.get("cases", [])):
            print("... %d more" % (c["total"] - len(c["cases"])))
    complete = c["stored"] == c["done"]
    print("\n" + ("every finished case is on the broker" if complete
                  else "NOT everything is on the broker yet: run the done-folder upload where the results were left "
                       "(docs/pace-hpc.md, 'Before a purge')"))
    return 0 if complete else 1


def _print_catalog(r: dict) -> None:
    f = r.get("fleet") or {}
    target = r.get("target_build")
    print("target   : %s%s" % (target or "(none)",
                               "  (nodes switch: %s)" % r.get("target_apply") if target else ""))
    if r.get("previous_target"):
        print("previous : %s" % r["previous_target"])
    if r.get("blocked_builds"):
        print("blocked  : %s" % ", ".join(r["blocked_builds"]))
    if f:
        print("fleet    : %d worker(s) in 24 h, %d on target, %d behind (%d stuck, %d cannot "
              "update by themselves), %d undeclared, %d rolled back from an update"
              % (f.get("workers", 0), f.get("on_target", 0), f.get("behind", 0), f.get("stuck", 0),
                 f.get("cannot_update", 0), f.get("undeclared", 0), f.get("update_failed", 0)))
    for b in r.get("builds") or []:
        print("  %-30s %-22s workers %d/%d  done %d  unconverged %d  failed %d%s" % (
            b["build"], " ".join(b.get("published") or []) or "(not published)",
            b.get("active", 0), b.get("workers", 0), b.get("done", 0), b.get("unconverged", 0),
            b.get("failed", 0),
            "  no file for %s" % ", ".join(b["missing_platforms"]) if b.get("missing_platforms") else ""))
        if b.get("knows") is not None:
            print("      knows %s%s" % (
                ", ".join(b["knows"]) or "(no recipe)",
                ("; does not know %s" % ", ".join(b["missing_recipes"])) if b.get("missing_recipes") else ""))


def _admin_call(args, method: str, path: str, payload, said: str) -> int:
    """One admin call, printed as the catalog it returns. Logs out whatever
    happens: no fortnight-long admin session left on a CI runner."""
    opener = _admin_session(args)
    if opener is None:
        return 1
    try:
        status, got = _call(opener, args.broker, method, path, payload)
        if status != 200:
            print("refused: %s" % got.get("detail", status), file=sys.stderr)
            return 1
        print(said)
        _print_catalog(got)
    finally:
        _call(opener, args.broker, "POST", "/v1/auth/logout")
    return 0


def cmd_release_list(args) -> int:
    opener = urllib.request.build_opener()
    token = _resolve_token(args.token, "read")
    if token:
        opener.addheaders = [("Authorization", "Bearer " + token)]
    status, body = _call(opener, args.broker, "GET", "/v1/releases")
    if status != 200:
        print("%s: %s" % (status, body.get("detail", "")), file=sys.stderr)
        return 1
    _print_catalog(body)
    return 0


def _sha256_file(path: pathlib.Path) -> str:
    import hashlib
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _put_bytes(opener, broker: str, path: str, data: bytes, timeout: float = 300.0):
    """(status, decoded body) of one raw PUT: a chunk of a file, not JSON."""
    req = urllib.request.Request(
        broker.rstrip("/") + path, data=data, method="PUT",
        headers={"Content-Type": "application/octet-stream", "User-Agent": USER_AGENT})
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "{}")
        except Exception:                                    # noqa: BLE001
            return e.code, {}
    except OSError as exc:                           # URLError, a reset connection, a timeout
        return 0, {"detail": str(getattr(exc, "reason", None) or exc)}


#: Answers that mean "not now" rather than "no": a dropped connection (0), a proxy
#: while the broker restarts for a deploy, a rate limit. 507 (the store is full) is a "no".
_HICCUPS = (0, 429, 500, 502, 503, 504)
_pause = time.sleep


def _upload_release_file(opener, broker: str, row: dict, path: pathlib.Path,
                         wait_seconds: float = 1800.0, hiccups: int = 8) -> bool:
    """Send one registered build's file to the broker, in the chunks it asks for,
    resuming wherever the upload stands -- a CI runner that loses its connection
    halfway through 200 MB starts again from the broker's offset, not from zero.
    True once the broker holds it (it hashes the whole file before saying so)."""
    from urllib.parse import quote
    build, platform = str(row.get("build")), str(row.get("platform"))
    if not path.is_file():
        print("%s %s: no file %s to upload" % (build, platform, path), file=sys.stderr)
        return False
    size = path.stat().st_size
    sha = _sha256_file(path)
    if sha != str(row.get("sha256") or "").lower():
        print("%s hashes to %s, not the %s registered for %s %s"
              % (path, sha, row.get("sha256"), build, platform), file=sys.stderr)
        return False
    where = "/v1/releases/%s/%s/upload" % (quote(build, safe=""), quote(platform, safe=""))
    deadline = time.monotonic() + wait_seconds

    def ask():
        return _call(opener, broker, "POST", where, {"sha256": sha, "bytes": size}, timeout=60)

    status, body = ask()
    missed = 0
    while True:
        if status in _HICCUPS and missed < hiccups:
            # Wait, ask where the upload stands, and go on from there: a chunk that did
            # arrive before the connection dropped is not sent twice.
            missed += 1
            print("  %s %s: %s; asking again in %d s" % (build, platform, body.get("detail", status), 5 * missed),
                  file=sys.stderr)
            _pause(5 * missed)
            status, body = ask()
            continue
        if status != 200:
            detail = body.get("detail", status)
            print("%s %s: upload refused: %s" % (build, platform, detail), file=sys.stderr)
            return False
        state = body.get("state")
        if state == "stored":
            print("%s %s: the broker holds %s (%.0f MB)" % (build, platform, row.get("file"), size / 1e6))
            return True
        if time.monotonic() > deadline:
            print("%s %s: still %s after %.0f s; giving up" % (build, platform, state, wait_seconds),
                  file=sys.stderr)
            return False
        if state == "verifying":
            _pause(2)
            status, body = ask()
            continue
        offset = int(body.get("offset") or 0)
        chunk = max(1, min(int(body.get("chunk_bytes") or 32 * 1024 * 1024),
                           int(body.get("max_chunk_bytes") or 64 * 1024 * 1024)))
        with open(path, "rb") as f:
            f.seek(offset)
            data = f.read(chunk)
        status, body = _put_bytes(opener, broker, "%s?offset=%d&bytes=%d" % (where, offset, size), data)
        if status == 409:
            # Not where the broker's upload stands (a chunk that did arrive, retried): ask
            # where it is and go on from there.
            status, body = ask()
            continue
        if status == 200:
            missed = 0
            print("  %s %s: %.0f of %.0f MB" % (build, platform, int(body.get("offset") or 0) / 1e6, size / 1e6))


def cmd_release_register(args) -> int:
    """Register what a build workflow wrote: [{build, platform, file, sha256}] --
    and with --upload DIR, send each file from DIR to the broker, which then holds
    it for the nodes to fetch."""
    text = sys.stdin.read() if args.file == "-" else pathlib.Path(args.file).read_text(encoding="utf-8")
    try:
        rows = json.loads(text)
    except ValueError as e:
        print("%s is not JSON: %s" % (args.file, e), file=sys.stderr)
        return 2
    if isinstance(rows, dict):
        rows = [rows]
    if not isinstance(rows, list) or not rows:
        print("%s holds no release rows" % args.file, file=sys.stderr)
        return 2
    opener = _admin_session(args)
    if opener is None:
        return 1
    try:
        for row in rows:
            payload = {k: row.get(k) for k in ("build", "platform", "file", "sha256", "notes")}
            if args.notes:
                payload["notes"] = args.notes
            status, body = _call(opener, args.broker, "POST", "/v1/releases", payload)
            if status != 200:
                print("%s %s: %s" % (row.get("build"), row.get("platform"), body.get("detail", status)),
                      file=sys.stderr)
                return 1
            print("registered %s for %s (%s)" % (payload["build"], payload["platform"], payload["file"]))
        if args.upload:
            folder = pathlib.Path(args.upload)
            for row in rows:
                # A bare name, as release.json writes it: never a path that leaves DIR.
                name = pathlib.Path(str(row.get("file") or "")).name
                if not name or not _upload_release_file(opener, args.broker, row, folder / name):
                    return 1
    finally:
        _call(opener, args.broker, "POST", "/v1/auth/logout")
    return 0


def cmd_release_target(args) -> int:
    body = {"build": None if args.build in ("none", "-", "") else args.build, "force": args.force}
    if args.apply:
        body["apply"] = args.apply
    return _admin_call(args, "PUT", "/v1/releases/target", body,
                       "fleet target: %s" % (body["build"] or "(none)"))


def cmd_release_promote(args) -> int:
    return _admin_call(args, "POST", "/v1/releases/promote", {"worker_id": args.worker_id},
                       "promoted %s's build to the fleet" % args.worker_id)


def cmd_release_rollback(args) -> int:
    return _admin_call(args, "POST", "/v1/releases/rollback", {"block": args.block},
                       "rolled back" + (", and blocked the build left" if args.block else ""))


def cmd_parts_reset(args) -> int:
    """Forget what a case shipped to the master, so the next node meshes it afresh.
    Only for a master that is gone for good: a node does not solve a case on a mesh
    it cannot fetch, and waits for it instead."""
    opener = _admin_session(args)
    if opener is None:
        return 1
    try:
        status, got = _call(opener, args.broker, "DELETE", "/v1/cases/%s/parts" % args.case_id)
        if status != 200:
            print("refused: %s" % got.get("detail", status), file=sys.stderr)
            return 1
        print("%s: dropped %d part(s); the next node meshes it afresh" % (args.case_id, got["dropped"]))
    finally:
        _call(opener, args.broker, "POST", "/v1/auth/logout")
    return 0


# -- fields: stored pedestrian fields replaced by a re-probe of the same solution ----------

def _umag_header(blob: bytes) -> dict:
    """The JSON header of a umag/1 blob, gzip-wrapped or not; ValueError otherwise."""
    import gzip
    import struct
    if blob[:2] == b"\x1f\x8b":
        blob = gzip.decompress(blob)
    if len(blob) < 12 or blob[:4] != b"UMAG":
        raise ValueError("not a umag/1 container")
    (hlen,) = struct.unpack("<I", blob[8:12])
    header = json.loads(blob[12:12 + hlen].decode("utf-8"))
    if not isinstance(header, dict):
        raise ValueError("its header is not a JSON object")
    return header


def cmd_fields_reprobe(args) -> int:
    """Replace stored pedestrian fields with re-probed ones, as an admin (PUT
    /v1/cases/{id}/fields/{dir}/reprobe): the same solution sampled again with
    cellPointWallModified, as Eddy3D's reprobe_case.py writes it. Each .umag file
    named, or found under a folder named, goes to the case and direction its header
    names. Without --apply the broker only checks each one and says what it would
    replace. Bytes it holds already answer "unchanged", so an interrupted run is
    simply run again."""
    from urllib.parse import quote
    files: list[pathlib.Path] = []
    for p in args.paths:
        path = pathlib.Path(p)
        if path.is_dir():
            files += sorted(path.rglob("*.umag"))
        elif path.is_file():
            files.append(path)
        else:
            print("no such file or folder: %s" % p, file=sys.stderr)
            return 2
    jobs = []
    for f in files:
        try:
            header = _umag_header(f.read_bytes())
        except (OSError, ValueError) as exc:
            print("%s: %s" % (f, exc), file=sys.stderr)
            return 2
        if not header.get("case_id") or not header.get("direction"):
            print("%s: its header names no case_id and direction" % f, file=sys.stderr)
            return 2
        jobs.append((f, str(header["case_id"]), str(header["direction"])))
    if not jobs:
        print("no .umag files in %s" % ", ".join(args.paths), file=sys.stderr)
        return 2
    opener = _admin_session(args)
    if opener is None:
        return 1
    bad = 0
    try:
        status, health = _call(opener, args.broker, "GET", "/healthz")
        if status == 200 and "field_reprobe" not in (health.get("features") or []):
            print("this broker (%s) has no re-probe route yet" % health.get("version", "?"), file=sys.stderr)
            return 1
        for f, case_id, direction in jobs:
            where = "/v1/cases/%s/fields/%s/reprobe%s" % (
                quote(case_id, safe=""), quote(direction, safe=""), "" if args.apply else "?dry_run=true")
            body = f.read_bytes()
            for missed in range(6):
                status, got = _put_bytes(opener, args.broker, where, body, timeout=120)
                if status not in _HICCUPS:
                    break
                print("  %s %s: %s; trying again in %d s" % (case_id, direction, got.get("detail", status),
                                                            5 * (missed + 1)), file=sys.stderr)
                _pause(5 * (missed + 1))
            if status != 200:
                bad += 1
                print("%s %s: refused (%s): %s" % (case_id, direction, status, got.get("detail", "")),
                      file=sys.stderr)
            elif got.get("unchanged"):
                print("%s %s: unchanged, the broker holds %s already" % (case_id, direction, got["sha256"][:12]))
            else:
                print("%s %s: %s %s (%s) with %s" % (
                    case_id, direction, "replaced" if args.apply else "would replace",
                    str(got.get("replaced_sha256"))[:12],
                    got.get("replaced_interpolation") or "no interpolation named", str(got.get("sha256"))[:12]))
        print("%d of %d field(s) %s" % (
            len(jobs) - bad, len(jobs),
            "replaced or held already" if args.apply else "can replace the stored one; dry run: pass --apply"))
    finally:
        _call(opener, args.broker, "POST", "/v1/auth/logout")
    return 0 if bad == 0 else 1


def cmd_repro(args) -> int:
    from . import repro
    token = _resolve_token(args.token, "write")
    if not token:
        print("a token for --broker is needed to read the case (--token, '-' for stdin, "
              "or CASEBROKER_WRITE_TOKENS)", file=sys.stderr)
        return 2
    return repro.run_repro(args.case_id, source=args.broker, source_token=token, e3d=args.e3d,
                           root=args.root, cpus=args.cpus, engine=args.engine, port=args.port,
                           case_timeout=args.case_timeout)


def cmd_export(args) -> int:
    """Pull a dataset snapshot from a broker: Parquet tables, a Zarr store of every
    field, and a card naming the broker, the filters and each file's sha256
    (casebroker/export.py, docs/dataset.md)."""
    from . import export
    if not args.broker:
        print("give --broker, or set CASEBROKER_URL", file=sys.stderr)
        return 2
    if args.limit is not None and args.limit < 1:
        print("--limit must be at least 1", file=sys.stderr)
        return 2
    opts = export.Options(
        broker=args.broker, out=pathlib.Path(args.out), token=_resolve_token(args.token, "read"),
        recipes=args.recipe or [], splits=args.split or [], labels=args.label or [],
        state=None if args.state in ("all", "any", "") else args.state, height_m=args.height_m,
        limit=args.limit, workers=max(1, args.workers), fields=not args.no_fields)
    try:
        return export.run(opts)
    except export.ExportError as e:
        print(str(e) if str(e) == export.NEEDS_EXTRA else f"export: {e}", file=sys.stderr)
        return 2
    except OSError as e:                     # --out unwritable, or the disk filled
        print(f"export: {e}", file=sys.stderr)
        return 2


def cmd_triage(args) -> int:
    from . import repro
    findings = repro.triage(args.study, node_log=args.node_log)
    for f in findings + ([] if repro.signatures(findings) else
                         ["no known signature found -- read the step logs under mesh*/ and case_*/"]):
        print(f"- {f}")
    return 1 if repro.signatures(findings) else 0


def cmd_archives(args) -> int:
    """What a folder of case archives holds, per case -- a node's done folder, or a
    copy of one: complete, waiting for parts not copied yet, or partial -- the parts
    a node shipped before it stopped (casebroker/archives.py)."""
    from . import archives
    done = pathlib.Path(args.done)
    if not done.is_dir():
        print(f"not a folder: {done}", file=sys.stderr)
        return 2
    found = archives.scan(done, verify=args.verify)
    if args.state:
        found = [c for c in found if c.state == args.state]
    if args.json:
        print(json.dumps([c.as_json() for c in found], indent=2))
        return 0
    for c in found:
        dirs = sum(1 for p in c.parts if ".case_" in p.name)
        mesh = "mesh" if any(p.name.endswith(".mesh.tar.gz") for p in c.parts) else "no mesh"
        extra = f" · missing {', '.join(c.missing)}" if c.missing else ""
        extra += f" · sha256 mismatch {', '.join(c.corrupt)}" if c.corrupt else ""
        extra += " · archive unreadable" if c.state == "corrupt" and not c.corrupt else ""
        print(f"{c.case_id}  {c.state:<8}  {mesh}, {dirs} direction part(s){extra}")
    counts: dict[str, int] = {}
    for c in found:
        counts[c.state] = counts.get(c.state, 0) + 1
    print(f"{len(found)} case(s): " + ", ".join(f"{n} {s}" for s, n in sorted(counts.items())) if found else "nothing here")
    return 0


def cmd_doctor(args) -> int:
    """Check the database, the broker and the token, and name the broken one.

    Written after an evening lost to a stale connection string: the tooling had
    three copies of the DSN, two out of date, and the error pointed at the wrong
    thing. Every check here is one whose failure was once mistaken for something
    else.
    """
    ok = True
    print("E3D Simulation Broker -- doctor\n")

    print("database")
    candidates = _dsn_candidates(args.dsn)
    if not candidates:
        print("    no connection string in " + ", ".join("$" + e for e in DSN_ENV)
              + " or " + ", ".join(DSN_FILES))
        print("    (only matters for direct database work -- the broker carries its own)")
    working, untested = [], False
    for origin, dsn in candidates:
        good, lines = _check_dsn(dsn)
        if good is None:
            untested = True
            print("  ----  " + origin + ": " + _redact(dsn))
        else:
            print(("  PASS  " if good else "  FAIL  ") + origin + ": " + _redact(dsn))
        for line in lines:
            print(line)
        if good:
            working.append(origin)
    stale = [o for o, _ in candidates if o not in working]
    if candidates and not working and not untested:
        ok = False
        print("    -> none of the connection strings found here works")
    elif working and stale:
        # Not a failure -- one of them works, which is what matters. But a stale
        # duplicate lying around IS how the wrong one gets picked up next time,
        # so it is called out and reflected in the summary rather than buried
        # under "all checks passed" while a FAIL line sits on screen.
        print("    -> use " + working[0] + "; stale, delete or correct: " + ", ".join(stale))

    print("\nbroker")
    if not args.broker:
        print("    skipped (pass --broker)")
    else:
        try:
            h = _get(args.broker, "/healthz", None)
            print("  PASS  " + args.broker + " -- version " + str(h.get("version"))
                  + ", auth " + str(h.get("auth")))
            if not h.get("db_ok"):
                ok = False
                print("  FAIL  the broker cannot reach ITS database -- that is the service's "
                      "own DSN, not necessarily any of the ones above")
            else:
                print("    its database: " + str(h.get("db", "not reported")))
            if h.get("auth") == "OPEN":
                print("    WARNING: auth is OFF -- anyone who can reach this can lease, "
                      "complete and delete cases")
        except Exception as e:                  # noqa: BLE001
            ok = False
            print("  FAIL  cannot reach " + args.broker + ": " + str(e))

    print("\ntoken")
    token = _resolve_token(args.token, "write")
    if not args.broker:
        print("    skipped (needs --broker)")
    elif not token:
        print("    none supplied and none in " + ", ".join(SCOPE_ENV["write"]))
    else:
        try:
            scope = _get(args.broker, "/v1/whoami", token).get("scope", "none")
            if scope == "none":
                ok = False
                print("  FAIL  the broker does not recognise this token.")
                print("        A per-machine token (dashboard > Machines > Issue token) "
                      "works immediately\n        and needs no redeploy -- if this is one, "
                      "it has been revoked or mistyped.")
                print("        A shared environment token only works once it is in "
                      "CASEBROKER_WRITE_TOKENS\n        on the service AND the service "
                      "has been redeployed.")
            else:
                print("  PASS  scope " + scope)
        except Exception as e:                  # noqa: BLE001
            ok = False
            print("  FAIL  " + str(e))

    if not ok:
        verdict = "one or more checks FAILED (see above)"
    elif stale:
        verdict = ("working, but " + str(len(stale)) + " stale connection string"
                   + ("s" if len(stale) > 1 else "") + " should be deleted before "
                   "something picks one up")
    else:
        verdict = "all checks passed"
    print("\n" + verdict)
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="casebroker", description=__doc__.splitlines()[0])
    ap.add_argument("--version", action="version", version=f"casebroker {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    tok = sub.add_parser("token", help="generate or inspect tokens").add_subparsers(
        dest="subcmd", required=True)

    n = tok.add_parser("new", help="generate a token")
    n.add_argument("--scope", choices=("write", "read"), default="write",
                   help="token scope for setup hints (default: write)")
    n.add_argument("--count", type=int, default=1)
    n.add_argument("--quiet", action="store_true", help="token only, no hint")
    n.set_defaults(func=cmd_new)

    c = tok.add_parser("check", help="check token permissions")
    c.add_argument("--broker", required=True)
    c.add_argument("--token", default=None,
                   help="the token; '-' reads stdin; omitted reads the environment")
    c.add_argument("--expect", choices=("write", "read", "none"), default=None,
                   help="fail if scope differs (for CI)")
    c.set_defaults(func=cmd_check)

    fl = sub.add_parser("fleet", help="report squeue counts to the broker (run on a login node)")
    fl.add_argument("--broker", required=True)
    fl.add_argument("--cluster", required=True, help="name shown on the dashboard, e.g. Phoenix")
    fl.add_argument("--token", default=None, help="write token; '-' reads stdin; omitted reads the environment")
    fl.add_argument("--user", default=None, help="squeue -u (default: $USER)")
    fl.add_argument("--name", default=None, help="only count jobs with this --job-name")
    fl.add_argument("--detail", default=None, help="note below counts, e.g. QOS")
    fl.set_defaults(func=cmd_fleet)

    h = sub.add_parser("health", help="show broker version and authentication")
    h.add_argument("--broker", required=True)
    h.set_defaults(func=cmd_health)

    d = sub.add_parser("doctor", help="diagnose database, broker and token issues")
    d.add_argument("--broker", default=None, help="the service to check (optional)")
    d.add_argument("--token", default=None,
                   help="the token; '-' reads stdin; omitted reads the environment")
    d.add_argument("--dsn", default=None,
                   help="additional connection string to test")
    d.set_defaults(func=cmd_doctor)

    ac = sub.add_parser("account", help="manage dashboard accounts").add_subparsers(
        dest="subcmd", required=True)

    def _account_common(p, *, role_default=None):
        p.add_argument("--db", default=None,
                       help="database path or DSN (default: $CASEBROKER_DB)")
        p.add_argument("--username", required=True)
        if role_default is not None:
            p.add_argument("--role", choices=db_roles(), default=role_default)
        return p

    acn = _account_common(ac.add_parser(
        "create", help="create an account"),
        role_default="admin")
    acn.add_argument("--password-stdin", action="store_true",
                     help="read the password from stdin instead of prompting")
    acn.set_defaults(func=cmd_account_create)

    acl = ac.add_parser("list", help="list accounts and last login")
    acl.add_argument("--db", default=None)
    acl.set_defaults(func=cmd_account_list)

    acp = _account_common(ac.add_parser(
        "passwd", help="reset a password without the old one"))
    acp.add_argument("--password-stdin", action="store_true")
    acp.set_defaults(func=cmd_account_passwd)

    acr = _account_common(ac.add_parser("role", help="promote or demote an account"),
                          role_default=None)
    acr.add_argument("--role", choices=db_roles(), required=True)
    acr.set_defaults(func=cmd_account_role)

    acd = _account_common(ac.add_parser("delete", help="remove an account and its sessions"))
    acd.set_defaults(func=cmd_account_delete)

    rl = sub.add_parser("release", help="register, target, promote or roll back builds").add_subparsers(
        dest="subcmd", required=True)

    def _release_admin(p):
        p.add_argument("--broker", required=True)
        p.add_argument("--username", default=None, help="broker admin (default: prompt)")
        p.add_argument("--password-stdin", action="store_true",
                       help="read password from stdin")
        return p

    rr = _release_admin(rl.add_parser(
        "register", help="register builds from release.json ([{build, platform, file, sha256}])"))
    rr.add_argument("file", help="release.json; '-' reads stdin")
    rr.add_argument("--notes", default=None, help="dashboard build note")
    rr.add_argument("--upload", default=None, metavar="DIR",
                    help="upload build files from DIR for nodes to download from the broker")
    rr.set_defaults(func=cmd_release_register)

    rt = _release_admin(rl.add_parser("target", help="point the fleet at a build ('none' clears it)"))
    rt.add_argument("build")
    rt.add_argument("--apply", choices=("case", "direction", "now"), default=None,
                    help="switch after the current case, direction, or immediately")
    rt.add_argument("--force", action="store_true",
                    help="allow missing platform files; affected workers stay behind")
    rt.set_defaults(func=cmd_release_target)

    rp = _release_admin(rl.add_parser("promote", help="promote a canary build to fleet target"))
    rp.add_argument("worker_id")
    rp.set_defaults(func=cmd_release_promote)

    rb = _release_admin(rl.add_parser("rollback", help="restore the previous target"))
    rb.add_argument("--block", action="store_true",
                    help="block the current target (kill switch)")
    rb.set_defaults(func=cmd_release_rollback)

    cu = sub.add_parser("custody", help="check stored archives, meshes, directions and fields; exit 1 if incomplete")
    cu.add_argument("--broker", required=True)
    cu.add_argument("--username", default=None, help="log in as this account (any role); else a read token")
    cu.add_argument("--password-stdin", action="store_true", help="read the password from stdin")
    cu.add_argument("--token", default=None, help="read token; '-' reads stdin; omitted reads the environment")
    cu.add_argument("--under", default=None, metavar="PATH",
                    help="filter result paths, e.g. /storage/ice1")
    cu.add_argument("--older-than-hours", type=float, default=0,
                    help="exclude recent completions (may still be uploading)")
    cu.set_defaults(func=cmd_custody)

    ro = _release_admin(sub.add_parser(
        "reopen", help="requeue quarantined cases and refund attempts (admin; dry run unless --apply)"))
    ro.add_argument("--error-contains", default=None, help="filter by last error text")
    ro.add_argument("--case-id", action="append", default=None, help="a case by id (repeatable)")
    ro.add_argument("--limit", type=int, default=50, help="cases per batch (the broker's cap)")
    ro.add_argument("--apply", action="store_true", help="reopen matches (default: preview)")
    ro.set_defaults(func=cmd_reopen)

    pt = sub.add_parser("parts", help="manage uploaded meshes and directions").add_subparsers(
        dest="parts_cmd", required=True)
    pr = _release_admin(pt.add_parser(
        "reset", help="reset uploaded parts to remesh (only if the mesh holder is permanently lost)"))
    pr.add_argument("case_id")
    pr.set_defaults(func=cmd_parts_reset)

    fd = sub.add_parser("fields", help="manage stored pedestrian fields").add_subparsers(
        dest="fields_cmd", required=True)
    fr = _release_admin(fd.add_parser(
        "reprobe", help="replace stored fields with re-probed ones (admin; dry run unless --apply)"))
    fr.add_argument("paths", nargs="+", metavar="PATH",
                    help=".umag files, or folders searched for them; each goes to the case and "
                         "direction its header names")
    fr.add_argument("--apply", action="store_true",
                    help="replace the fields (default: the broker checks each and says what it would replace)")
    fr.set_defaults(func=cmd_fields_reprobe)

    rls = rl.add_parser("list", help="list builds, target and fleet status")
    rls.add_argument("--broker", required=True)
    rls.add_argument("--token", default=None,
                     help="read token; '-' reads stdin; omitted reads the environment")
    rls.set_defaults(func=cmd_release_list)

    rp_ = sub.add_parser("repro", help="reproduce a production case locally with a temporary broker")
    rp_.add_argument("case_id")
    rp_.add_argument("--e3d", required=True, help="node executable (E3D.exe / E3D)")
    rp_.add_argument("--broker", default=os.environ.get("CASEBROKER_URL", "https://casebroker.eddy3d.com"),
                     help="where the case lives (default: $CASEBROKER_URL, else production)")
    rp_.add_argument("--token", default=os.environ.get("CASEBROKER_TOKEN"),
                     help="token for --broker ('-' reads stdin; default $CASEBROKER_TOKEN)")
    rp_.add_argument("--root", default="repro", help="scratch root; each run gets a fresh subfolder")
    rp_.add_argument("--cpus", type=int, default=max(1, (os.cpu_count() or 2) // 4),
                     help="MPI ranks (default: ¼ of cores, reserving capacity for live nodes)")
    rp_.add_argument("--engine", default="auto", help="auto | docker | wsl | bluecfd; match the failing worker")
    rp_.add_argument("--port", type=int, default=8799)
    rp_.add_argument("--case-timeout", type=int, default=3 * 3600,
                     help="timeout in seconds (default: 3 h; for reproduction, not a full solve)")
    rp_.set_defaults(func=cmd_repro)

    ex = sub.add_parser("export", help="export Parquet tables, Zarr fields and a dataset card (requires export extra)")
    ex.add_argument("--broker", default=os.environ.get("CASEBROKER_URL"),
                    help="the broker to read (default: $CASEBROKER_URL)")
    ex.add_argument("--token", default=os.environ.get("CASEBROKER_TOKEN"),
                    help="a read token is enough ('-' reads stdin; default $CASEBROKER_TOKEN, "
                         "else $CASEBROKER_READ_TOKENS)")
    ex.add_argument("--out", required=True,
                    help="output folder; repeat runs fetch changes only")
    ex.add_argument("--recipe", action="append", help="only this recipe (repeatable: any of them)")
    ex.add_argument("--split", action="append", help="only this split (repeatable: any of them)")
    ex.add_argument("--label", action="append",
                    help="filter by key:value or key (repeatable; match all)")
    ex.add_argument("--state", default="done", help="only cases in this state; 'all' for any (default: done)")
    ex.add_argument("--height-m", type=float, default=1.75,
                    help="exact field height in metres (default: 1.75)")
    ex.add_argument("--limit", type=int, default=None, help="first N cases by case_id")
    ex.add_argument("--workers", type=int, default=4, help="parallel downloads (default: 4)")
    ex.add_argument("--no-fields", action="store_true",
                    help="tables only; leave fields.zarr unchanged")
    ex.set_defaults(func=cmd_export)

    tr = sub.add_parser("triage", help="scan study logs for known failures")
    tr.add_argument("study", help="the study directory (holds mesh*/ and case_*/)")
    tr.add_argument("--node-log", default=None,
                    help="node log (repro: node.log); includes failures absent from study logs")
    tr.set_defaults(func=cmd_triage)

    ar = sub.add_parser("archives", help="classify archives: complete, waiting for parts, or partial after a node stop")
    ar.add_argument("done", help="archive folder (e.g. E:/wind/done)")
    ar.add_argument("--state", choices=["complete", "waiting", "partial", "corrupt"],
                    help="only cases in this state")
    ar.add_argument("--verify", action="store_true",
                    help="hash every part against the manifest (reads every byte)")
    ar.add_argument("--json", action="store_true", help="one JSON document instead of lines")
    ar.set_defaults(func=cmd_archives)

    idb = sub.add_parser("init-db", help="create or update the schema without starting the service")
    idb.add_argument("--db", default=None,
                     help="database path or DSN (default: $CASEBROKER_DB)")
    idb.set_defaults(func=cmd_initdb)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

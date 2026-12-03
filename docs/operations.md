# Operating the broker

First run, accounts, tokens, storage, releases and deployment.

## First run: from nothing to a working broker

Three things have to exist before a worker can lease a case: a database, an
admin account, and a credential for each machine. Only the middle one needs a
decision from you.

**1. The database creates itself.** Point `CASEBROKER_DB` at a Postgres DSN (or
leave it at a SQLite path for a laptop) and start the service. Every table and
index is created on the first connection, and a database from an earlier release
is brought forward at the same moment — see
[The schema creates itself](#the-schema-creates-itself) below. There is no
migration command to run and no SQL to paste. To do it without starting the
service — to prove a new database and its credentials work before a deploy
depends on them:

```bash
uv run casebroker init-db --db "$CASEBROKER_DB"
```

**2. Create the first admin.** Open the broker's URL in a browser. With no
account yet, the panel offers **Set up this broker** rather than a login: pick a
username and a password of at least 12 characters, and the account you create
becomes the admin. That form then closes permanently — a second caller gets
`409`, not another admin.

Headless, or recovering a deployment nobody can log into (name the database
with `--db` or `CASEBROKER_DB`; a `.env` file is not searched):

```bash
uv run casebroker account create --username ada --role admin
```

It prompts for the password (twice, never as a command-line flag, which would
land it in shell history and `ps`). It talks to the database directly, so it
works when the service is down.

> **Who is allowed to claim that first account.** `POST /v1/auth/setup` cannot
> require a login — there is nobody to log in as yet — so it instead asks
> whether this deployment already holds a credential that identifies its
> operator, and demands one if so:
>
> | The deployment has | Setup requires |
> | --- | --- |
> | `CASEBROKER_SETUP_TOKEN` | that token |
> | `CASEBROKER_WRITE_TOKENS` (the shape production was already in) | one of those write tokens |
> | only `CASEBROKER_READ_TOKENS` | refused (`403`) until `CASEBROKER_SETUP_TOKEN` is set |
> | none of them — a laptop, or a host behind a firewall | nothing; it is open |
>
> Present it as `Authorization: Bearer <value>` or as `setup_token` in the body;
> the dashboard shows a field for it whenever `GET /v1/auth/state` reports
> `setup_token_required`. A **read** token is deliberately not accepted: a
> credential that cannot change the campaign must not create the account that
> can. Generate a setup token with `casebroker token new --quiet`.
>
> Set `CASEBROKER_SETUP_TOKEN` before a broker with no tokens at all becomes
> reachable, or the first stranger to find the form becomes its permanent admin.

**3. Pair each machine.** A simulation node is `E3D.exe` and nothing else, and it
joins with nothing secret typed on it:

```bash
E3D setup-sim-node https://broker.example.org
```

It shows a short code and opens the broker. Signed in as an admin, check the
code matches under **Settings ▸ Machines** (the printed `/?pair=CODE` link opens
straight to it) and approve. The node generates its own credential and only its
SHA-256 ever reaches the broker ([protocol](protocol.md)). `--no-browser` on a
login node; `--name <cluster>` for a cluster (`ice`, `phoenix`), whose jobs then
lease as `<cluster>-<job>`. Then `E3D node` runs it, under the supervisor that
lets it update itself ([releases](releases.md)).

The credential lands in `%LOCALAPPDATA%\Eddy3D\node\credential.json` on
Windows and `~/.local/share/Eddy3D/node/` on Linux (`EDDY3D_NODE_DIR` overrides
it, for clusters whose systems share one home).

**Machines** ▸ *Issue token* is for everything that is not a node: a script or a
CI step acting under a name. The token is shown **once** — only its hash is
stored. (`casebroker worker setup`, which wrote such a token into a Python
worker's `machine.env`, went with that worker.)

Either way, revoking one machine is a button, takes effect on its next request,
and leaves every other machine running. **A machine's credential may only lease
as its own worker id, or one under it**: the broker refuses `403` otherwise, so
the Machines list and the workers table cannot drift apart.

"Under it" is what makes one credential per **cluster** possible. The sbatch
scripts run every SLURM task as `phoenix-<job>-<task>` — ids the scheduler
hands out, so a credential per task is impossible — and a credential named
`phoenix` covers all of them. Issue one per cluster from **Machines**, named
after the cluster, and export it as `CASEBROKER_TOKEN` in the job's
environment where the shared token used to go; revoking it stops that cluster
and nothing else. A worker whose credential is refused exits with code `2`
rather than retrying, so a wrong token costs seconds of allocation, not the
wall clock.

Then confirm from outside:

```bash
uv run casebroker health --broker https://broker.example.org
# auth: accounts   <- not OPEN. If it says OPEN, step 2 has not happened.
```

## Accounts

Three roles, and the differences are real rather than cosmetic:

| Role | Can |
| --- | --- |
| `admin` | everything: run the campaign, **purge** it, create and delete accounts, change roles, issue and revoke machine credentials |
| `operator` | **run** the campaign and the fleet, like a GitHub *Maintain* role — add cases, lease, heartbeat, complete, fail, release, report fleet; confirm devices, issue machine credentials, make read-only links, point the fleet or a canary at a registered build, drain a node — and read all of it. Nothing destructive: `403` from `DELETE /v1/cases`, revoking a credential or a link, registering, removing or blocking a build (kill switch), the release policy, switching nodes `now`, and every `/v1/users` route **except changing their own password** |
| `viewer` | read the campaign — status, case list, one case. `403` from every mutating endpoint, and the same `/v1/users` rule |

**`operator` is the one most accounts should have.** Until it existed `admin`
was the only role that could write, so "let this person run the campaign" and
"let this person delete every account including yours" were the same grant —
which is how deployments end up with everyone an admin. An operator does the
daily work, adds what the fleet needs, and removes nothing.

Two things stay with `admin` on purpose. **Purging** (`DELETE /v1/cases`) takes
the cases, their events and their footprints, and is the one campaign operation
with nothing behind it, so a machine credential cannot do it either: an operator
can issue one, and would otherwise be an admin with extra steps. **Revoking** a
machine credential or a read-only link also stays with `admin`; an operator adds
what the fleet needs and removes nothing.

`viewer` is what "let someone watch the campaign" should have meant all along:
a read-only *env token* did the same job with a shared secret that nobody could
attribute to a person or revoke individually.

```bash
uv run casebroker account list                                    # who exists, and last login
uv run casebroker account create --username bob --role operator
uv run casebroker account passwd --username ada                   # forgot it -- no old password needed
uv run casebroker account role   --username bob --role admin
uv run casebroker account delete --username bob
```

The same operations exist over HTTP for an admin session: `GET`/`POST /v1/users`,
`POST /v1/users/{username}/role`, `POST /v1/users/{username}/password`,
`DELETE /v1/users/{username}` — and in the dashboard under **Settings ▸ Users**,
which is the route that does not need shell access to a box holding the DSN.
`POST /v1/users` defaults to `viewer`, so a role is something you ask for rather
than something you get by omission.

Changing a password **revokes every session that account holds**. That is the
point rather than a side effect: the reason to change one in a hurry is that
someone else may have it, and a fortnight-long session left alive would make the
change cosmetic. Changing your *own* requires the current one — a session cookie
lifted from a logged-in laptop should not be enough to lock the owner out — and
the endpoint re-issues yours, so you stay signed in where you did it.

An **environment write token** (`CASEBROKER_WRITE_TOKENS`) can still purge:
only whoever deploys the broker holds one. A **machine credential** cannot
(`403`), and neither can an operator session. Nodes never purge.

**You cannot delete or demote the last admin.** There is no password-reset email
and no recovery endpoint, so that operation would leave the deployment
permanently unmanageable with the database the only way back in. Both the API
and the CLI refuse it.

Failed logins are throttled per account and source address (10 in 5 minutes).
The counter lives in the process, so it resets on a redeploy: it exists to make
online guessing impractical against a handful of lab accounts, not to survive a
distributed attack. scrypt already makes each attempt cost about 100 ms.

## Tokens

Accounts cover humans. Machines cannot type a password, so they carry a token —
and there are two kinds, one of which is the older model.

**Per-machine tokens** are the current one: issued from the dashboard, stored
hashed, one row per box. They carry the machine's name, so the dashboard can say
which box last used a credential and when, and revoking one is a row update that
takes effect on the next request rather than an environment-variable edit plus a
redeploy.

**Shared environment tokens** predate accounts and still work — the live fleet
runs on one, and an auth change that strands workers mid-lease is worse than a
transitional period with both. Two buckets, **named for what they grant** rather
than for what they are:

| Variable | Grants | Carried by |
| --- | --- | --- |
| `CASEBROKER_WRITE_TOKENS` | read **and** write — lease, heartbeat, complete, fail, release, add cases | workers, and `site_sampler.py publish` |
| `CASEBROKER_READ_TOKENS` | read only — 401 from every mutating endpoint | a shared secret you hand out — see below for the better way |

To show someone the dashboard, an admin makes a **share link** in the browser (Settings ▸ Sharing, or the share
button in the header) instead: it names the person, expires, and is revoked with a click, none of which a
token in this environment can do without a redeploy. See [dashboard.md](dashboard.md#sharing-a-read-only-view).

A write token also reads, so you never need both to operate. Each is a
comma-separated list, which is how you **rotate without stranding a worker
mid-lease**: add the new token, move the workers over, then drop the old one.

```bash
uv run casebroker token new                       # generate one, with a hint on where to put it
uv run casebroker token check --broker URL --token T   # what can this token actually do?
uv run casebroker health  --broker URL            # version + auth posture of a deployment
```

`token check` exits non-zero when `--expect` disagrees with the answer, so it
works as a deploy gate, and it now names *which kind* of credential answered — a
per-machine token, a session, or a shared env token. `health` exits non-zero
when auth is OFF, and reports one of three postures:

| `auth` | Means |
| --- | --- |
| `token` | one or more shared env tokens are configured |
| `accounts` | no env tokens, but an account exists — the from-scratch path |
| `OPEN` | neither. Every caller has full access. A laptop smoke test only |

`accounts` used to be reported as `OPEN`, because both `/healthz` and
`/v1/whoami` judged the posture from the env token buckets alone and never asked
whether an account existed. A broker secured entirely by accounts therefore
reported that it had no auth at all, `whoami` returned `scope: write` for any
string whatsoever, and both documented deploy gates said the opposite of the
truth — which also aborted the per-machine worker bootstrap, since
`setup_windows.ps1` (retired with the Python worker) ran `token check --expect write`.

`GET /v1/whoami` is what those calls use, and it is deliberately unauthenticated
and always `200`: it answers *about* a credential rather than gating on one, and
returning `{"scope": "none"}` instead of `401` is what makes "this token is wrong"
distinguishable from "the broker is unreachable". Previously the only way to
discover a token's capability was to attempt a write against production and see
whether it failed.

The older names — `CASEBROKER_TOKENS` and `CASEBROKER_READONLY_TOKENS` — still
work. Setting a variable *and* its deprecated twin to **different** values is
refused at startup rather than resolved by precedence: the quiet failure there is
a token you believe you revoked continuing to work.

## Storage: Postgres in production, SQLite for tests

`CASEBROKER_DB` decides the engine purely by its shape — a file path opens
SQLite, a `postgres://` or `postgresql://` DSN opens Postgres — and nothing
above `db.py` needs to know which one it got:

```bash
CASEBROKER_DB=campaign.sqlite                       # local dev and the test suite
CASEBROKER_DB=postgresql://admin:<pw>@postgres:5432/casebroker?sslmode=disable   # deploy/self-hosted
```

**The live campaign runs on Postgres**, self-hosted beside the broker since
2026-10-06 ([deploy/self-hosted](../deploy/self-hosted/README.md); Supabase
before that). On Postgres the broker holds `CASEBROKER_PG_POOL` connections
(default 4), so that many database calls run at once. SQLite is not a smaller
production option, it is the *test* engine: it needs no network and no
credentials, which is why the tests that exercise lease semantics run in
milliseconds with zero external dependencies. A managed database survives a
service restart or redeploy where a container's filesystem does not, and with
state external the service itself is **stateless and disk-free** — the cheapest
compute tier is enough.

**On Supabase (the campaign's database until 2026-10-06) there are two ports, and
the difference matters.** `6543` is the *transaction* pooler and is what it was
deployed against; `5432` is a direct
connection. Transaction pooling is exactly the mode that breaks server-side
prepared statements — see the pooler note below, which is already handled.

### The schema creates itself

`db.connect()` applies the whole schema on every connection, so a brand-new
database is ready the moment the service first reaches it, and one from an
earlier release is brought forward at the same time. Nothing needs running by
hand; `casebroker init-db` exists only to do it *without* starting the service.

Every `CREATE TABLE` is `IF NOT EXISTS`, which upgrades cleanly whenever a
release **adds a table** — which, until recently, was the only kind of schema
change this repo had ever made. Adding a **column** was a different story: the
`IF NOT EXISTS` no-ops on a table that already exists without comparing columns,
so the column never appeared and the first index over it failed at connection
time with `no such column: priority` — which reads like a corrupt database
rather than one release behind. So the schema is now applied in three passes:
create the tables, `ALTER TABLE ... ADD COLUMN` whatever the database is
missing, and only then build the indexes, since an index is very often the thing
that references the new column.

Two limits worth knowing:

- It only ever **adds**. A column the database has and the schema no longer does
  is left alone — dropping it would destroy data to satisfy a code version that
  may itself be about to be rolled back.
- A column declared `NOT NULL` with no `DEFAULT` (or `UNIQUE`, or `PRIMARY KEY`)
  cannot be bolted onto a table that already exists, on any engine. Startup
  refuses with a message naming the column and why, rather than failing later
  and obscurely. If you are adding a column that existing rows must have, give
  it a `DEFAULT`.

`casebroker doctor` reports the schema version and checks the identity tables
(`users`, `sessions`, `worker_tokens`) alongside the campaign ones. It used to
count only the five campaign tables, which meant it reported "schema present"
against a database with no auth layer at all.

The image ships **no default `CASEBROKER_DB`** on purpose. It used to default to
`/data/campaign.sqlite` with a `VOLUME`, which is right on a VM and was wrong on
Render (the host until 2026-10-06), where there is no persistent disk: the campaign was written to a
filesystem discarded on every deploy, and nothing said so — the service came
back up healthy and simply empty. `app.py` now prints a startup warning whenever
`CASEBROKER_DB` resolves to SQLite.

The two engines share every function name and diverge only where it would be
actively wrong to pretend they could not: **claiming work under concurrency**.
SQLite's `BEGIN IMMEDIATE` takes a whole-database lock; Postgres uses
`SELECT ... FOR UPDATE SKIP LOCKED`, a per-row lock that lets independent
connections claim different rows without blocking each other. `test_db_postgres.py`
verifies this against a real Postgres instance — set `CASEBROKER_TEST_PG_DSN` to
run it; it is skipped otherwise. It also isolates the exact locking clause with
two hand-driven transactions (bypassing `db.py`'s in-process lock entirely,
which a naive many-threads-in-one-process test cannot do — see that file's
docstrings for why the first attempt at this test could not have caught a
regression no matter how many threads it used).

**If you point `CASEBROKER_DB` at a connection POOLER** (Supabase, PgBouncer,
RDS Proxy) **in transaction-pooling mode**: `_connect_postgres` already passes
`prepare_threshold=None` to disable psycopg's automatic server-side prepared
statements. Without it, a transactional pooler can route consecutive
transactions to different backend connections, and a prepared-statement name
collides across sessions — measured as `DuplicatePreparedStatement` errors
starting on roughly the sixth call to the same query text.

## Versioning

[Semantic versioning](https://semver.org), declared **once** in
`pyproject.toml`. What the components mean for this service specifically:

- **MAJOR** — a breaking change to the worker-facing protocol in the table
  above. Workers are long-lived and deployed across machines nobody is going to
  restart in a hurry (a Phoenix `embers` pool can be mid-lease for an hour), so
  a broker that stops speaking the old protocol strands them.
- **MINOR** — a backwards-compatible addition: a new endpoint, a new optional
  field, a new dashboard feature.
- **PATCH** — a fix that changes no shape anybody can observe.

Nothing else in the tree hardcodes the number. `casebroker/__init__.py` reads it
back out of the installed distribution's metadata, and everything that reports a
version — the OpenAPI document, `/healthz`, the dashboard's header badge — goes
through `casebroker.__version__`. `tests/test_version.py` asserts they all agree
and **fails if a version literal is ever pasted into a source file again**, which
is how the three copies that used to exist got out of step in the first place.

**Every commit moves the version.** Not "should": a pre-commit hook moves
PATCH on any commit that does not move it itself, and CI refuses a push to
`main` whose commits did not, commit by commit, before anything deploys.
Install the hook once per clone:

```bash
git config core.hooksPath .githooks
```

From then on `git commit` runs `scripts/bump_version.py --auto`, which edits
the three files that have to agree — `pyproject.toml`, `uv.lock`, and a dated
`## [x.y.z]` heading in `CHANGELOG.md` with the `Unreleased` entries now
beneath it — and stages them into the commit being made. It stages the whole
file, so it refuses the commit while one of the three has unstaged edits: stage
or stash them first. A MINOR or MAJOR
change is bumped by hand in the same commit, and the hook leaves it alone:

```bash
python3 scripts/bump_version.py --level minor    # or --level major
```

`SKIP_VERSION_BUMP=1 git commit` leaves the number where it is; CI still
refuses that on `main`. `/healthz` and the header badge carry the deployed
commit beside the version (`CASEBROKER_COMMIT`, which CI bakes into the image), so a number can
always be matched to the code that is live. Unsure which level a change is?
`--suggest` reads the conventional-commit subjects and tells you what they
argue for:

```bash
python3 scripts/bump_version.py --suggest --since origin/main
```

That is a suggestion, not a verdict: **MAJOR** here means a break in the
worker-facing protocol, and whether a change strands a long-lived worker is a
judgement no commit prefix can make. Pass a higher `--level` whenever it is.

**Merging the bump is the release** — `.github/workflows/release.yml` sees the
version change on `main`, runs the suite, re-checks the `CHANGELOG.md` heading,
creates the tag and publishes the GitHub Release. Nothing else is needed.

> **Why CI enforces this rather than a bot doing it after the merge.** The
> version stalled twice. Four merges went by after `v0.2.0`; thirty-seven after
> `v0.3.0`, seven of them features — both times with every test green, because
> the tests compared the three *copies* of the number to each other and those
> agreed perfectly. The first repair automated the tagging and left the bump a
> step someone had to remember at the end of finished-feeling work, which is
> why it failed again immediately. A step nobody is compelled to take is not a
> process. It stalled a third time all the same, at `0.5.0` with a whole
> `Unreleased` section behind it, because the check ran on pull requests and
> this repo pushes straight to `main` — so the bump is now made by a hook at
> the one moment it cannot be skipped, and the check runs on every push.
>
> And the bump has to be *in* the change rather than a commit CI pushes
> afterwards: a commit pushed with `GITHUB_TOKEN` does not re-trigger
> workflows, so the deploy job would never run for it — the tag would say the
> new version while the deployed service still reported the old one, which is
> the exact disagreement this exists to end. The version, the code and the
> deployment land together or not at all.

Tagging by hand still works and is unchanged:

```bash
git tag -a v0.3.0 -m "v0.3.0" && git push origin v0.3.0
```

That path still **refuses to publish if the tag disagrees with
`pyproject.toml`**, so the tag cannot drift from the declared version any more
than the code can.

> **Why the merge cuts the tag rather than a human.** Between `v0.2.0` and
> `v0.3.0`, four pull requests merged, the version moved once, and nobody
> tagged it — so the README's version badge read `v0.2.0` while the running
> service's `/healthz` read `0.3.0`. Every version test passed throughout,
> because they all compare the three *copies* of the number to each other and
> those agreed perfectly. The missing check was never "do the copies match" but
> "did the release happen", and the reliable answer to that is not a step in a
> runbook. `tests/test_version.py` now also pins that the newest `CHANGELOG.md`
> release heading is the version the package declares.

`/healthz` reporting `version` is what makes a deploy checkable from outside:

```bash
curl -s https://casebroker.example.org/healthz | python3 -c "import json,sys; print(json.load(sys.stdin)['version'])"
```

## Deploying

Production is [deploy/self-hosted](../deploy/self-hosted/README.md): the broker
and Postgres in one compose project, the image pulled from GHCR, Watchtower
recreating the container when CI publishes a new one (AGENTS.md, "Deploying").
The root `Dockerfile` and `compose.yaml` serve any VM or a platform that builds
from a Dockerfile. Three things are **not** done for you and must be before
this faces the internet:

1. **Put it behind TLS.** The token is a bearer credential in a header; over
   plain HTTP it is readable by anything on the path. Terminate TLS at Caddy or
   nginx, or put it behind a proxy that terminates it (the live broker sits
   behind Cloudflare).
2. **Turn auth on**, by creating the admin account — step 2 of
   [First run](#first-run-from-nothing-to-a-working-broker). With no account
   *and* no env tokens, auth is off entirely: `GET /healthz` reports
   `"auth": "OPEN"` so it is visible rather than silent, but nothing stops it.
   If the host will be reachable before you get to it, set
   `CASEBROKER_SETUP_TOKEN` in the same breath, or the first stranger to find
   the setup form becomes your admin. Setting `CASEBROKER_WRITE_TOKENS` is
   still supported and still turns auth on, but a new deployment does not need
   it — and a new *machine* should get its own credential from **Machines**
   rather than a copy of a shared one.
3. **Point `CASEBROKER_DB` at Postgres.** A container's local filesystem does
   not survive a redeploy; a database does. With state external, the service needs no disk at all
   — the cheapest compute tier a platform offers is enough. If this is left
   unset, or set to a file path, the service starts anyway and logs a warning:
   it will look healthy right up until a redeploy silently empties it.

### Sizing the instance: the site-preview path is the memory floor

`GET /v1/cases/{id}/footprints` is the only endpoint that is expensive in
memory, and it sets the instance size for the whole service. Everything else the
broker does is a SQL query and some JSON.

Measured on a warmed process: **~55 MB at rest, ~280 MB once the preview path has
run once**, and flat from there across repeated queries. The step is DuckDB with
its `httpfs` and `spatial` extensions plus GDAL and PROJ becoming resident — it
is library code, not anything a query holds, so it does not come back and
lowering the ceilings below barely moves it. **Give the service at least 512 MB.**

Two things used to make that number unbounded, and both are fixed:

- **DuckDB sized itself from the host.** `memory_limit` and `threads` come from
  `/proc/meminfo`, which inside a container reports the machine, not the cgroup
  limit the platform actually kills at. It reported a 51.1 GiB limit and 12
  threads while running in a web instance a fraction of that size, so it never
  spilled — by its own accounting it had room to spare — and the platform
  OOM-killed the process instead. Both are now set explicitly
  (`CASEBROKER_DUCKDB_MEMORY`, `CASEBROKER_DUCKDB_THREADS`, and
  `CASEBROKER_GDAL_CACHE_MB` for GDAL's equivalent).
- **Every request leaked a connection.** A DuckDB connection holds its buffer
  pool until it is closed, and the handler used a bare `duckdb.connect()` that
  was never closed. That is what turned one heavy endpoint into a restart loop.
  `footprints._duck()` is now a context manager, and
  `tests/test_chm_tiles.py::test_duckdb_connection_is_bounded_and_closed` pins
  both halves.

If the service still restarts under memory pressure, in order: confirm the
instance is at least 512 MB; check `/v1/cases/{id}/footprints` is not being hit with `refresh=true`
by something in a loop; then lower `CASEBROKER_DUCKDB_MEMORY` — a query that no
longer fits spills to disk and gets slower, which is the failure you want.

Preview payloads are cached in the database per case, so the cost is paid once
per case and never on a dashboard refresh.

The GBA reader now runs in a short-lived child process, under the same preview
semaphore and DuckDB memory budget. Its native libraries are released on exit;
the resident figures above predate this isolation. A signal or a whole-read
timeout becomes an uncached building-layer error, with the exit reason in the
broker log, rather than restarting the service and losing its preview jobs.
The child is killed and reaped before the preview slot is released. Terrain
and canopy still run in the broker process.

If a preview remains `queued` while requests intermittently return 502, check
for repeated `Started server process` lines after `/footprints` returns 202.
That is a restart loop, not proof of a full queue. Inspect the container's exit
reason and OOM events before changing network timeouts. `scripts/preflight.sh`
now checks the complete polling path inside the image, on a disposable broker;
the image installs `uv.lock` so that its native dependencies match the suite.

**`/healthz` is intentionally unauthenticated** (so infrastructure health checks
work with no token) **and therefore must never return anything that could be a
credential.** This was not a hypothetical: an early version of this service
returned the connection string verbatim, which meant hitting `/healthz` against
a real deployment printed the live database password in plain text with no auth
required to trigger it. It was then fixed to mask the password
(`_redact_db_target` in `app.py`).

Masking the password turned out to be necessary but **not sufficient**. What
survives redaction still names the exact database instance — host, port, user
and database — which is reconnaissance handed out for free to anyone who can
reach the URL. So the endpoint now answers two different callers differently:

| field | anonymous, a share link, a viewer, a read token | a caller that may write |
| --- | --- | --- |
| `ok`, `version`, `auth`, `db_ok` | yes | yes |
| `db` (redacted DSN summary) | `null` | the summary |

`db_ok` is the part a health check actually needs — it still distinguishes
"service down" from "database down" with no credential. The `db` key stays
*present but null* rather than disappearing, so a client that reads it by name
does not break. If you ever add something else to this endpoint, ask not only
"could this be a credential?" but "does this help someone attack the thing it
describes?"

### Rotating the database password

On the self-hosted deployment the password is `POSTGRES_PASSWORD` in
`deploy/self-hosted/.env`, and the broker's DSN is built from it in the compose
file. In this order:

1. Change the role's password inside the database:
   `docker compose exec postgres psql -U admin -d casebroker -c "ALTER ROLE admin PASSWORD '<new>'"`.
2. Put the new value in `.env` (`POSTGRES_PASSWORD`, and
   `POSTGRES_PASSWORD_URLENCODED` if it has characters a URL must escape), then
   `docker compose up -d broker`: the restart is what the new credential needs.
3. **Your workstation** — whichever file you keep a DSN in. `casebroker doctor`
   finds every copy on the box and tells you which ones still authenticate, so
   run it rather than trying to remember.

No CI secret holds it any more: the tier that ran the Postgres suite against the
production database retired with Supabase (CI runs it against a throwaway
container instead).

Then confirm, in this order:

```bash
casebroker doctor                       # every local copy, and whether it works
curl -s https://casebroker.eddy3d.com/healthz   # db_ok must be true
casebroker health --broker https://casebroker.eddy3d.com
```

Workers do **not** hold the database credential — they talk to the broker over
HTTP with a worker token — so the fleet needs no attention beyond surviving the
broker's restart, which it does. A heartbeat that cannot reach the broker logs a
warning and tries again on the next tick, and the 15-minute lease TTL is far
longer than a redeploy. The one call that used to be at risk was `/v1/complete`
— the case solved, the archive written, and only the broker not yet told — so
it now retries across about four minutes rather than the ~30 s the other calls
use. A definitive `409` is still never retried.

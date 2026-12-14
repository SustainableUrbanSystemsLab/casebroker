# Broker on the self-hosted server

Postgres and the broker run as one Docker Compose project on the server
(`compose.yaml` here). A push to `main` deploys itself:

```
push main ─► CI: tests, image smoke test ─► publish-image: ghcr.io/…/casebroker:latest + :sha-<sha>
                                                  │
server: Watchtower (polls every 10 min, label-enabled) ─► pulls :latest, recreates `casebroker`
                                                  │
nothing checks that the new image went live: `curl https://<broker-host>/healthz`, `commit` must be this push
```

Traffic: `<broker-host>` ─► Cloudflare (proxied) ─► the host reverse
proxy :443 ─► `127.0.0.1:8010` ─► broker ─► `postgres:5432`.

## One-time setup

1. **GHCR package public.** After the first `publish-image` run: GitHub ▸ org
   ▸ Packages ▸ `casebroker` ▸ Package settings ▸ Change visibility ▸ Public.
   The repo is public already; this only spares the server a registry login.
2. **Project folder.** `/srv/docker/casebroker/` with `compose.yaml` and a
   filled-in `.env` (from `.env.example`).
3. **Replace the standalone `postgres` project.** It uses the same data
   directory and the same container name. `docker compose down` in the old `postgres` project (the project only — the data in
   `/srv/docker/postgres/data` stays). **Never run both**: two servers on
   one data directory corrupt it.
4. **Create the project.** `docker compose up -d` in the project folder.
5. **Reverse proxy.** Create a rule: source HTTPS `<broker-host>` :443, destination HTTP
   `localhost` :8010. Custom headers: add `X-Forwarded-Proto` = `https`
   (the broker sets the session cookie's Secure flag from it). Leave the
   request headers otherwise untouched: the broker keys its login, share-link
   and pairing throttles on Cloudflare's `CF-Connecting-IP` when the socket
   peer is a private address, because from inside the container every caller
   on the internet arrives from the docker bridge -- without that header one
   bucket holds the whole world, and 25 bad logins from anywhere lock every
   human out.
6. **DNS.** Cloudflare ▸ your zone ▸ a proxied record for the broker host,
   the same as the server's other proxied hostnames.
7. **Check a deploy by hand.** No CI job watches the server. About ten minutes
   after a push, `curl https://<broker-host>/healthz` must show that push's
   sha in `commit`.

## The part store: the cases themselves

Nodes can upload every part of a case to the broker (docs/protocol.md, "Parts the
broker holds"), which keeps them in `/srv/casebroker-parts`, one file per part,
named by its sha256. One-time setup:

1. **Create the folder** `casebroker-parts`: no recycle bin
   (parts are replaced, not edited), and only `admin` with read/write. Not inside the
   `docker` share, whose permissions let every share user write.
2. Rebuild the `casebroker` project; `/v1/storage` then shows `parts_store`.
3. Add the folder to **backups**. Every file is written once and never changed,
   so an incremental backup copies each part exactly once.

**Capacity, measured 2026-10-06.** A case is ~8.5 GB of parts: the mesh ~185 MB, each
of 32 directions ~260 MB. 5,000 cases are ~42 TB; this volume had a few TB free. The
compose file sets no size cap (`CASEBROKER_PARTS_MAX_GB` adds one) and keeps 100 GB of
the volume free whatever happens. Past that a node is told 507,
keeps the part in its own done folder and asks again an hour later: nothing is lost
while that machine keeps its disk, but the broker is the only copy that leaves a node
(Syncthing was retired on 2026-10-06), so a full store means parts that exist on one
machine only. The levers:

- `CASEBROKER_PARTS_KEEP=mesh,archive` keeps every case's mesh and archive (~1 TB for
  the campaign) and leaves the directions on the nodes' disks: what continuing a case
  needs is the mesh, and the fields are in the database.
- More disk.
- Smaller parts: what fills a direction is worth measuring before buying disks --
  `scripts/part_sizes.py` on a done folder says, per file type, where the 260 MB goes.

**Moving the store to another disk** (e.g. a USB drive). Parts are write-once files named
by their hash and the database holds no paths, so a copy of the folder is the whole move:

1. Format the drive ext4 or Btrfs in DSM (not exFAT/NTFS: they drop owners and modes),
   and create `casebroker-parts` on it, `admin` read/write only.
2. Copy while the broker runs; it only adds files:
   `sudo rsync -a --info=progress2 /srv/casebroker-parts/ /volumeUSB1/usbshare/casebroker-parts/`
3. `docker compose stop broker`, run the same rsync again (the delta, `incoming/` included),
   set `CASEBROKER_PARTS_HOST_DIR` and the new `CASEBROKER_PARTS_MAX_GB` in `.env`, then
   `docker compose up -d broker`. Nodes see errors while it is stopped and retry.
4. `/v1/storage` shows the same object count and the new free space; then point the
   backup task at the new folder, and delete the old one only after that.

The bind mount is `create_host_path: false`: with the drive unmounted the broker does not
start, instead of writing parts onto the system partition.
## Speed: what the app does, and the Cloudflare settings around it

Measured 2026-10-06: the app answers in ~2 ms and the host's TLS handshake costs ~67 ms;
everything else was transfer. The app now serves the dashboard as a ~44 KB shell
plus content-named `/assets/dashboard.<sha>.{js,css}` (`immutable`, one year),
gzips HTML and JSON itself, and answers `If-None-Match` and `If-Modified-Since`
with 304. What is left is configuration, in the broker's DNS zone:

- **Caching ▸ Configuration ▸ Browser Cache TTL: Respect Existing Headers.** The
  assets say a year, the shell says `no-cache`, the API says nothing.
- **Caching ▸ Tiered Cache ▸ Smart Tiered Caching: on** (free). One upper tier
  fetches from the server, so an asset crosses to the origin once, not once per edge.
- **Speed ▸ Optimization: HTTP/3 and 0-RTT on**; **Rocket Loader off** (it rewrites
  the dashboard's script tags).
- **Never "Cache Everything"** for this hostname: `/v1/*` answers depend on who is
  asking. JSON is not cached by default, which is what keeps it safe.
- Optional, paid: **Argo Smart Routing** shortens the long origin
  leg for the uncacheable API calls.
- On the server: an **ECDSA** certificate (`acme.sh --keylength ec-256`) makes the host's
  TLS handshake far cheaper on its CPU than the RSA 2048 one it has now.

## Moving the campaign off Supabase

Workers hold leases, so do this in a quiet window.

1. Stop the workers (or let them finish).
2. On the server, dump Supabase through its **session** pooler (port `5432`, not
   the `6543` transaction pooler) straight into the new database:
   ```bash
   sudo docker exec -i \
     -e SRC='postgresql://postgres.<ref>:<pw>@aws-0-<region>.pooler.supabase.com:5432/postgres' \
     postgres sh -c \
     'pg_dump --no-owner --no-acl -n public "$SRC" | psql -v ON_ERROR_STOP=1 -U admin -d casebroker'
   ```
   Restore into an EMPTY `casebroker` database: if the broker has already
   started once, it has created the schema, and the restore collides with it.
   Stop the `casebroker` container first and `DROP DATABASE casebroker;
   CREATE DATABASE casebroker;` if so. Then, still before the restore, run
   `DROP SCHEMA public;` inside `casebroker`: a dump taken with `-n public`
   contains its own `CREATE SCHEMA public`, which `ON_ERROR_STOP` would
   otherwise abort on.
3. Start the broker; `curl https://<broker-host>/healthz` must say
   `"ok": true`, and `casebroker doctor` should pass against it.
4. Point every node at the new URL (a node pairs with one broker: run
   `E3D setup-sim-node <new-url>` again, or keep the hostname). Accounts and per-machine tokens moved with the data; the shared
   `CASEBROKER_WRITE_TOKENS` moved via `.env`.
5. Keep Supabase for a week as the fallback, then retire it. (Done for
   Render on 2026-10-06: the service and its `deploy-smoke-test` CI job are
   gone, and no CI job checks the production deploy now: compare `commit` in
   `/healthz` by hand.)

## Roll back

Pin the image in `compose.yaml` to an earlier tag
(`ghcr.io/sustainableurbansystemslab/casebroker:sha-<sha>`) and rebuild the
project. Watchtower leaves a pinned tag alone unless that tag itself moves.

## Backups

The data directory is not safe to copy while Postgres runs. Do **not** enable
BTRFS snapshots or Copy-On-Write on the share holding Postgres's data directory:
live snapshots are not crash-consistent backups, and (measured 2026-12-04: 27
snapshots on `/docker` over RAID-5 under HyperBackup) COW write amplification
pushed single `COMMIT`s to 4.7 s on `WalSync` and even timed out Watchtower's
`docker start` (`context canceled`, leaving `casebroker` stranded in `Created`
state where neither `restart: unless-stopped` nor Watchtower recovers it). Use
a dedicated no-snapshot / NoCOW folder for Postgres data, and take a nightly
`pg_dump` instead. Put it in a script and call the script from cron: a `%` in a
crontab line is a newline, so `date +%F` breaks when pasted there.

```bash
#!/bin/sh
# One && chain: a failed dump leaves no .dump behind and prunes nothing.
d=/srv/docker/casebroker/backup
f="$d/casebroker_$(date +%F).dump"
docker exec postgres pg_dump -U admin -Fc casebroker > "$d/dump.tmp" \
  && mv "$d/dump.tmp" "$f" \
  && find "$d" -name '*.dump' -mtime +14 -delete
```

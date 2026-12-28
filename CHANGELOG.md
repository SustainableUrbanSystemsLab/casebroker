# Changelog

This project follows [Semantic Versioning](https://semver.org). The version is
declared **once**, in `pyproject.toml`; see "Versioning" in the README for what
each component means here and how to cut a release.

The format follows [Keep a Changelog](https://keepachangelog.com).

## [Unreleased]

## [0.49.76] - 2026-12-28

## [0.49.75] - 2026-12-28

### Changed

- **One small set of sizes across the dashboard.** Five text sizes instead of fifteen, two corner
  radii, six gaps, and two button heights: 28px in rows, toolbars and panel heads, 36px elsewhere.
  A test keeps new sizes on the scale. The settings tabs fit on one row again.
- **The fleet table repeats less.** The usual build and recipes are greyed, so a worker on another
  build stands out. A machine that cannot run cases gives its reason under *Needs attention* only,
  unless more than three are listed there as one line.

## [0.49.74] - 2026-12-28

### Added

- **The dashboard opens with what needs attention.** A list above the fleet names the machines that
  cannot run or take no cases, quarantined cases, a silent worker that still holds a case, workers
  the broker drained by itself, duplicated worker ids, expired leases, and builds that are blocked,
  failed or stuck, each with the button that leads to it. It is absent when there is nothing to do;
  an ended SLURM job and a rollout under way are not problems and are not listed.

### Changed

- **A quieter dashboard.** One headline ("3,214 of 5,000 cases done"), one bar and one line of counts
  replace seven cards that repeated each other. Fleet and Cases are plain tables: no boxes in boxes,
  no uppercase headings, colour only where something is wrong. Pending is grey, not amber, because
  waiting is not a warning; *leased* reads *in flight*. The worker table shows *Last seen* under
  *Status*. The header has words instead of icons. On a phone both tables stack instead of
  scrolling sideways.

## [0.49.73] - 2026-12-27

### Changed

- **A case gets up to 5 broken-engine refunds, not 3 (`ENGINE_REFUNDS_MAX`).** A container engine that
  cannot start or finish a container (exit codes 125–127) says nothing about the case, so it may meet
  five such nodes before a failure is charged to it.

## [0.49.72] - 2026-12-27

### Fixed

- **PACE Slurm node scripts isolate per-job scratch when `$TMPDIR` is unset.** Phoenix leaves
  `$TMPDIR` unset (`/tmp`), so jobs sharing a compute node collided on fixed `/tmp/xdg`,
  `/tmp/pstore` and `/tmp/e3d-work` paths and wiped live rootless-Podman overlay layers or
  single-file `.NET` bundles mid-run (`v2-0598510022892645`, `v2-0f2865f259969dc7`,
  `v2-06b900248a1b43ca`). Each job now allocates private `e3d-{bin,xdg,pstore,work}.$JOB_TAG.*`
  directories under `$SCRATCH_ROOT` and sweeps only finished `SLURM_JOB_ID`s verified absent from
  `squeue`.
- **Broker refunds container-runtime exit codes 125–127 (`_ENGINE_BROKEN`).** Older nodes reporting
  `Container command failed with exit code 12[567]` (such as rootless Podman losing overlay layers
  under `/tmp` cleanup, `v2-0f2865f259969dc7`) are refunded up to the 3-event broken-engine cap
  while solver signal exits (`>= 128`, e.g. `136` SIGFPE) still charge an attempt.

## [0.49.71] - 2026-12-26

### Changed

- **The thermal recipe is `surf-1008/rad6R0P2-fft-v3` and the MRT recipe `mrt-1008/rad6R0P2-solarcal-v2`.** Eddy3D traced the
  sky and the coarse sun it subtracts from it on different rays, so single hours carried about
  190 W/m² of sampling noise in a sensor's worst hour; it now uses the same rays (Eddy3D commit
  90c3db216). `scripts/admit_thermal.py` and `scripts/admit_mrt.py` post the new versions, and v2
  joins the withdrawn ones. Production held no case of either old version (docs/thermal.md, "Versions").

## [0.49.70] - 2026-12-25

### Added

- **The wind recipe `cyl-1008-tall/of12-v9` is known to the broker**: v9 with its lid 600 m above
  the site's highest ground, for sites whose terrain crosses v9's 600 m lid (Eddy3D-Dev/Eddy3D#1659).
  Site geometry previews such a case with the CHMv2 crowns its mesh has (`CHM_V2_RECIPES`).

## [0.49.69] - 2026-12-23

### Fixed

- **Reopening by error text searches the whole error.** `error_contains` read only the 500
  characters the event log keeps, so an error further in matched nothing: 16 cases that failed
  with "unresolvable CDI devices" had to be reopened by id (2026-12-23). The dashboard's search
  and the CLI use the same call.

## [0.49.68] - 2026-12-22

### Added

- **The fleet table shows a node's GPU** beside its cores and memory. A node that may solve on
  one sends its name with the lease (`gpu`); it steers nothing.

## [0.49.67] - 2026-12-13

## [0.49.66] - 2026-12-08

## [0.49.65] - 2026-12-08

## [0.49.64] - 2026-12-08

### Changed

- **The self-hosted compose file sets no part-store size cap.** `CASEBROKER_PARTS_MAX_GB` defaulted
  to 1500 and refused case parts (507) with 672 GB of the volume free; only
  `CASEBROKER_PARTS_RESERVE_GB` (100) stops uploads now. Setting the variable brings a cap back.
- **The dashboard's storage panel shows the part store beside the database.** It showed 7 GB
  for a broker holding 1.3 TB: the parts are files on disk, not rows. The panel is now titled
  "Storage" and gives the store's size, part count, free space and reserve.
  For an admin it also says how much the store holds that no case refers to any more (a
  re-solved direction, a replaced mesh) and in abandoned uploads: the dry run of
  `POST /v1/parts/sweep`.

## [0.49.63] - 2026-12-04

### Changed

- **Self-hosted Postgres tuning and larger broker DB pool (`deploy/self-hosted/compose.yaml`)**:
  configured `shared_buffers=1GB`, `synchronous_commit=off`, `wal_compression=on`,
  `max_wal_size=2GB`, `checkpoint_timeout=15min`, `checkpoint_completion_target=0.9`, and
  `CASEBROKER_PG_POOL=${CASEBROKER_PG_POOL:-10}` (from default 4) after measuring 4.7 s
  `IO/WalSync` commits, a 69.95% cache hit rate, and 7.9 s–15 s `/v1/status` stalls under
  spinning-disk BTRFS/RAID-5 backup load on 2026-12-04. Documented avoiding BTRFS snapshots/COW
  on Postgres's data directory in `deploy/self-hosted/README.md`.

## [0.49.62] - 2026-12-03

## [0.49.61] - 2026-12-02

## [0.49.60] - 2026-12-02

## [0.49.59] - 2026-12-02

## [0.49.58] - 2026-12-02

## [0.49.57] - 2026-12-02

## [0.49.56] - 2026-12-02

## [0.49.55] - 2026-12-02

### Fixed

- **A machine token's `last_seen_at` stamp can no longer stop the broker.** From 2026-12-01 to
  12-02 the live broker answered nothing but unknown paths for 15 hours, across three restarts.
  Two SIGUSR1 dumps three hours apart showed the same picture: every request thread stood in
  `worker_token_owner`, four of them holding the pool's sessions inside
  `UPDATE worker_tokens SET last_seen_at`, the rest waiting for a session, with `/healthz` and
  the dashboard behind them. The stamp ran on every authenticated request, and all of one
  credential's requests wrote the one row. It is now written at most once a minute per token,
  gives up on a locked row after 200 ms, does not wait for the WAL flush, and after a locked row
  is not tried again for a minute. Against Postgres 16 with the row locked by another
  transaction: 0 of 16 heartbeats and no `/healthz` in 8 s before, all of them after. What held
  the row on the server is not known.

## [0.49.54] - 2026-12-02

### Added

- **`docker kill -s USR1 casebroker` prints every thread's stack to the container log**, and
  the broker carries on. On 2026-12-02 the live broker hung twice for an hour: an unknown path
  still answered its 404 in 0.3 s, while `/healthz`, the dashboard and every node call waited
  until the proxy's 60 s 504. Every request thread was blocked on something, and nothing in the
  log said what. The hang started minutes after the broker restarted, and both evenings
  followed a Postgres restart (`the database system is shutting down`).

## [0.49.53] - 2026-12-01

### Changed

- README: wording only. The version moves so the image for this commit is built and deployed.

## [0.49.52] - 2026-12-01

### Fixed

- **A node build uploads whatever the case parts' reserve.** The live broker had 479.5 GB free
  under a 500 GiB `CASEBROKER_PARTS_RESERVE_GB` (the compose file says 100 since 0.49.4x, but
  Watchtower recreates the container with its old environment), so `release register --upload`
  was refused "the part store is full" for a 180 MB file: 1.25.0.827+c1073fd8 was registered
  with no file, and no node could move to it. A build's files now keep 10 GiB free
  (`partstore.RELEASE_RESERVE_BYTES`), or the store's reserve if that is smaller; case parts
  keep the full reserve.

## [0.49.51] - 2026-12-01

### Fixed

- Stopped stale cluster queue snapshots from looking like active workers, and added a dismiss control:
  - Fleet cards no longer copy `running` into `working` once a `POST /v1/fleet` report is stale (> 15 min), and reports older than 24 h no longer display stale `queued` counts, pollute the `Queued (SLURM)` KPI card, or list dead pending jobs in `queuedJobs()`. Ages ≥ 48 h now display in days (e.g. `49d ago · stale`).
  - Added `DELETE /v1/fleet/{cluster}` (admin-only, case-insensitive) and a `×` dismiss button on stale cluster cards so admins can clear abandoned scheduler snapshots while keeping clickable cluster history intact.

## [0.49.50] - 2026-11-30

### Changed
- **A PACE cluster's page finds every one of its jobs, however each named the cluster.** Phoenix
  has been declared as `Phoenix` (E3D's `--cluster`), as `SLURM_CLUSTER_NAME`'s spelling (the
  retired Python worker), and not at all (an E3D build from before `--cluster`); every one of
  those jobs leased as `phoenix-<job>`, and ICE's as `ice-<job>`. Matched as spelled, the page
  showed the first kind only. A worker now counts if it declared the cluster in any letter case
  or its id is under `<cluster>-` -- the rule a cluster credential already claims its jobs by.
  The prefix is compared as text, so a `_` in a name is not a wildcard.
- **The Worker Fleet cards open their cluster's page too**, and merge one cluster's spellings
  into one card: the fleet table keeps a retired reporter's row for good, which drew a second,
  stale Phoenix card. The fresher queue report is the one a card shows.

## [0.49.49] - 2026-11-30

### Added
- **A cluster's page: every case any of its jobs took.** A SLURM pool's jobs each lease under an
  id of their own (`phoenix-<job>`, `ice-<job>`), so a cluster's cases were spread over hundreds of
  one-shift worker drawers, and a job that ended more than a day ago left the Workers table with
  its cases. The Cluster chip in the Workers table (or `#cluster=<name>`, optionally
  `&outcome=failed`) now opens the worker drawer for the whole pool: outcome counts, grouped
  errors, and one row per case with the job that said the last word, which opens that job's own
  drawer. A case handed from one job to the next is one row, `×n` counting every take.
  `GET /v1/clusters/{cluster}/cases?outcome=&limit=&offset=` serves it; membership is the
  `cluster` each node declares with its lease (`--cluster Phoenix`), matched as spelled.

## [0.49.48] - 2026-11-29

### Fixed

- Hardened node release uploads, targeting guards, and live worker visibility:
  - Release binary uploads now bypass `CASEBROKER_PARTS_MAX_GB` (while still enforcing `reserve_bytes`), so a full case part store can no longer reject new `E3D` releases with `507`.
  - `PUT /v1/releases/target`, `PUT /v1/workers/{worker_id}/target`, and `POST /v1/releases/promote` now share the same target guard: enforcing platform gaps, missing release blobs on live platforms (`409` unless `force=true`), and recipe gaps; the dashboard Promote button handles force-confirm prompts.
  - `_live_workers()` now includes workers active on `release_asked_at` so `426`-blocked and preflight-`unfit` nodes remain visible in release status, platform-gap checks, and release GC.
  - `POST /v1/node-release` now records `failed_build` on first-seen worker IDs, updates `build`/`platform` on existing rows even when a node cannot lease, preserves existing `update_failed` state across restarts, and `list_releases()` counts unsupervised nodes reporting `"not started by ..."` under `cannot_update`.

## [0.49.47] - 2026-11-29

## [0.49.46] - 2026-11-29

### Fixed

- Ended canary overrides when the fleet's target moves on or off their build.
  A worker's own `target_build` wins over the fleet's target, and only *Promote*
  ever cleared one, and only its own. The panel read *5 workers seen in 24 h: 5 on
  target · 5 canaries*: every worker held on the target by its own override, so
  *Roll back* would have moved none of them, and the kill switch would have blocked
  the build all five were held on, leaving them refused every case. Setting the
  target, promoting, rolling back and the kill switch now clear the overrides that
  name the build left or the build arrived at (one `worker-target` event each). A
  canary on any other build stays. *Set target* on the current build clears the
  stale overrides without moving the fleet.

## [0.49.45] - 2026-11-19

## [0.49.44] - 2026-11-12

## [0.49.43] - 2026-11-11

### Added

- Replaced stored pedestrian fields with a re-probe of the same solution:
  `PUT /v1/cases/{id}/fields/{direction}/reprobe` (admin) and
  `casebroker fields reprobe <folder> [--apply]`. Until Eddy3D 1.21.1 the of12-v9 nodes
  sampled the 1.75 m surface with `cellPoint`, which leaves thin slow lines along every
  level-4 cell plane on sloped ground; 751 fields of 31 cases were sampled that way.
  Sampling the direction parts this broker holds again with `cellPointWallModified`
  repairs them without a new solve, but nothing could store the result, because a
  solve's field was never replaced. The route takes only a blob that says it is such a
  re-probe, over a field that names no interpolation or `cellPoint`, on the same lattice
  and with the same NaN pattern. The row keeps the solve's worker and report time, and
  the `field_reprobed` event names the admin and both hashes. A dry run checks
  everything and stores nothing, and the same bytes sent again answer `unchanged`.
  `/healthz` lists `field_reprobe`.

## [0.49.42] - 2026-11-11

### Fixed

- Isolated native building-reader faults from the broker process.
  Requests for `v2-002c849ccb119c51` returned `202 queued` and were immediately
  followed by service restarts, so retries repeated the crash for five minutes.
  DuckDB now runs in a bounded child process: a crash or a whole-read timeout
  reports an uncached building-layer error while terrain, canopy and the broker
  remain available. The image now installs the dependency lock used by the
  suite, and preflight/CI exercise a full background preview through HTTP,
  including the building read that the previous image checks never called.

## [0.49.41] - 2026-11-11

### Changed
- Shorten dashboard copy and CLI help so controls, status and next steps are easier to scan.

## [0.49.40] - 2026-11-11

### Fixed

- Site geometry: one stalled read no longer stalls every site preview. GDAL set no HTTP
  timeout, so a terrain or canopy host that accepted a connection and went quiet held the
  one preview slot until the broker restarted, and every case opened meanwhile ended in
  "did not finish reading this site in 5 minutes". A raster read now gives up after 10 s
  with nothing received; a GBA request after 30 s instead of 300 (four attempts made that
  20 minutes). A building fallback is no longer written as cacheable: the cache refused it,
  so a background read handed its answer to nobody and every poll started it again. When
  the dashboard does give up, it names the stage it was stuck at.

## [0.49.39] - 2026-11-11

### Fixed

- Dashboard, Simulation Parameters card: "Moved to" and "Moved from" no longer split the
  recipe mid-token ("of12-v / 6,") beside the case id; a town that is its own region is
  named once, not "Addis Ababa, Addis Ababa"; the distance and the map links stay whole;
  on a phone the case card's rows wrap instead of running off its edge; and the "Attempts
  used" tooltip counts what the number counts, the running or finished attempt included.

## [0.49.38] - 2026-11-11

### Fixed

- Site geometry: a first look no longer holds one request open across the proxy in front of
  the broker. `GET /v1/cases/{id}/footprints?background=1` answers a cache miss at once with
  202 and the layer it is on, while a thread reads; the dashboard polls for up to 5 minutes,
  and rides out 502/503/504 from a restarting broker instead of giving up after 10 seconds.

### Added

- Dashboard: the Site Geometry panel shows a progress bar and the layer being read.

## [0.49.37] - 2026-11-10

### Fixed

- Dashboard: the wind preview asks again by itself (three times, 1-3 s apart) when
  the proxy in front of the broker answers a direction's field with 502/503/504,
  instead of showing "502 retry" for a fetch that works on the next try.

## [0.49.36] - 2026-11-04

### Fixed

- **Two stored XSS in the dashboard, reachable by any paired node.** The copy buttons built
  `onclick="copyText('${esc(x)}')"` from a worker id, a result URI, a sha256 and a machine name; the
  HTML parser decodes `esc()`'s `&#39;` back to an apostrophe before the handler is compiled, so a
  node leasing as `w'+…+'` ran script in the admin's session on the next click. Every such button
  is now wired by `data-` attribute through one capture-phase listener, and no `onclick=` is left in
  the page (`tests/test_dashboard_escaping.py` refuses one). The wind-field card printed the umag
  header's `uref`, `zref` and `z0` raw: the broker now coerces them to numbers like the other header
  keys, and the page escapes them.
- **`POST /v1/cases/{id}/cancel` and the container-engine refund answered 500 on Postgres.** The same
  `MAX(attempts - 1, 0)` that release() was cured of (0.8.0) lived on in `cancel_case` (both branches)
  and in `fail()`'s `--platform` refund, tested on SQLite only; "pull off" never worked in
  production, and a node whose Docker cannot start the solver was never drained. `CASE WHEN` now,
  with a Postgres test.
- **One curl loop could lock every human out, and stop every machine pairing.** The login,
  share-link and pairing throttles keyed on the socket address, which behind Cloudflare and the
  host's reverse proxy is the docker bridge for every caller on the internet. `CF-Connecting-IP` is
  honoured when the peer is a private address (deploy/self-hosted/README.md).
- **A link could write a phantom unfit worker onto the fleet table.** `GET /v1/node/release`
  writes, and a logged-in operator's `SameSite=Lax` cookie rides a cross-site GET. It now takes a
  bearer token only, which is all a node ever had.
- **The part store walked every stored file on every upload chunk.** `admit()` measured the whole
  store (175k files at 5k cases) to check the size cap on each 32 MiB chunk -- 270 walks per case,
  inside the pool that also serves leases. It now measures once a minute and keeps the count
  current as parts land and leave.

## [0.49.35] - 2026-11-03

### Added

- **The wind recipe `cyl-1008/of12-v9` is known to the broker**: v8 with the core ground zones at
  snappy level 4 (Eddy3D-Dev/Eddy3D#1270; the 1.75 m pedestrian sample no longer sits mid-cell). Site
  geometry previews a v9 case with the CHMv2 crowns its mesh has (`CHM_V2_RECIPES`), and the thermal
  admission ranks a site's v9 wind case above its v6 one (`admit_thermal.WIND_RECIPES`).

## [0.49.34] - 2026-11-03

## [0.49.33] - 2026-11-01

### Fixed
- **Site geometry previews a `cyl-1008/of12-v8` case with the crowns its mesh has.** The canopy
  model followed the recipe by an exact table that stopped at `of12-v7`, while the node meshes
  CHMv2 and drops crowns under buildings for every cylinder recipe from v7 on; from 2026-10-20
  every v8 case previewed v1 crowns with the ones under buildings kept. The table now carries v8,
  the test pins both rules per recipe, and the footprints cache version moves so an already-opened
  v8 case is drawn again.

## [0.49.32] - 2026-10-22

### Fixed
- **Site geometry no longer shows a Cloudflare error page.** A 502/503/504 on `/footprints` (the first
  look outlasting the proxy) is retried twice, and any HTML error body is replaced by one plain line.

## [0.49.31] - 2026-10-22

## [0.49.30] - 2026-10-22

## [0.49.29] - 2026-10-22

### Added
- **A worker's page: every case it took, and how each go ended.** The list icon beside a worker id
  in the Worker Fleet (or `#worker=<id>`, optionally `&outcome=failed`) opens a drawer with the
  worker's outcome counts as filters, the errors it keeps failing with (grouped), and one row per
  case: outcome, time taken, attempts, where the case is now (another node may have finished it)
  and the node's own words. `GET /v1/workers/{worker_id}/cases?outcome=&limit=&offset=` serves it,
  read off the events trail, the only record that survives the lease.

### Changed
- **Status and Build badges say what they mean on hover**: Drained / Draining (who set it, how to
  undo it, the reason), Active, Offline, Cannot run cases, blocked, update failed and stuck.

## [0.49.28] - 2026-10-22

## [0.49.27] - 2026-10-21

### Fixed
- **The "→ target · stuck" badge no longer sits flush under a worker's build chip** in the Node
  builds table: it wraps below the chip, and a 4 px top margin now separates them (0.49.26 added
  a sideways margin instead, which was not the gap that was missing).

## [0.49.26] - 2026-10-21

### Fixed
- **A worker's build chip no longer touches its "→ target · stuck" badge** in the Node builds
  table; a 6 px margin replaces the bare space between them.

## [0.49.25] - 2026-10-21

## [0.49.24] - 2026-10-20

### Changed
- **For v7, crowns where a building stands today are left out of the preview too**, by column
  centre against the payload's own footprints (`columns_under_buildings` says how many), and the
  canopy carries `imagery_year`, the scene's year at the site centre -- 2018.83 on Hangzhou, where
  18 % of v2's crown columns stood under buildings built since.
- **From v7 the vegetation class is the node's call**, by the Köppen class of the nearest weather
  station (Eddy3D `KoppenVegetation`); the preview keeps showing the latitude row, marked
  `decided_by: node:koppen`, and the caption says the case's site report names the class used.

## [0.49.23] - 2026-10-20

### Changed
- **The canopy preview draws the runner's own crowns.** `/footprints` canopy carries `columns`: the 4 m
  crown columns Eddy3D meshes, each the floor of its mean height, so `>= 2` is exactly the runner's
  test. The plan view, the field view's tree outline and the geojson.io domain map draw them instead
  of 21 m cells whose rounded mean reached 2 m -- a staircase that dropped scattered trees
  (v2-022bfaf49d4a18a3, Hangzhou: 3.9 % of the core in columns under v1, matching Eddy3D's 3.8 %).
- **The canopy model follows the recipe**: Meta/WRI CHMv2 (zoom-10 tiles) for `cyl-1008/of12-v7`, v1
  otherwise; `source` names it and a cached preview from the other model is fetched again.
  `PAYLOAD_VERSION` 7.

## [0.49.22] - 2026-10-20

## [0.49.21] - 2026-10-20

## [0.49.20] - 2026-10-20

## [0.49.19] - 2026-10-20

## [0.49.18] - 2026-10-20

## [0.49.17] - 2026-10-19

## [0.49.16] - 2026-10-19

## [0.49.15] - 2026-10-19

## [0.49.14] - 2026-10-19

### Added
- **`POST /v1/cases/park` quarantines named pending cases**, with the reason as their error; `reopen
  ?error_contains=<reason>` undoes it. Leased cases are skipped (that is `cancel`), as are done and
  quarantined ones; `dry_run` defaults to true and `limit` bounds the writes. Needed 2026-10-19: the
  sampler-v3 scan mirrored every western tile across the equator, and nothing could take the 280 pending
  misplaced cases out of the queue by id.

## [0.49.13] - 2026-10-18

### Changed
- **The ETA line stays on one line, and a worker's "+3" recipes expand.** `#etaText` wrapped under the
  recipe selector at any width; it is `nowrap` now (a phone may still wrap). The "+N" chip is a button that
  opens the rest in place (and "less" closes it); which rows are open survives the 60 s re-render.

## [0.49.12] - 2026-10-18

### Changed
- **The Worker Fleet hides its Cluster column when no worker has one.** Workstations declare no cluster, so
  on a fleet of them the column was a row of dashes. It returns when a SLURM worker or queued job appears.

## [0.49.11] - 2026-10-18

### Fixed
- **The campaign ETA no longer needs a completion in the last 24 hours.** Its rate came from one day, so
  65 done and none today read "ETA unknown", and one busy hour swung the estimate. It now uses the last 7
  days (30 when the week was empty), dividing by the time since that window's first completion rather than
  the whole window, so a young campaign is not diluted. `/v1/status` gains `eta_per_day` and `eta_window_days`.

## [0.49.10] - 2026-10-18

## [0.49.9] - 2026-10-18

## [0.49.8] - 2026-10-18

## [0.49.7] - 2026-10-18

### Changed
- **The dashboard says less.** The refresh countdown moved into the Refresh button at a fixed width (it was
  a label beside it that shifted the layout every tick), "9 of 9 workers declare it" is "9 of 9 declared", and
  a worker row shows two recipe chips and a "+N" with the full list on hover instead of six identical ones.
- **A worker's "last line 54s ago" is a dot.** The Working-on cell shows a small dot beside the case id --
  green under 5 minutes, amber under 15, red beyond, the age on hover -- and the bar's caption drops the
  leading "Solving · ", which a progress bar with a count already says.
- **The phone header is one row, not four lines.** Title shortened to "E3D Broker", version badge and logo hidden,
  the connection pill reduced to its dot, icons tight; the sticky bar no longer takes a fifth of the screen.

## [0.49.6] - 2026-10-18

### Fixed
- **The ETA line no longer says "No completions yet" over a campaign with cases done.** It tested only the last
  24 hours, so 24 done and none today read as none ever. It now says how many are done and that none finished in
  the last 24h.

## [0.49.5] - 2026-10-18

### Fixed
- **The dashboard's tables no longer wrap every cell on a phone.** Squeezed to the viewport, a worker id broke
  over three lines and each Worker Fleet row ran ~350px tall. At 640px and below cells stay on one line, the
  table scrolls sideways, long ids truncate, and the progress header and stat labels no longer double up.

## [0.49.4] - 2026-10-17

### Changed
- **The Worker Fleet hides queued SLURM jobs until asked.** A chain of pending jobs can sit for days, and
  their rows say nothing a worker's row does. They stay counted in the badge ("1 known · 3 queued") and in
  the cluster cards; "Show queued jobs" beside the badge lists them. The choice is not kept across a reload.

## [0.49.3] - 2026-10-16

### Fixed
- **A deploy from a Windows clone no longer ships CRLF job scripts to the clusters.** Only `*.sh`
  was pinned to LF, so with `core.autocrlf=true` (the Windows default) the `.sbatch` files and
  `fleet_report.py` checked out CRLF and `scripts/pace_workers.sh` copied those bytes to ICE and
  Phoenix, where SLURM fails with `bad interpreter: /bin/bash^M` before the first line. Every file
  under `slurm/` and every `*.sbatch` is now LF in every checkout; the committed blobs were always LF.

## [0.49.2] - 2026-10-16

### Fixed
- **A finished case's File Size is the whole case, not its manifest.** Since parts, a node ships the mesh
  and each direction as it goes and the case's own archive is little more than the manifest, so
  `result_bytes` read 6.99 KB for a completed 32-direction case. `GET /v1/cases/{id}` now carries
  `parts_count` and `parts_bytes`, and the dashboard's File Size shows archive + parts with the split in
  the tooltip.

## [0.49.1] - 2026-10-16

## [0.49.0] - 2026-10-15

### Added
- **An admin command can run without a password prompt.** `release target|register|promote|rollback`
  took the admin password from a tty prompt or `--password-stdin`, so an unattended or agent-driven
  run stalled on whoever was at the keyboard. `admin.env` (gitignored, beside `machine.env`; copy
  `admin.env.example`) holds the broker URL, username and password, and `scripts/broker-admin.sh`
  pipes the password to `--password-stdin`, never into argv. No standing session is created: the
  CLI still logs out after every call.

## [0.48.2] - 2026-10-12

### Added
- **`casebroker reopen`.** As an admin (password on stdin), puts quarantined cases back in the pool with
  their attempts refunded: `--error-contains <text>` and/or `--case-id <id>`, a dry run that says what
  matches unless `--apply`, then batches until nothing more does. Eddy3D's `broker-ops` workflow runs it,
  and `release target`, with the admin credentials kept in its CI secrets.

## [0.48.1] - 2026-10-12

### Changed
- **ICE's done folder is capped at 100 GB.** ICE scratch is a 300 GB quota the node cannot see (the
  filesystem shows petabytes free), so `ice_e3d_node.sbatch` sets `E3D_MAX_DONE_GB=100`: past it, each
  node deletes the files of finished cases the broker holds in full, oldest first, each only when its
  hash is the one the broker holds (Eddy3D `DonePrune`, 0291f04f; `POST /v1/custody/cases`). Set it in
  the login node's environment to change it, `0` to turn it off. docs/pace-hpc.md.

## [0.48.0] - 2026-10-12

### Added
- **`POST /v1/custody/cases`: may a node delete this case's files?** For up to 500 cases, whether the
  broker's OWN part store holds all of each -- the archive with the completion's hash, every part its
  nodes shipped with the hashes they reported, every pedestrian field it should have -- and the hash of
  each part held. A node whose done disk runs low deletes only a file whose hash is held here, of a case
  that is `complete` (Eddy3D's DonePrune). Stricter than `/v1/custody`, which counts any archive
  receipt, the retired Syncthing master's included. Without a part store nothing is complete.

## [0.47.0] - 2026-10-12

### Added
- **Opening a case fetches its whole pedestrian wind field in the background.** The Wind at
  pedestrian height card listed a case's directions and fetched each one's values (~800 kB) only
  when it came on screen, so every change of direction waited for a download. As soon as the
  listing lands, every direction is now fetched from the broker: the one on screen first, then
  outward from it both ways, three at a time. It stops when the case is closed, resumes when it
  is opened again, and skips connections that ask to save data. The page now keeps the fields of
  the 3 most recent cases instead of 6, since a fully fetched one is ~40 MB.

## [0.46.4] - 2026-10-12

## [0.46.3] - 2026-10-11

### Fixed
- **Turning push on in Brave says what to change.** Brave keeps its push service off by default,
  so subscribing failed with the browser's bare "Registration failed - push service error". The
  dashboard now names the setting (brave://settings/privacy ▸ *Use Google services for push
  messaging*, then relaunch), and in another browser says the push service could not be reached.

## [0.46.2] - 2026-10-11

### Fixed
- **Node builds says why the fleet-target list is empty.** With no build registered, the list
  offered only "(none — nodes stay where they are)", which read like a missing field. It was
  empty from 2026-10-06 to 10-11 because Eddy3D's CI skipped registration without its secrets
  (CI now fails instead). The list now reads "(no build registered yet)", and the fleet line says
  how a build gets registered: the CI secrets `CASEBROKER_RELEASE_USER`/`CASEBROKER_RELEASE_PASSWORD`,
  or `casebroker release register release.json --upload <dir>`.

## [0.46.1] - 2026-10-11

### Fixed
- **A field or a part upload no longer freezes the broker.** The three async routes
  (`PUT .../fields/{direction}`, `PUT .../fields/{direction}/backfill`, `PUT .../parts/{part}/upload`)
  made their database calls on the event loop itself: the credential lookup and the field insert, and
  who sent each chunk. In production each call waits, with no timeout, for one of the
  `CASEBROKER_PG_POOL` (4) Postgres sessions. So whenever the sync routes held every session, ONE
  upload stopped the only event loop, and nothing at all was accepted or answered, heartbeats
  included. A node from before Eddy3D 529fa324 lost its whole heartbeat to one beat past 30 s. 33 v6
  cases were quarantined "its lease expired" on 2026-10-10..11, and every stall the nodes logged sat
  beside a 250-325 MB part upload (a field and ~5 chunks per direction). All three routes now make
  every database call on a worker thread, as the chunk's own store calls already did.
  `tests/test_event_loop_db.py` fails if a database call in them runs on the loop.

## [0.46.0] - 2026-10-11

### Added
- **`casebroker triage` names two failures that are the machine's, not the case's.** Both were
  behind v2-004420ca019825d7 (Tehran, cyl-1008/of12-v6), quarantined 3/3 although its site meshes
  clean (3.53 M cells, checkMesh OK, reproduced) and 22 of its 32 directions are solved and at the
  broker. Attempt 1 was ICE job 6093036 (2026-10-07), whose container ran mpirun as root without
  `OMPI_ALLOW_RUN_AS_ROOT`. The broker's excerpt read only "Container command failed with exit
  code 1", and triage would have said "snappyHexMesh never printed 'Finished meshing'", which points
  at the mesh. It now reports Open MPI's refusal from any step log, in place of that line. Attempts
  2 and 3 were cod-pkast-7865 giving the lease up itself: "the heartbeat has not moved for 20 min".
  One heartbeat that timed out had ended its heartbeat loop without a word (fixed in Eddy3D
  529fa324). That line is only in the node's output, so `triage --node-log <file>` reads it, from a
  redirected log or a console dump, with the stall report a newer build prints after it. `repro`
  passes its own node.log.
  docs/fleet.md, "Where each thing can go wrong", has both and what to do.

## [0.45.3] - 2026-10-10

### Removed
- **The Wind-field source setting** (Settings -> Preferences) and `scripts/serve_fields.py`. They served
  `<case_id>.wfld` files from the Syncthing master for cases whose field the broker lacked. Nothing makes
  `.wfld` files any more, the master was retired on 2026-10-06, and every node since 2026-09-28 sends its
  fields to the broker (older archives arrive by backfill). An old `.wfld` can still be opened from disk on
  the case's panel.

## [0.45.2] - 2026-10-10

### Fixed
- **The e3d contract warms podman as well as docker.** The runner has both CLIs and E3D picks podman
  first, so warming docker alone left a cold rootless podman to miss the node's 10 s probe: the
  driver read "docker daemon answered after 0.3 s" and the node, 13 s later, "did not respond within
  10s". Every CLI present is warmed now, in E3D's order.

## [0.45.1] - 2026-10-10

### Added
- **Custody checks every part, and `casebroker custody` says whether everything is on the broker.**
  A finished case is its archive plus the parts its nodes shipped -- the mesh and each direction,
  which the archive leaves out -- and custody checked only the archive and the pedestrian fields. It
  now lists a case whose shipped part the store does not hold with the reported hash (`parts`,
  `parts_missing`, `missing_parts_bytes`), counts the incomplete cases by the folder their result was
  left in (`by_location`), and says what the store keeps (`part_store`). `casebroker custody --under
  /storage/ice1` prints it and exits 1 while anything is missing; `slurm/upload_done.sbatch` runs
  Eddy3D's new `E3D node-parts sweep` on ICE to send it all. For ICE's end-of-semester purge
  (docs/pace-hpc.md, "Before a purge").

## [0.45.0] - 2026-10-10

### Added
- **The MRT recipe, `mrt-1008/rad6R0P2-solarcal-v1`** (docs/mrt.md): a third kind of case, the hourly
  mean radiant temperature a standing person feels at every point of the wind campaign's pedestrian
  lattice (1.75 m, 2 m apart, the ±504 m core), for a year. Short-wave from Radiance on an upward
  plane through SolarCal (ASHRAE 55 App C, facing unknown); long-wave from 400 rays per point against
  the site, each ray meeting the sky (the EPW's horizontal infrared), a crown (air) or a surface at the
  temperature of the nearest sensor in the site's finished `surf-1008/rad6R0P2-fft-v2` archive. The
  node side is Eddy3D's `MrtCaseRunner`, declared wherever Radiance is.
- **A case can need another case.** `POST /v1/cases` takes `needs: <case id>`; such a case is handed to
  no node until the named case is `done` (a column, `needs_case`, checked by the lease query, so no
  spec is opened), and a `needs` the broker has no case for is 422. `GET /v1/cases/{id}` answers
  `needs_case` and `needs_state` (`missing` when the needed case was purged), and the case page shows
  them. The stage grammar knows the recipe's `longwave` phase; the case page has a Mean radiant
  temperature card.
- **`scripts/admit_mrt.py`** posts an MRT case beside every finished surface-temperature case whose
  site has none, with `needs` set, the weather and links carried over; a dry run by default.

### Fixed
- The two tests that count the workers table's columns now expect the Recipes column added in 0.44.2.

## [0.44.2] - 2026-10-10

### Added
- **The Worker Fleet says which recipes each node declares.** A node is handed only the recipes it
  declares with its lease, and the thermal recipe (`surf-1008/rad6R0P2-fft-v2`) is declared only where
  Radiance answers -- so a surface-temperature case that sat pending while twenty nodes idled had no
  line on the page saying why. `GET /v1/status` now carries each worker's declared `recipes`, the
  table gains a Recipes column (declared ones as chips, queued ones the worker lacks struck through,
  "none declared" explained from the release policy), and one line per queued recipe above the table
  counts pending, leased and how many of the fleet declare it; red when none does. docs/releases.md,
  "What the Recipes column says".
- **PACE jobs warm podman before E3D probes it.** E3D asks the engine `info` with a 5 s budget before
  it pulls the Radiance image, and a cold rootless store on node-local scratch can miss that, which
  left the node without the thermal recipe for its whole shift. Both sbatch files run `podman info`
  first; docs/pace-hpc.md section 8 says how to read the job log for which recipes a shift declared.

## [0.44.1] - 2026-10-10

### Changed
- **One flat green logo.** The header's tile was a pink gradient with a shadow and the favicon a dark
  tile with a green mark. Both are now the same flat mark -- a green (#2da44e) tile with the wind in
  white -- in both themes, and the home-screen manifest's theme colour matches.

## [0.44.0] - 2026-10-10

### Added
- **Queued jobs are listed in the Worker Fleet.** A SLURM job that has not started has never called
  the broker, so twenty node jobs waiting in PACE's queue looked like nothing being scheduled.
  `slurm/fleet_report.py` (python3's standard library and the node's own credential, read from its
  file) posts what `squeue` holds for this account's node jobs -- counts, a summary line, and each job
  with its state, SLURM's reason and the scheduler's start estimate (`POST /v1/fleet` takes a `jobs`
  list, up to 500) -- and the Worker Fleet table lists the waiting ones after the workers ("job 4711 ·
  Queued · behind higher-priority jobs · starts ~Sat 13:57"), its badge counts them, and the cluster's
  card shows queued and idle together. `submit_workers.sh` reports after submitting; each job reports
  when it starts and every `FLEET_REPORT_SECONDS` (300) while it runs.
- **Each worker's machine says how busy it is.** The release ask carries `cpu`: the whole machine's
  CPU in use, measured by the node since its last ask (Eddy3D dev 2026-10-10 on). The Worker Fleet shows
  it beside the cores and memory -- "4 cpu · 32 GB · CPU 63%" -- so a lab workstation somebody is
  working at, or a cluster node shared with another job, shows as busy; a measurement a quarter of an
  hour old is not shown. A value that is not a percentage is dropped and never fails the ask.

## [0.43.0] - 2026-10-10

### Added
- **A machine that refuses work on its own side says why, on the page.** A lab machine with 11.7 GB
  free under the 20 GB a case needs printed "this machine cannot run cases" to a console nobody
  watched; it never leased, so the Workers table called it *Offline*, and after a day it dropped off
  the list -- while it was alive and asking what to run every few minutes. A node now sends the
  reason with those asks (`unfit` on `GET /v1/node/release`, Eddy3D dev 2026-10-10 on); the broker
  keeps it on the worker's row (`unfit`, `unfit_since`) until the node says nothing or leases, makes a
  row for a node that never leased, and announces the start of each spell ("a machine cannot run
  cases", a new push kind, on by default). The Workers table shows *Cannot run cases* with the
  node's own words under it and since when, and the fleet cards count it as *can't run*. An older
  build that cannot say why shows as *Not taking cases* when it goes on asking what to run and never
  for a case, and a worker that only asks what to run stays listed instead of aging off after a day.

## [0.42.5] - 2026-10-10

### Fixed
- **The e3d contract no longer fails on a CI runner whose container daemon is slow to answer.** The
  daily run of 2026-10-10 passed the token, the hash, the pairing and the seeding, then the node
  refused with `docker: Docker daemon did not respond within 10s` -- the very build that had passed
  the same driver on Eddy3D's runner twelve hours earlier. 10 s is the node's own probe limit, right
  for a machine whose daemon is up; this driver asks the daemon to answer once first (`docker info`
  or `podman info`, retried for up to two minutes) and prints how long that took. A daemon that is
  down still fails the run, through the node's own refusal, now with the wait printed beside it.

## [0.42.4] - 2026-10-09

### Fixed
- **A case an E3D node built says where its buildings came from.** Site Geometry read "(GlobalBuildingAtlas,
  assumed: this case's run did not say)" on every such case, and the dataset export's `height_source` was
  null for all of them: the protocol has the node name its building source in its completion metrics
  (`height_source`), and E3D nodes never did. Their site builder (`builder: eddy3d-native`, or `eddy3d-thermal` for a
  surface-temperature case, in the same metrics; since 2026-09-17) meshes GlobalBuildingAtlas LoD1 and nothing else, so the broker now takes the
  builder as the answer (`mesh_source_basis: native_builder`): the heading says "the source this case was
  meshed from", and the export writes `gba-lod1`. A run that reports `height_source` still outranks it, and
  Eddy3D nodes report it themselves from dev 2026-10-09 on.

## [0.42.3] - 2026-10-09

### Fixed
- **A PACE job no longer switches builds in the middle of a case.** Since 0.42.0 each job runs
  `E3D node-release sync` against `~/windcomfort/bin/E3D` before it starts, and then ran its node from
  that same file. `run-sim-node` starts every step of a case (build, solve, ...) by its own path, so
  when a later job's sync swapped a new build in, a job already running started its next step on the
  new build, mid-case. Each job now runs its node from its own copy on node-local scratch (same file
  name, so a single-file build reuses what it unpacked under `~/.net`); a copy that cannot be made
  falls back to the installed file and says so.

## [0.42.2] - 2026-10-09

### Changed
- **Site Geometry's three views use the panel's whole width.** The legend sat beside them and
  took a third of the panel, holding each drawing to 300 px; it now follows them, under the
  caption that names them, in two columns where two fit. The plan, isometric and elevation share
  the width -- three across (about 460 px each on a 1680 px window), two and then one as the
  window narrows -- and zoom, pan and the zoom buttons work as before.

## [0.42.1] - 2026-10-09

### Added
- **The case page shows the residual tolerance a direction was held to.** It said a direction
  "met its residual tolerance" or that the tolerance "was not met" without saying what the
  tolerance was, so p = 1.15e-4 against an unnamed target could not be judged. Where the node's
  verdict entry records it (`residual_control`, from the direction's own `fvSolution`; Eddy3D
  nodes write it from this release on), the residual chart draws it as a dashed line -- inside the
  axis even when every curve stayed above it -- and the note names it: "the residual tolerance of
  1e-4 on p, U and k was not met (highest on a stop field: p 1.15e-4)". Per-field tolerances are
  grouped. An entry without it reads as before.

## [0.42.0] - 2026-10-09

### Added
- **The broker holds the node builds, and the nodes fetch them from it.** It used to name a build
  and its hash and never serve the file; each node took it from a release share somebody filled.
  Since the Syncthing master was retired (2026-10-06) nobody does, so a node told to move to a new
  build waited at "the release share does not hold X yet" for ever, and a PACE job's E3D was only
  ever updated by a copy by hand. `casebroker release register release.json --upload DIR` now
  uploads each registered file in resumable chunks into the part store (admin only, and only the
  content whose sha256 the admin registered); `GET /v1/node/release` adds `url` and `bytes` when the
  broker holds the target's file; `GET /v1/releases/{build}/{platform}/file` serves it to a
  credential that may write (a machine token -- not a viewer or a shared link), with byte ranges
  so a broken download resumes. The newest `CASEBROKER_RELEASE_KEEP_BUILDS` builds (5) keep their
  files, and so does whatever the fleet runs or would roll back to; the catalog says which files
  are held (`stored`, `bytes`) and the *Node builds* panel shows it. `/healthz` lists
  `release_files`. Eddy3D's node fetches from `url` when its share lacks the file, and its build
  workflow registers and uploads every push to `dev` once it has the secrets
  `CASEBROKER_RELEASE_USER` / `CASEBROKER_RELEASE_PASSWORD`.
- **PACE jobs update their E3D themselves and hand a case on before the wall.** Each ICE/Phoenix
  job runs `E3D node-release sync` before it starts its node (the target build from the broker,
  checked, swapped in by a rename; an E3D from before `sync` says so and runs as before), and
  hands its case on between directions after 7 h of its lease by default (`--chunk-hours H` on
  `pace_workers.sh`/`submit_workers.sh`, `0` off). The hours reach E3D as `E3D_CHUNK_HOURS`, not
  `--chunk-hours`, which an older E3D would refuse along with the whole command line. The scripts
  are now tested end to end against stand-ins for SLURM, ssh and E3D (`tests/test_pace_scripts.py`).

### Fixed
- **Roll back and the kill switch no longer show with nothing to roll back to.** Both are
  `hidden` until there is a previous target, and a button's `display: inline-flex` won over the
  attribute; `[hidden]` now always hides.

## [0.41.2] - 2026-10-09

### Fixed
- **The e3d contract workflow can read the node it tests.** Every run (push, pull request, the daily
  schedule) ended at `release not found`: `Eddy3D-Dev/Eddy3D` is private and this repository is public,
  so the token a run is given can see nothing of it -- and a private repository answers 404 where it
  would otherwise say 403, the same words as a release that does not exist. The download now uses
  `E3D_RELEASE_READ_TOKEN` (a fine-grained token, `Contents: read` on that one repository; how to set
  and rotate it is in the workflow's header) and says which of three things is wrong -- no secret, a
  token that cannot read the repository, or no such release -- instead of the one sentence all three
  produced. A pull request from a fork, which GitHub gives no secrets, is skipped rather than failed.
  The node is run alone under the name nodes use, as Eddy3D's own CI runs the same driver.

## [0.41.1] - 2026-10-09

### Fixed
- **The case page no longer prints a bare "converged".** A direction showed a green `converged` over
  p = 1.15e-4 and epsilon = 7.3e-3 with nothing to say why, and "its not clear that this is converged"
  was the right reaction. The node's gate says `converged` for three different ends -- the solver met
  its residual tolerance; it did not, but the wall shear on every patch stopped moving (accepted by
  the pipeline); or it merely ran to its iteration cap with residuals finite and not rising (its
  manifest entry says `ended-without-meeting-tolerances`) -- and the solve report carries only the
  word. The page now reads each direction's verdict entry (`GET /v1/cases/{id}/parts`, which the
  broker has always kept) and says which: `converged`, `converged · shear` or `hit the cap` (a
  warning), in the direction picker, in the list of finished directions, in a **Convergence** line of
  counts under the Solve header (the ones to look at first), and in a note under the picker that
  gives the reason and the highest residual among the fields that can stop a solve. epsilon, which
  floors near 1e-2 under wall functions and is deliberately not a stop criterion (Eddy3D #911), is
  explained beside the chart and is never the field the note points at. A direction with no entry
  keeps the node's word and says what the report does show (stopped short of its cap, so a stop
  criterion fired). Nothing on the broker changed.

## [0.41.0] - 2026-10-09

### Added
- **Push notifications that arrive with the tab closed.** The dashboard's notifications fired only
  while a tab was open, and said so. The broker now sends them itself (`casebroker/push.py`), through
  the browser vendor's push service to a service worker at `/sw.js`, so they reach a closed laptop or
  a phone. **Settings ▸ Preferences ▸ Push notifications**: turn it on for this device, tick the kinds
  (kept on the broker, per subscription), **Send a test**; an admin also gets a broker-wide switch per
  kind, and `CASEBROKER_PUSH=0` switches push off. The kinds: a machine asks to join (admins; urgent,
  10-minute lifetime), cases finish (batched per 30 s, and the count on screen adds up until dismissed),
  a case is quarantined (not an operator's own land audit or re-spec), the broker drains a failing
  machine, a machine holding a case goes silent (`CASEBROKER_PUSH_SILENT_MINUTES`, 20; off by default,
  since a cluster job between allocations is silent by design), a node's update fails, the part store
  is nearly full (admins; 90% of its limit or close to its reserve), nothing finishes for hours
  (`CASEBROKER_PUSH_STALL_HOURS`, 6), the queue runs dry. A click opens the case, filter or drawer
  through the existing deep links.
  - Read from the `events` table after a cursor, every 30 s in a background thread started with the
    app; the state is claimed with a compare-and-set before anything is sent, so two processes in a
    deploy never both announce an event, and a row is read only once it is 10 s old so one that commits
    late is not skipped. The four standing conditions fire once and re-arm only after clearing.
    A machine's pairing request is now recorded in the trail (`pair-request`) for it.
  - **The broker POSTs only to push services**: an endpoint is a URL any reader could make it request
    from inside the server's network, so only https on FCM, Mozilla, Apple and WNS hosts is accepted
    (`CASEBROKER_PUSH_HOSTS` adds more), redirects are never followed, and keys are never logged. A
    subscription belongs to the credential that made it and is re-checked at every send: a revoked
    share link or deleted account is dropped, a demoted admin stops getting admin notices. 404/410
    deletes a subscription, ten other refusals in a row do too. Signing out ends this device's push.
  - **VAPID**: `CASEBROKER_VAPID_PRIVATE_KEY`, or a key the broker makes once and keeps in `settings`
    (never written to the audit trail); `CASEBROKER_VAPID_SUBJECT`, or the dashboard's own https origin,
    learned from the first browser that subscribes from it (Apple refuses a localhost subject).
  - **iPhone and iPad**: Safari offers push only from the Home Screen; the page says so, and links a
    `/manifest.webmanifest` (`display: standalone`) so Add to Home Screen opens it as an app.
  - API: `GET /v1/push/key`, `GET /v1/push/events`, `POST`/`GET`/`PUT`/`DELETE /v1/push/subscriptions`,
    `POST /v1/push/test` (read scope), `PUT /v1/push/policy` (admin). New table `push_subscriptions`
    on SQLite and Postgres; new dependency `pywebpush` (29 MB in the image).

## [0.40.2] - 2026-10-09

### Added
- **A contract test between a real broker and a real E3D node** (`tests/contract/e3d_node_contract.py`,
  `.github/workflows/e3d-contract.yml`). Each repo tested its side against a fake of the other, and a
  fake agrees with whatever its author believed. The driver starts a broker from the checkout, creates
  an admin, pairs `E3D` for real (device code approved through the API), seeds a case, lets
  `E3D run-sim-node` solve it with a script runner, and checks what the protocol promises: done, the
  worker row's build, platform, features, cpus and mem_gb, the node's stages on the trail, telemetry
  and the residual series. Protocol-2 checks run only where `/healthz` lists the feature. CI runs it
  here against Eddy3D's newest published node (push, PR, daily) and Eddy3D runs it against the node it
  has just built and casebroker `main`.

## [0.40.1] - 2026-10-09

### Fixed
- **`casebroker export` cannot skip a case that changes state mid-read.** It paged `GET /v1/cases`
  by offset, and a case leaving the selection between two pages shifted every later row up by one:
  the row that slid across the boundary was never read. `GET /v1/cases?after=<case_id>` pages by
  key, a case_id-ordered page says where the next starts (`next_after`), and the export uses it
  whenever the broker answers that way (it keeps the offset for an older broker).

## [0.40.0] - 2026-10-09

### Security
- **A machine's credential acts only on leases held under its own name -- on every call.**
  `/v1/lease`, telemetry, parts and fields already checked the lease's worker against the
  credential (`ice` covers `ice-<job>`); `/v1/heartbeat`, `/v1/complete`, `/v1/fail` and
  `/v1/release` trusted the `lease_id` alone, and the case list showed every reader that id. One
  machine's token could therefore quarantine another machine's case (`fail` with
  `retryable=false`), confirm a result that never ran, or pull a live solve. They now answer 409
  ("not your case, stop") for a lease another machine holds, and no case read (`GET /v1/cases`,
  `GET /v1/cases/{id}`) carries `lease_id` any more; `lease_worker` still says who holds it.
  Shared env tokens and sessions are unaffected.

### Added
- **E3D nodes on Phoenix's free `embers` QOS** (`slurm/phoenix_e3d_node.sbatch`, `--requeue`).
  A preemption is a SIGTERM: the node releases the case refunded, every finished direction is
  already at the broker, and the requeued job or any other node continues it. `scripts/pace_workers.sh
  <ice|phoenix> <mode> ...` queues either cluster from a workstation (`scripts/ice_workers.sh` is now
  its `ice` shorthand), and `submit_workers.sh` names the pairing a cluster needs from its job name.
  Both sbatch files pass `CHUNK_HOURS` to a node as `--chunk-hours` when set.
- **`casebroker export` pulls the campaign down as a training snapshot.** The broker answers
  questions of the wind field in place, which is the wrong shape for training: a data loader wants
  every field of the selection on local disk, without a broker in the loop, plus a record of which
  broker and which filters it came from, so that two runs of an experiment can be shown to have read
  the same set. The export writes four things into `--out`. `cases.parquet` has one row per case:
  identity, place, labels, `/v1/dataset`'s own registry of site numbers read the way it reads them,
  `height_source`, `build` and the result. `fields.parquet` has one row per (case, direction):
  grid, `u_ref`, `lambda_f`, and the `umag_*` and `vr_*` statistics. `fields.zarr` holds one
  float32 |U| array per direction, NaN inside buildings, with its frame in the attributes.
  `dataset.json` is the card: broker version, filters, counts by split, recipe and LCZ, and the
  sha256 of every file. It uses the read API only, so a read token is enough. Filters:
  `--recipe` / `--split` (repeat to OR), `--label` (repeat to AND), `--state`, `--height-m`,
  `--limit`; `--workers` cases are downloaded at once. Layout and a pandas/xarray example:
  `docs/dataset.md`.
  - **Resumable.** Each array carries the sha256 of the umag/1 blob it came from, the hash the
    broker's field record also carries, so a re-run over an unchanged campaign downloads no field.
    The hash is written after the values, so an array cut short by a crash is fetched again. The
    tables and the card are written under a temporary name and renamed into place, with the card
    last. A narrower re-run removes the cases it no longer selects, so the store always holds
    exactly what `fields.parquet` points at.
  - **Checked on the way in.** A field whose bytes do not hash to the broker's record is not stored.
    It is named on the card and on stderr, the command exits 1, and the next run retries it.
  - **The `export` extra** (`pyarrow>=17`, `zarr>=3`) is opt-in. The server image does not carry
    it: pyarrow alone is 122 MB. Without it the command names the extra and exits 2. The CI sqlite
    job installs it, so these tests run there and do not skip.
- **Protocol 2: a node and the broker say what they can do, and the machine counts.**
  Additive; a node that sends none of it is leased as before (docs/protocol.md, "Protocol 2").
  - **Capabilities.** `/healthz` carries `protocol: 2` and `features`. A node used to decide
    "this broker predates telemetry" from one 404 and stop for the rest of its process -- and a
    proxy answers 404 too, for a moment during a deploy. With the list it knows. The lease takes
    the node's own `features`, shown on the fleet table.
  - **Hardware-aware leasing.** The lease takes `cpus` and `mem_gb`. A node that can continue
    from the broker takes a case another node started before a fresh one (started work first);
    a case whose site was meshed (`cases.mesh_cells`, kept across attempts) is not handed to a
    node too small to hold it (`CASEBROKER_GB_PER_MCELL`, default 2.0); and the release policy
    `small_node_cpus` keeps fresh meshing off machines with fewer cores than that.
  - **The stage, from the node.** A heartbeat may say which stage its line belongs to; the case's
    stages are built from that rather than from a grammar three codebases had to keep in step.
  - **Sequential chunks.** `POST /v1/release {handoff: true}`: a node that solved its share
    (`--max-directions`, `--chunk-hours`) passes the case on. Refunded, recorded as `handed-off`,
    and kept from that host for `CASEBROKER_HANDOFF_COOLDOWN` (900 s) so another machine
    continues it from the broker's mesh.

### Changed
- **The docs describe the system that runs.** README, AGENTS, fleet, operations, pace-hpc,
  releases and the E3D contract (now version 3, node only) no longer describe production as
  Supabase behind Render, a cluster run from a submodule checkout, or the invariant that "a case
  never moves between machines mid-solve" -- it does, at a direction boundary, through the part
  store. The README badge, `casebroker repro`'s default `--broker` and the scripts' examples point
  at https://casebroker.eddy3d.com instead of the dead Render host. The dashboard's Machines hints
  show pairing (`E3D setup-sim-node`) instead of `bootstrap_worker.ps1`.
- **CI: the server image waits for the Postgres suite, and nothing points at production.**
  `publish-image` now needs the throwaway-Postgres job: production is Postgres, and a change that
  broke only that branch of `db.py` could ship while it was red. The "real postgres" job, which
  ran the suite against the production database through the `DBSTRING` secret, is gone: the
  self-hosted database is reachable only over WireGuard, so it could only ever skip.
- **On Postgres the broker holds a small pool of connections, not one under a lock.** One shared
  connection behind a process-wide lock made every database call wait for every other: a
  heartbeat queued behind a dataset page, a `/v1/fields` scan or a 1 MB field insert. The lock was
  only ever needed for SQLite; on Postgres the database already keeps concurrent callers apart
  (`FOR UPDATE SKIP LOCKED` in the lease, `FOR UPDATE` on a lease's row), as it must across
  machines. Each call now takes one of `CASEBROKER_PG_POOL` connections (default 4) for its whole
  duration -- nested calls share it, so a transaction stays on one connection -- and a transaction
  Postgres aborts to settle a race (deadlock, serialization failure) is run again, whole. A session
  that comes back with a transaction still open is rolled back before anyone else gets it.
  `CASEBROKER_PG_POOL=1` is the old behaviour; SQLite is unchanged.

### Removed
- **The Python worker path.** `casebroker.worker`, `runner/` (`run_case.sh`, `run_case.cmd`, the
  pedestrian and progress helpers), `slurm/ice_worker.sbatch` and `phoenix_worker.sbatch`,
  `start_worker.sh`/`.ps1`, `bootstrap_worker.ps1`, `setup_windows.ps1`, `machine.env.example`,
  `scripts/pull_done.sh`, `scripts/backfill_pedestrian.py`, `casebroker worker setup`, and
  `docs/windows-worker.md` and `docs/MORNING.md`. Its runner could not build any campaign recipe --
  it handed every case back with exit 69 -- so the Phoenix pool it ran had nothing it could solve,
  while the E3D node does all of it: pairing, native geometry, parts, fields, backfill, updates.
  The broker still leases a client that declares nothing exactly as before.

## [0.37.0] - 2026-10-09

### Added
- **Deep links: the address bar says where you are.** A reload lost the case you were reading and a
  case could not be sent to anyone; the dashboard now keeps its state in the URL's fragment, so
  `/#case=<id>`, `/#state=quarantined&split=test&sort=attempts`, `/#settings=users`, `/#storage` and
  `/#dataset` each open that place -- cold, or in a tab that already has the page (a change of fragment
  does not reload it, so the page listens for it). Back and Forward step through the cases you opened;
  every other change (a filter, a page, a drawer) rewrites its own history entry. A fragment is not sent
  to the broker, written to the proxy's log or passed on in a `Referer`. Each part of one is checked
  against what the page offers -- a state it lists, a column it sorts by, a tab it has -- and the rest is
  dropped. An open case has a **link** button beside its ID. `?pair=` no longer wipes the fragment.
- **Share links: send a read-only view from the page.** The ways to show someone the dashboard were a
  `viewer` account (a password to invent and hand over) and `CASEBROKER_READ_TOKENS` (one shared secret in
  the host's environment, in the query string, with no name, no expiry and a redeploy to take it back).
  An admin now makes a link in **Settings ▸ Sharing** (or the share button in the header, or in an open
  case, which makes the link open on that case): for a named person, for a day to a year or until revoked,
  then **Copy link**, **Email it** or **Share…**. The holder needs no account and sees what a `viewer`
  sees; every mutating endpoint answers `403` "this is a read-only link", and the identity endpoints refuse
  it. The token rides in the URL's **fragment** and is traded for an HttpOnly cookie at once, then taken out
  of the address bar and the history entry; only its hash is stored, so it is shown once; and it is checked
  against the database on every request, so **Revoke** ends it on its holder's next click. The list says
  when each link was last used and how often it was opened; the label is the admin's note and is never
  shown to the holder. At most 50 are live; ended ones stay a month.
  - **`POST /v1/shares`**, **`GET /v1/shares`**, **`DELETE /v1/shares/{id}`** (admin) and
    **`POST /v1/auth/share`** (public, throttled to 25 unknown tokens per address in 5 minutes; `410` for a
    link that expired or was withdrawn, saying which). A link's token also reads as a bearer, so a script
    can be given one. Someone already signed in who opens a link keeps their login.
  - **`/v1/auth/state`** carries `share` (when the link ends) and `role: viewer` for such a visitor, and
    **`/v1/whoami`** says `auth: share`; **`/v1/auth/logout`** clears the link's cookie as well.
  - New table **`share_links`** (schema 8). The old **Copy read-only link** button now appears only on a
    broker that has `CASEBROKER_READ_TOKENS`.

## [0.36.2] - 2026-10-08

## [0.36.1] - 2026-10-08

## [0.36.0] - 2026-10-08

### Added
- **The case page draws the residual curves of a CFD solve.** The Solve card showed the newest
  residual of each field and nothing else, which cannot tell a direction that fell three decades
  from one that has sat at 1e-3 for an hour. It now draws a log-scale chart per wind direction
  (a line per field; a picker for the direction, running or finished, with its verdict; a toggle
  per field; a crosshair that reads every field at an iteration), above the table of latest
  numbers, and only on a CFD case -- a Radiance surface-temperature case has no solve to plot.
  The chart redraws in place while a node is still extending it, every 30 s like the rest of the
  record, and stays readable on a phone.
  - **`GET /v1/cases/{id}/residuals`** answers which directions have a curve and the series of
    one (`?direction=`, else the one reported most recently).
  - **Telemetry kind `residuals`** carries it from the node: one direction's initial residual
    per field at up to 1,000 iterations (a node decimates a 2,000-iteration solve to ~160, keeping
    the worst of each stretch). Unlike every other kind it is kept PER DIRECTION in its own table
    (`case_residuals`) rather than as the latest of its kind: a case has 32 of them, which the 16
    kinds and the 32 KiB per kind could not hold, and `GET /v1/cases/{id}` stays small. It is
    cleaned on the way in (four significant digits; `nan` is `null`; iterations that go backwards
    -- a numerics-ladder rung restarting the direction -- are cut to the last run) and a malformed
    record is `422`.
  - **A node that sends no series still gets a coarse curve.** The broker adds the newest
    residuals of every `solve` report to the current direction's series (`source: "reports"`: at
    most a dozen points an hour, drawn with a dot each and labelled as assembled from reports),
    so the chart works on the running fleet the moment this broker does, before any node updates.
    A series a node sent is never added to by a report, and replaces one made of reports.
  - **Lifecycle.** A fresh claim deletes the curves of the attempt before, except for a direction
    the case still holds a part for (the next node takes its result over, so keeps the curve that
    made it); a new mesh, `casebroker parts reset` and a purge delete them all.

## [0.35.1] - 2026-10-08

### Added
- **`scripts/ice_workers.sh` queues E3D nodes on PACE ICE.** `chain N` submits N 8-hour shifts that
  each start when the last has ended (one worker at a time; the next picks up the case the last
  released, from the broker's mesh and finished directions), `parallel N` submits N at once, `lanes L N`
  both. The job is `slurm/ice_e3d_node.sbatch`, which runs the E3D binary alone (no repo, no Python)
  through `slurm/podman-pace.sh`; `slurm/submit_workers.sh` is the cluster side. A job whose
  predecessor ended in under 15 minutes starts no worker, so a broken setup cannot run a whole
  chain of jobs that lease cases to fail them. Setup and the traps (mpirun as root, node-local
  scratch): `docs/pace-hpc.md` section 8.

## [0.35.0] - 2026-10-07

### Added
- **A node can backfill the pedestrian field of a case it finished.**
  `PUT /v1/cases/{id}/fields/{direction}/backfill` takes the umag/1 field of a DONE case that has
  none for that direction -- finished by a build from before fields went to the broker, or whose
  field did not get through -- read by the node from the archive still on its disk. No lease; a
  machine may send it for a case it completed or a direction it reported, never over a field the
  case has (a solve's own is never replaced), and the event says it was backfilled. The answer to
  `POST /v1/parts/wanted` lists each case's stored fields (`fields`), so the node's sweep of its
  done folder sends the rest: "The broker holds no field for this case" goes away for every case
  whose archive still carries its pedestrian surfaces (Eddy3D nodes since #935).

## [0.34.0] - 2026-10-07

### Added
- **`POST /v1/parts/wanted`: which parts of these cases the broker would still take.** A node
  sends the case ids it holds archives of (its done folder, up to 500 a call) and gets back, per
  case the broker has, every part it knows the content of and does not hold yet -- each reported
  part, and a done case's archive by its completion's hash -- of a kind it keeps, mesh first. The
  node sweeps its done folder with it at start, after every case and after an outage, so parts that
  reached nobody (shipped before the store existed, or while the broker could not be reached) go up
  in bulk the next time it can; each is checked against the same hash on arrival as any upload.

## [0.33.0] - 2026-10-07

### Added
- **The wind-field view shows the site's trees in green.** Where the Meta/WRI canopy model has
  crowns of 2 m or more, the pedestrian field is covered in a see-through green with a solid green
  edge, from the same `/footprints` canopy grid the Site Geometry panel draws (one request serves
  both). The edge is traced midway between canopy and bare cells, so it is as fine as that ~21 m
  grid and no finer; a clearing inside a wood stays a hole. The field under a crown is air the
  solve computed (the crowns are porous), so it shows through, and a *trees* toggle beside
  *arrows* takes the green off to read it bare. The tooltip gives the canopy height under the
  pointer. The legend says whether the
  crowns were in THIS solve (`trees_modelled`, which the node records): a case solved without
  trees still shows them, labelled as drawn for reference only, because otherwise a tree over
  a v5 field would read as the reason the wind is slow there.

## [0.32.0] - 2026-10-07

### Added
- **Ask the stored wind field questions without downloading it.** The broker has held every
  finished direction's |U| at 1.75 m since 0.24.0, but only as whole fields: a megabyte each, 32
  a case, about 160 GB for the campaign. Now:
  - **Every field is summarised when it is stored**: `n_valid` (cells with air), `umag_mean`,
    `umag_min`, `umag_p05` .. `umag_p99`, `umag_max`, as `case_fields` columns, on
    `GET /v1/cases/{id}/fields` and a case's `fields`. Fields stored before get them in a
    background pass when the broker starts.
  - **`GET /v1/fields`** finds fields across cases by what the case is (recipe, LCZ, split, city,
    state, label, case, direction) and by what the field holds: `where=vr_p95>=1.2&where=deg<90`,
    `sort=-umag_p99`. Every statistic also comes as U/U_ref (`vr_*`). It reads no field.
  - **`GET /v1/cases/{id}/umag?lat=&lon=`** (or `x`,`y` in site metres): |U| and U/U_ref at one
    point, per direction -- a speed rose of a street corner. Bilinear, with nodes inside a
    building left out. Reads 16 bytes of each field.
  - **`GET /v1/cases/{id}/umag/stats`**: the same statistics over a box or a disc, with the share
    of the region's air above any threshold (`above=5`, `above_vr=1.2`). Reads only the rows the
    region spans.
  - The arithmetic is `casebroker/umag.py`; points are placed by the same site frame the node
    builds the case in. A field stored gzip-wrapped (before 0.28.0) is read whole instead, with
    the same answers. See docs/protocol.md, "Asking the wind field".

## [0.31.0] - 2026-10-06

### Added
- **`scripts/move_recipe.py` moves a whole queue to another recipe.** `POST /v1/cases/respec`
  selects by case id or failure text, never by recipe, so moving a queue meant scripting the paging
  by hand. The script takes the first page of the old recipe's PENDING cases, moves it, and repeats
  until none is left; a leased case is never selected and finishes under the recipe it was leased
  as, a done one keeps its result. Batches of 100 with a pause, a dry run of the first batch by
  default, `--post` to move, and it stops on a pass that moved nothing.

## [0.30.1] - 2026-10-06

### Fixed
- **The CLI, `casebroker repro` and the scripts send a User-Agent of their own.** A proxy in front
  of a broker may refuse urllib's default, `Python-urllib/3.x`, outright, and then every urllib
  client here failed before the broker saw the request: the CLI's status, releases and fleet
  reports, `casebroker repro`, `scripts/admit_thermal.py` and `scripts/report_receipts.py`. They now
  send `casebroker/<version>` (`casebroker.USER_AGENT`). The node worker uses httpx and was never
  affected.

## [0.30.0] - 2026-10-06

### Added
- **The frontal area index, per wind direction.** Eddy3D nodes now report λf -- the façade
  a wind meets, projected across it, per unit of the core's plan area (Raupach 1992;
  Grimmond & Oke 1999) -- for each of the 32 bearings of `z0_by_direction`, in the site
  telemetry and the completion metrics (`urban_form.lambda_f_by_direction`). The pedestrian
  fields are solved per direction, and until now every urban column was the same for all
  of them. Every field record (`GET /v1/cases/{id}` and `GET /v1/cases/{id}/fields`)
  carries `lambda_f` for the direction it was solved for, matched by angle, `null` where
  the site report has none; the wind-field viewer shows it beside U_ref. `/v1/dataset` and a
  case's `percentiles` rank the extremes, `lambda_f_min` and `lambda_f_max` -- not the mean
  over directions, which is `vr_exposed`/π and already a column. Cases built before the
  node computed it have none; only re-fetching their buildings can give it them.

## [0.29.0] - 2026-10-06

### Removed
- **Syncthing.** The broker is no longer the rendezvous for a Syncthing master: `GET`/`PUT
  /v1/syncthing`, the dashboard's *Syncthing master* panel and the `syncthing_id` a node reported
  with every lease are gone. Every part of a case now goes to the broker's own part store
  (`CASEBROKER_PARTS_DIR`, 0.28.2), the only copy that leaves a node. A node from before still
  leases: `syncthing_id` is ignored like any unknown field, and to it the 404 reads as "no master".
  The `syncthing_master` and `syncthing_folder` settings are deleted on the next connect, like the
  notifier's before them; `workers.syncthing_id` is no longer in the schema, and a database that has
  the column keeps it, unread (the reconciler only ever adds). The runner script no longer asks a
  Syncthing to scan (`WIND_SYNCTHING_*`), and `bootstrap_worker.ps1` has no Syncthing step
  (`-MasterDeviceId` and `-SkipSyncthing` are gone).

### Changed
- **A case another node started goes only to a node that can fetch its mesh from the broker**
  (`can_continue_from_broker`), and only while the broker holds that mesh. `can_continue: true`
  meant "can fetch it from the Syncthing master" and no longer counts: a node from before was
  handed such a case, waited 30 minutes for a master that no longer offers meshes, and gave it
  back, again and again. A node that says neither is from before parts and is handed anything, as
  before; a node resumes its own case regardless.
- Docs follow: `docs/fleet.md` "Where a finished case goes" replaces "Getting archives to the
  master"; the release share is a folder on the node (`docs/releases.md`, and Eddy3D's
  `scripts/node-update` for a machine that builds `dev` itself); custody's `location` is `broker`
  or `master` (an operator's copy); the self-hosted capacity notes say what a full store now costs.

## [0.28.5] - 2026-10-06

### Fixed
- **Reloading the dashboard no longer moves the page.** Its first-load skeletons guessed at a shape
  -- seven one-line stat cards, 41 px table rows, two fleet cards -- and every miss moved what sat
  below it when the answer landed. Each answer now records what it drew (row counts and heights, the
  stat grid's and fleet strip's heights, the header badge's words, the progress and ETA lines with
  their digits zeroed) in `localStorage`, and the next load at the same window width takes that
  shape; nothing that names a case or a worker is kept. Measured in headless Chrome against a seeded
  broker with ~350 ms round trips, at 1920, 1280, 768 and 375 px wide, at the top of the page and
  scrolled to the fleet or the case table: every reload now scores a cumulative layout shift of 0,
  where it scored 0.004 to 0.42. The worst were a 768 px window, whose header wrapped onto a second
  row and back as the badge changed width (the whole page dropped 48 px and came back up), and a
  phone reloaded at the fleet panel, which dropped 125 px. Also: skeleton rows are as tall as the
  real ones (45 px, not 41), so a first load with nothing remembered shifts less too (0.019 to
  0.011); the progress bar is drawn at its widths on arrival rather than grown into them; the header
  badge keeps the auth mode that `/v1/status` does not carry, instead of losing it a moment after
  `/healthz` drew it on every load and refresh; and the connection pill keeps one width from
  "connecting…" to "connected".

## [0.28.4] - 2026-10-06

### Fixed
- **The concurrent-footprints test read the real canopy raster.**
  `test_concurrent_opens_of_one_case_share_one_building_query` replaced the building and terrain
  reads but not `footprints.canopy`, so each run fetched the Meta/WRI canopy COG from S3 once the
  fake building read was released. On a slow network that outlasted the 10 s joins, and the test
  failed as `KeyError: 'first'` (3 of 5 local runs on 2026-10-06, 15-20 s each); with no network the
  read is `unavailable`, which is never cached, so the second request queried again. The canopy
  read is replaced like the others, and the test asserts both requests finished before reading
  their responses, so a slow layer now fails by saying so. 20 of 20 runs pass in 0.52 s -- the
  test's own 0.5 s wait -- including under a sandbox that kills the process on any outbound
  connection.
## [0.28.3] - 2026-10-06

## [0.28.2] - 2026-10-06

### Added
- **The broker can hold the cases themselves** (`CASEBROKER_PARTS_DIR`): a node uploads each
  part -- the mesh, every finished direction, the archive -- in chunks of at most 64 MiB (under
  Cloudflare's 100 MB a request), resumable at the offset the broker says it stands at, and the
  content must hash to what the node reported for the part. The parts are files named by their
  sha256 (`casebroker/partstore.py`), not database values: a campaign case is ~8.5 GB, which in
  Postgres would be written twice, dumped nightly, and capped at 1 GB a value. The database
  records which parts the broker holds (`case_blobs`); a case whose archive and every reported
  part are held gets its archive receipt at location `broker`, so `/v1/custody` counts it as
  stored. A part is fetched back with byte ranges (`GET .../parts/{part}/blob`), and the parts
  on a lease say `at_broker`, so a node continuing a case can take the mesh from the broker.
  Limits keep the store from crowding out the server: `CASEBROKER_PARTS_MAX_GB`, a reserve of free
  space (`CASEBROKER_PARTS_RESERVE_GB`), and which kinds to keep (`CASEBROKER_PARTS_KEEP`);
  past them a node is told 507 or `declined` and keeps shipping to the Syncthing master.
  `/v1/storage` reports the store, `/healthz` whether there is one. A lease may say
  `can_continue_from_broker`: a node without a Syncthing master is then still handed a continued
  case whose mesh the broker holds. No node uploads yet: the Eddy3D side is separate.
- `scripts/part_sizes.py`: where a part archive spends its bytes, by kind of file.
## [0.28.0] - 2026-10-06

### Changed
- **Pedestrian fields are stored uncompressed.** `PUT /v1/cases/{id}/fields/{dir}` takes the
  umag/1 container gzip-wrapped (every node so far) or not, and keeps it plain; `sha256` and
  `bytes` describe what is stored. Measured on the campaign's fields: gzip saved 13%, Postgres's
  lz4 0%. Kept plain, a field reads in place -- `numpy.frombuffer`, or one cell straight out of
  SQL with `substring()` -- and on Postgres the column is `STORAGE EXTERNAL`, so no write spends
  CPU trying to compress it. Rows stored before stay gzip-wrapped; readers tell by `1f 8b`.
  No node change is needed. Schema version 7.

### Fixed
- **A gzip stream that inflates past any field is refused while inflating.** It used to be
  inflated in full and measured afterwards: 64 MB of gzip can be gigabytes.
- `GET /v1/cases/{id}/fields/{dir}` revalidates with a weakened ETag too.
## [0.27.3] - 2026-10-06

### Changed
- **The dashboard loads from Cloudflare's edge.** The app splits `dashboard.html` when it first
  serves it: the script and style become `/assets/dashboard.<sha>.js` and `.css`, named by their
  content and served `immutable` for a year, and the page that remains is ~44 KB. Measured
  against the server deployment, every load had moved all 461,050 bytes from the server to Cloudflare
  uncompressed, and none of it could be cached. The file in the repository is still one file.
- **The app compresses its own responses**: the dashboard shell and assets precompressed, JSON
  and GeoJSON through gzip level 6. Field blobs (float32, which gzip takes only to 87%) are left
  alone.
- **Revalidation works through Cloudflare.** The shell carries a weak ETag, which is what
  survives Cloudflare, and also answers `If-Modified-Since`, the validator Cloudflare was seen to
  pass through. `Last-Modified` is when the running process built the page, so a rollback to an
  older file cannot be answered "not modified".

## [0.27.2] - 2026-10-05

### Changed
- **The broker runs on the self-hosted server now; Render is retired.** The `deploy-smoke-test` job,
  which triggered and checked a Render deploy, is gone with the service. `deploy-check` is the
  production deploy check: it waits for `$BROKER_URL/healthz` to report the pushed commit.

## [0.27.1] - 2026-10-04

### Fixed
- **The self-hosted broker crash-looped on connect.** `db.py` requires TLS unless the DSN names an
  `sslmode`, and the project's Postgres has none; the compose DSN now says `sslmode=disable`. The
  connection stays on the project's Docker network.

## [0.27.0] - 2026-10-04

### Added
- **Self-hosted deployment on the self-hosted server** (`deploy/self-hosted/`). Postgres and the broker run
  as one Docker Compose project; the host's reverse proxy fronts it at `<broker-host>`.
  The README there is the runbook, including moving the campaign off Supabase.
- **CI publishes the image to GHCR** (`publish-image`): every push to `main` that passes the suites
  and the image smoke test pushes `ghcr.io/sustainableurbansystemslab/casebroker:latest` and
  `:sha-<sha>`. Watchtower on the server pulls it; `deploy-check` then waits for `/healthz` to
  report that commit. It is skipped until the repo variable `BROKER_URL` is set.
- The image takes a `CASEBROKER_COMMIT` build arg, so `/healthz` names its commit off Render too.

## [0.26.1] - 2026-10-01

### Changed
- **`scripts/admit_thermal.py` links each thermal site to its v6 wind case.** The pending v4
  cases move to `cyl-1008/of12-v6` (respec), which leaves each site with a quarantined v4 case
  pointing at a pending v6 one. The script now takes one wind case per site, the newest recipe's,
  and leaves the moved ones out, so no site is proposed twice or linked to a parked case.
- `--priority` sets the thermal cases' lease order (default 200, after the wind cases at 50).

### Fixed
- **An `E3D climate-index find` that printed nothing is an error, not "no station".** Before Eddy3D
  #964 a station without statistics among the nearest 300 made `find` exit 1 with empty output,
  and the script read that as no TMYx station for every site: a `--post` run would have admitted
  nothing and said only "skipped". Exit 1 with `[]` is still "no station".

## [0.26.0] - 2026-10-01

### Added
- **Custody: what has ARRIVED, kept beside `state` and never in it** (DOMAIN.md, "Custody").
  `done` is the node's word; whether its archive reached the Syncthing master intact, and
  whether every direction's pedestrian field reached the database, was nowhere. Two dev-built
  nodes had just finished directions against a broker that did not take fields yet.
  - `case_artifacts`: one receipt per (case, artifact, location), written by the holder that
    checked it. `POST /v1/cases/{id}/receipts` (write scope, no lease) records an archive on the
    master; a sha256 other than the one the node reported at completion is refused (409, a
    corrupted or different archive), as is a case that is not done. A field's receipt is its
    `case_fields` row.
  - `GET /v1/custody` lists the done cases still missing their archive or fields (expected:
    the case's telemetry `solve.directions_total`, else `mesh.directions`; none for thermal),
    oldest first, with `older_than_hours` to leave out what may still be syncing, and counts
    `done`, `stored`, `missing_archive` and `missing_fields`. `GET /v1/cases/{id}` carries
    `receipts`.
  - `scripts/report_receipts.py` runs on the master: it hashes only what `/v1/custody` lists,
    and only a case whose archive and every part its manifest names are present and verify.
  - The dashboard's storage drawer shows custody beside the bytes, with the oldest cases still
    missing something.

## [0.25.0] - 2026-10-01

### Added
- **The broker holds the pedestrian wind field itself.** Every other artefact of a
  case lives on the Syncthing master and the broker records where; the published
  field -- |U| at 1.75 m above grade on the 2 m grid over the 1008 m core, per
  direction -- is what the campaign is for, and at about a megabyte a direction it
  fits the fleet's own database now that it is no longer a 500 MB plan (Patrick,
  2026-09-28: a 6 TB Postgres on the server). `case_fields` (one row per case,
  direction and height; the blob is the node's `umag/1` container, stored verbatim:
  gzip of `"UMAG" | u32 version | u32 header length | header JSON | float32 LE
  nx*ny`, NaN inside a building), `PUT /v1/cases/{id}/fields/{direction}?lease_id=`
  from the node the moment a direction is solved (lease-gated as /v1/parts; 413 past
  `CASEBROKER_FIELD_MAX_BYTES`, 422 for a blob that is not a field, with what is
  wrong with it named), `GET /v1/cases/{id}/fields` (the records, no bytes; also on
  the case record as `fields`) and `GET /v1/cases/{id}/fields/{direction}` (the blob,
  strong ETag, a day of cache). The header fills the columns a browser filters and
  sorts by -- grid, height, angle, coverage, U_ref, the 99.9th percentile of |U| --
  so they cannot disagree with the bytes.
- **Dashboard: the field viewer reads the broker first.** A done case's panel asks
  `/v1/cases/{id}/fields` and fetches each direction as it is looked at: exact values
  under the cursor (a `.wfld` carried a byte), one colour scale across every
  direction of the case from the listing's percentiles, no arrows (|U| only). The
  wind-field source and the open-from-disk box remain for cases that have no field
  there -- a node built before this, or a case backfilled from its archive.

### Changed
- `scripts/serve_fields.py` and the `.wfld` are now the fallback, not the path.

## [0.24.1] - 2026-09-29

0.24.0 below is PR #40. It was merged into the stacked branch of #39 seven seconds
after #39 reached `main`, so it never reached `main` or production; it ships with
this release. This release moves the thermal recipe to v2 before a single case of
v1 was admitted.

### Changed
- **The thermal recipe is `surf-1008/rad6R0P2-fft-v2`.** v1's sun matrix was built
  without `gendaymtx -d`, so every sun also carried the whole Perez sky and the direct
  term re-counted about 2.6 % of each sensor's diffuse sky: about 1.1 % of total
  irradiance on open ground, about 30 % of "direct" on a north wall (Eddy3D PR #960).
  `irradiance.npy` and `t_surface.npy` change, so it is a new version, not an edit.
  - `docs/thermal.md` has a Versions section, a Sky row naming the three `gendaymtx`
    matrices, and the manifest's and telemetry's `radiance.gendaymtx` (sky, sun,
    direct-sky flags) that a v2 node records.
  - v1 is withdrawn. On 2026-09-29 production held no v1 case in any state and no
    worker had declared it, so nothing is retired.
  - `scripts/admit_thermal.py` posts v2, and refuses to post while a case of a
    withdrawn version is still pending or leased, so two versions are never produced
    side by side.

## [0.24.0] - 2026-09-26

### Added
- **The campaign can be seen one recipe at a time.** Until now every recipe was a CFD
  wind recipe and everything was pooled. The Radiance surface-temperature recipe
  (`docs/thermal.md`) is a different training set with a different throughput: an hour
  a case where CFD takes days.
  - `GET /v1/status?recipe=` scopes the counts, the splits and the ETA. `by_recipe`
    always lists every recipe's states.
  - `GET /v1/cases?recipe=` filters the case browser.
  - `GET /v1/dataset?recipe=` answers for one recipe's cases, from the same cached pass.
  - A case's percentiles now rank it among its own recipe. Pooled, every thermal case
    sat at the bottom of the run-time distribution.
  - The dashboard has a recipe selector beside the ETA that scopes all four. It is hidden
    while the campaign holds one recipe.
- **The thermal recipe's phases are stages, with an ETA.** `scene`, `trace` and `surface`
  are stages. `trace a/b chunks` counts chunks finished, as `dirs` does, and drives the
  ETA. The dashboard labels them "Radiance" and "Surface temperatures".
- **A thermal case's page shows its own report.** A "Surface temperatures" card, from
  `telemetry.thermal` and `metrics.t_surface`, replaces Mesh & Solve. The pedestrian-wind
  viewer is hidden, and the map link draws the sensed core with no mesh domain.
- `docs/thermal.md`: the contract a node that runs the thermal recipe follows (recipe,
  spec, progress, telemetry, metrics, archive, exit codes).
- **`scripts/admit_thermal.py` admits the thermal pilot.** It puts a thermal case beside wind
  sites, spread across LCZs and then across cities.
  - Each case's weather is chosen at admission and written into its spec: the nearest
    whole-record TMYx station in Eddy3D's climate catalogue (`E3D climate-index find`).
  - It runs dry by default, and with `--post` it posts in batches of 25.
  - It refuses to post while workers that declare no recipes would be handed thermal cases.
  - `--any-state` samples wind sites that aren't finished. The campaign had 2 finished
    sites of 5,000 when the pilot was set up.

## [0.23.0] - 2026-09-26

### Added
- **The campaign names the recipes a worker that declares none may take.** This is
  `undeclared_recipes` in the release policy, set from the dashboard or with
  `PUT /v1/releases/policy`.
  - Such workers predate recipe declarations and were built for the wind campaign:
    casebroker's worker behind `run_case.sh`, or an E3D node started with `--runner`.
  - The Radiance surface-temperature recipe is the first that isn't CFD. Such a worker
    handed one gives it back with exit 69 and stops, which ends a PACE allocation.
  - Unset, these workers take any recipe, as before; `[]` hands them nothing. Set it to
    the wind recipes before posting a recipe of another kind.

## [0.22.1] - 2026-09-26

### Fixed
- **Reopen writes a batch in a few statements, not two per case.** It holds the lock that
  every lease, heartbeat and `/healthz` ping waits on, and each statement is a round trip
  to Supabase, about 80 ms from production. Refunding COD-358-21's 663 cases in one call
  (2026-09-26) meant about 1,300 round trips. The broker answered nothing for well over a
  minute, the call came back 502, and nothing was applied: the broker went down
  mid-transaction. A batch is now a select, an update and one insert per 500 cases. The
  refund was then done in batches of 25.

## [0.22.0] - 2026-09-25

### Added
- **A worker that fails case after case is drained.** When one worker fails five
  different cases within ten minutes, the broker drains it. It gets no new case at its next
  lease, can still resume its own, and stays drained until an operator undrains it. The
  reason shows on the dashboard's Drained badge and in the node's log. A healthy node fails
  a few cases a day. On 2026-09-26 COD-358-21's disk filled, and its node failed 663 cases
  in 38 minutes, one every four seconds, charging each an attempt. A stopped Docker daemon
  (COD-PKAST-7865, 09-19) and leftover processes (COD-359-38, 09-23) caused the same kind
  of burst.
  - `CASEBROKER_FAIL_BURST_CASES` (default 5) and `CASEBROKER_FAIL_BURST_SECONDS` (default
    600) tune it; 0 cases turns it off.
  - Only the broker sees the rate, so this works for every node build already in the field.
  - A lease-time "attempts exhausted" quarantine does not count against the worker it
    names; that worker has usually just died. An undrain starts the count over.
- **`POST /v1/cases/reopen?include_pending=true` refunds pending cases as well.** Reopen
  reached only quarantined cases, but a broken machine leaves mostly pending ones at 1 of 3.
  None of COD-358-21's 663 were in reach. With the flag, a matching pending case gets its
  attempts reset and its error cleared.
  - It needs `error_contains` or `case_id`, and answers 422 without one.
  - A case leased again since is running, and keeps its attempt.

## [0.21.3] - 2026-09-25

### Fixed
- **A case whose attempts ran out on expired leases shows up in the error report.**
  When the last attempt ended because the node died or went dark, there was no failure
  text to record, so the quarantine left `last_error` empty. `/v1/errors` and *Copy all
  errors* list only cases that carry one. On 2026-09-24 that hid two cases:
  v2-00b8665f5c6ecefe, whose node was replaced mid-solve, and v2-0082073ee09f09f9, whose
  machine went dark. The broker counted 7 quarantined while the report showed 5.
  - Such a quarantine now records why. The first line is the same for every such case,
    so the report groups them.
  - The second line names the worker whose lease ran out and the one that found it.

## [0.21.2] - 2026-09-24

## [0.21.1] - 2026-09-24

### Changed
- The dashboard's worker fleet table no longer shows the Done and Failed columns. The broker
  still counts both (`cases_done`, `cases_failed` in `/v1/status`).

## [0.21.0] - 2026-09-24

### Added
- **Move cases to another recipe**: `POST /v1/cases/respec`, and a card beside Reopen
  on the dashboard's campaign tab. v2-00ed64225d4979d7 fails under
  `cyl-1008/of12-v4` on every machine and meshes under `of12-v5`. Before this, the
  only way to say so was to edit the database; a reopen just handed the case to the
  next v4 node to fail again.
  - The site is admitted again under the new recipe as a **new case**, because a
    case id is a function of site and recipe. The old case is parked in quarantine
    with a pointer to it.
  - Only nodes declaring the new recipe are handed it. Its new id means no node can
    resume the old recipe's mesh as it.
  - `GET /v1/cases/{id}` shows the link both ways (`moved_to`, `moved_from`), and so
    does the case panel.
  - A leased case is left to its node, and a done case keeps its result. A recipe
    nobody declares is refused as a typo.
  - `dry_run` by default, and `limit` bounds the writes, as for reopen.

## [0.20.1] - 2026-09-24

### Fixed
- **"Copy all errors" shows the stops the broker forgave, and a machine giving a case
  back.** The per-attempt history listed failures and quarantines only, so a refunded
  time-limit stop and a node's "node cannot run cases" release left no trace in it. On
  2026-09-24, `v2-000c178c579bf034`'s snappy ran out of its 120 minutes on `cod-358-21`
  five times in ten hours. Three of those stops were refunded, and the export listed one
  failure on that machine: a loop that read as a single timeout. Both kinds of release now
  appear in the history, as `released`, with the reason the broker stored. An ordinary
  release, such as a preemption or a node stopping for an update, stays out.

## [0.20.0] - 2026-09-24

### Added
- **A case outlives the machine solving it.** Nodes report every part they ship
  (`POST /v1/parts`: the mesh, and each direction with the mesh it was solved on and its
  verdict), and the next lease of the case carries them (`parts`). The node that takes it over
  continues on the same mesh, fetched back from the Syncthing master, and solves only the
  directions not yet shipped.
  - One case is never answered on two meshes: a direction reported against another mesh is
    refused, and a new mesh drops the old one's parts (`parts_reset` event).
  - `GET /v1/syncthing` lists `continuations`, the meshes the master should offer through its
    `<folder>-mesh` folder right now.
  - A lease with `can_continue: false` (a node without Syncthing) is not handed a case that has a
    mesh on record.
  - `GET /v1/cases/{id}/parts`, and `DELETE` (admin) / `casebroker parts reset <case>` for a
    master that is gone for good.

## [0.19.0] - 2026-09-24

### Added
- **Cases shipped in parts read back as one.** An Eddy3D node now ships the mesh the moment
  meshing passes, and each direction the moment it is finished, instead of holding everything
  until the last direction (COD-359-38 was switched off with 7 of 32 directions solved, and they
  were lost). `casebroker.archives` finds a case's parts beside its archive, unpacks them together
  and says whether a case is complete, waiting for parts, or partial.
  - `casebroker archives <done>` lists every case in the master's done folder with its state;
    `--state partial` shows what stopped nodes left behind, `--verify` hashes each part against
    the manifest.
  - `scripts/backfill_pedestrian.py` unpacks a case's parts along with its archive.

## [0.18.0] - 2026-09-23

### Added
- **The broker is the Syncthing rendezvous.** Finished archives reach the master over
  Syncthing only between devices that know each other's ID. That meant pairing by hand, on
  both sides, for every machine, and on 2026-09-23 no remote machine had ever been paired.
  - An admin names the master once: dashboard, Settings → Machines → *Syncthing master*, or
    `PUT /v1/syncthing`.
  - Each node reports its own device with every lease (`syncthing_id`).
  - `GET /v1/syncthing` gives a node the master to pair with, and gives the master the exact
    list of worker devices to accept.
  - Device IDs are normalised, and a malformed one is refused on `PUT`. On a lease it is
    ignored, since a lease never fails over it.

## [0.17.21] - 2026-09-23

## [0.17.20] - 2026-09-23

## [0.17.19] - 2026-09-23

### Fixed
- A failure report whose error text holds NUL characters no longer answers
  HTTP 500 on Postgres. `wsl.exe` writes UTF-16, which a node reads as text
  with a NUL after every character; Postgres TEXT refuses U+0000, so the
  failure was never counted and the node leased the same case again at the
  same attempt. The Postgres shim now drops NULs from every string parameter.

## [0.17.18] - 2026-09-23

### Fixed
- **A case a machine just failed goes to a different machine first.** The failing worker
  asked for work at once, and the failed case was first in the queue, so a case's three
  attempts were three tries on one machine within minutes. On 2026-09-23 every quarantine in
  the campaign had been spent that way:
  - `v2-00ed64225d4979d7` on cod-359-40-2 at 18:37, 18:44 and 18:51;
  - `v2-0057457805ddf4bf` three times on cod-359-38 inside one minute;
  - `v2-00427078fdfaa380` three times in six minutes on cod-358-21, and three more after a reset.

  For `CASEBROKER_FAIL_COOLDOWN` (12 h) after a failure, no worker on that host is handed the
  case again, as a fresh lease or a resume. Any other machine can take it. Refunded stops are
  exempt, so the checkpoint's machine still continues them.

## [0.17.17] - 2026-09-23

### Fixed
- A case whose lease was stale-released (48 h unreclaimed) no longer shows its
  dead run's stage as still running: the stage ends at the last line its worker
  sent.

## [0.17.16] - 2026-09-23

## [0.17.15] - 2026-09-23

### Fixed
- **Dashboard: a case ID could push its table row wider than one line.** The Case ID
  column now clips with an ellipsis and shows the full id on hover; the copy button
  still copies the untruncated id.

## [0.17.14] - 2026-09-23

### Fixed
- **Dashboard: the case detail panel had no solve ETA.** The Workers table already showed a
  lease's estimated finish time beside its progress bar; the detail panel only showed the age
  of the last progress line. `get_case()` now carries the same per-lease estimate and the
  panel renders it under Progress.

## [0.17.12] - 2026-09-23

### Fixed
- The *Queued (SLURM)* tile gave a stale report's age in raw minutes ("last reported 21354
  min ago" for a 15-day-old ICE report); it now uses the dashboard's own `relTime` ("14d ago").

## [0.17.11] - 2026-09-23

### Fixed
- **A re-leased case's first progress line is recorded even when it repeats the last
  attempt's.** Heartbeats deduped against the case's last line from any attempt, so a node
  that opens every attempt with "solve 0/32 dirs · starting" and says nothing else for hours
  (every build before Eddy3D ae59812f) recorded nothing for the whole attempt: no current
  stage on the dashboard, and progress times read off the previous attempt
  (v2-003a9149ad953d85: leased 1.4 h, "line changed 7.1 h ago"). Dedupe is now per lease.
  A step-timeout refund is therefore judged on the attempt's own first line; the 3-refund
  cap is what ends an old build looping on one case.

## [0.17.10] - 2026-09-23

### Changed
- `docs/fleet.md`: change a Syncthing folder through the GUI or REST API, never by rewriting
  `config.xml`. On 2026-09-23 an XML rewrite turned the empty `encryptionPassword`s into
  whitespace, which Syncthing reads as a password, and the master and this box's worker
  connected and dropped every 20 s with nothing transferred. The per-machine checklist
  gains a fourth item: proof the master stays connected and reaches 100 % completion.

## [0.17.9] - 2026-09-23

### Fixed
- **A node's step budget running out is refunded like its case timeout.** Every node build
  before Eddy3D 00dfaba2 kills any single step at 240 minutes and gives the case up, and
  case_000 of a cyl-1008/of12-v4 case (it carries the warm-up) does not fit in 240 minutes
  even on 36 ranks: on 2026-09-23 three of nine leased cases had been charged for exactly
  that, one on its last attempt, with 5 of 8 live nodes still on such a build. `failed at
  step <name>: ... timed out after N minutes` is now refunded on the same terms as a case
  timeout (progress moving, at most 3 per case), with the evidence window reaching back by
  the step's N minutes -- builds before Eddy3D ae59812f say nothing new during a step.

## [0.17.8] - 2026-09-23

### Changed
- The node's richer solve line (Eddy3D ae59812f: `solve 0/32 dirs · case_000 iter 1594/2000
  · main, rung 2 (default)`) is pinned in both of this repo's readers -- the dashboard's
  progress grammar and the broker's ETA parser, which had no test of its own.

## [0.17.3] - 2026-09-23

### Fixed
- **Dashboard: a worker gone quiet is offline, not idle.** The fleet strip counted every
  worker without a lease as idle, so two machines unheard-from for 16 h read "2 idle"
  while the Workers table beneath called them Offline. It now counts them as offline,
  by the table's own 300 s rule.

## [0.17.2] - 2026-09-22

### Fixed
- `scripts/bump_version.py` crashed on a Windows console printing "→"/"✓" (cp1252),
  after it had already moved `pyproject.toml` and `uv.lock` but not `CHANGELOG.md`.
  It writes UTF-8 now.
- `casebroker worker setup` read `machine.env` in the locale encoding.
- The fast suite is green on Windows (697 passed): tests that read the dashboard
  without an encoding, fed bash to `cmd.exe` as a runner, or serialised 5000 levels
  of JSON past Windows' lower C recursion limit.

## [0.17.1] - 2026-09-22

### Changed
- docs/fleet.md: the Windows node now takes the pedestrian sample too (Eddy3D #935),
  proven on blueCFD against v2-0018a674321c0092 -- 45 s on 8 ranks, values within 2.3 cm
  of 1.75 m above grade, and no fluid under the terrain on the v4 cylinder.

## [0.17.0] - 2026-09-22

### Fixed
- **The pedestrian wind sample was empty.** The runner cut its `distanceSurface`
  from the mesh case's `ground.stl`, which is only what the land-cover roughness
  zones leave of the terrain -- on v2-000c178c579bf034, no triangle inside radius
  924 m, so nothing under the 1008 m core. A finished archive carried residuals and
  yPlus and not one pedestrian value, and the preview step skipped the missing file
  in silence. The runner now cuts against the builder's own terrain sheet
  (`<site>_terrain.stl`), cropped to the core, and refuses a surface that does not
  span it.

### Added
- **A pedestrian wind field per case.** U at 1.5 m and 1.75 m above grade on a
  regular 2 m grid over the core (504 x 504 points, every direction), read onto the
  grid from OpenFOAM's own surface values: `pedestrian/U.npz` + `meta.json` +
  `grid.json` in the archive, with every value's height above grade checked
  against the terrain. `runner/lib/ped_grid.py` and `runner/lib/ped_field.py`.
  Sampled `-parallel` on the decomposed case, as one surface per height: sampling
  the grid points themselves never finished (OpenFOAM 12's per-point cell search).
- **Completion metrics say whether a case has one**: `metrics.pedestrian` --
  `status` (ok / incomplete / no-grid), the worst direction's coverage, anything
  missing. Absent from a runner that predates it.
- **`scripts/backfill_pedestrian.py`**: the field for an already-finished case,
  from its archive alone (mesh + last time step), without re-solving. Regenerates
  a terrain sheet the archive lacks with `eddy3d-cli site-geometry` and refuses
  unless it matches the archived geometry report.
- **Dashboard: wind at pedestrian height.** A done case's panel shows its field:
  |U| or U/U_ref (the inlet log law at the same height), arrows, a direction
  slider (arrow keys), hover values. Read from `<source>/<case_id>.wfld` (Settings
  -> Preferences) or opened from disk; the broker stores none of it.
  `scripts/serve_fields.py` serves a folder of fields to it from the master.
- The archive now carries `terrain.stl` and `eddy3d-study.json` (exact angle and
  z0 per direction), and the preview PNGs are drawn from the gathered field.

## [0.16.1] - 2026-09-22

### Fixed
- **The runner no longer builds a domain with fluid under the terrain.** build-case
  turns a box domain to face each wind direction, and turned 45 deg the +/-1300 m
  box reaches ~1838 m, past the +/-1304 m terrain sheet, which then no longer seals
  the floor: on v2-1410516cea4c5d7b (fixed-box-1008/of12-v3) 64% of the core had
  mesh under the ground in all four diagonal directions. The runner also ignored
  the recipe, so it would have solved a cyl-1008/of12-v4 case on that box and
  archived it labelled v4. It now hands any case without its own domain back (exit
  69: released, attempt refunded, the worker stops) for an Eddy3D node, and refuses
  a spec whose box, turned, leaves the sheet (`runner/lib/domain_check.py`).

## [0.16.0] - 2026-09-22

### Added
- `casebroker repro <case_id> --e3d <E3D>` re-runs a production case on this
  machine through the whole node pipeline, against a throwaway SQLite broker that
  holds only that case, then triages it. `casebroker triage <study_dir>` names the
  known failure signatures in a study's logs: disconnected mesh regions, a DIC
  zero pivot, a snappyHexMesh that never finished, a diverged start, a death in
  iteration 1. Both come from v2-00697fb4542aa4c6, where two fixes followed the
  error text before a reproduction found 68 sealed cells.
- README: updating the nodes, and a step-by-step test of the auto-updater.

## [0.15.4] - 2026-09-22

## [0.15.3] - 2026-09-22

## [0.15.2] - 2026-09-22

## [0.15.1] - 2026-09-22

## [0.15.0] - 2026-09-22

### Added
- **Five things a case page and the fleet panel say now**, taken from how the
  Pollination cloud presents a run, in this broker's own words:
  - **What a build knows.** Per build, the recipes its workers declared, against
    what the queue holds (`knows`, `missing_recipes`, `queue_recipes` on
    `GET /v1/releases`). A fleet target that does not know a queued recipe is
    refused (409 naming the recipe and how many cases need it; `force` insists):
    every node on it would have refused those cases at the lease. The panel and
    `casebroker release list` say it per build.
  - **Stages.** `GET /v1/cases/{id}` carries the case's stages, read off its
    progress trail -- geometry, build-case, mesh, solve, gate, archive -- each
    with how long it took and its last line, `current` for a running case and
    `failed_in` for the stage the last failure landed in. The case page draws
    them, one row per attempt, and the failure box says "failed during solve".
  - **Pulling a case off its node.** `POST /v1/cases/{id}/cancel` (admin;
    `reason`, `park`): the node hears at its next heartbeat and stops, a late
    result is refused, the attempt is refunded, and the case is requeued or
    parked in quarantine with the reason. Two buttons on a leased case's card.
    The one deliberate release of a live worker's lease; who and why are in the
    trail.
  - **A failure names its stage and carries both streams.** The Python worker's
    failure text starts `runner exited N: during "solve 3/8 dirs · iter 412/2000"`
    and carries the last twenty lines of stderr AND stdout, labelled; it kept
    one or the other, so a runner that logged its stages to stdout and died with
    an empty stderr reported an exit code and nothing else.
  - **Labels.** A case may be posted with up to sixteen key/values
    (`"labels": {"campaign": "v2-pilot"}`); re-posting rewrites them. The browser
    filters by `label=key:value` (or `key`), rows and the case page carry them,


## [0.14.1] - 2026-09-22

## [0.14.0] - 2026-09-22

### Added
- **Every commit advances the version.** It had stalled a third time, at 0.5.0
  with a whole Unreleased section behind it: the CI check ran on pull requests
  only and this repo pushes to main. A pre-commit hook (`.githooks/pre-commit`;
  `git config core.hooksPath .githooks` once per clone) runs
  `scripts/bump_version.py --auto`, which moves PATCH unless the commit moves
  the version itself; CI checks a push commit by commit and the deploy waits
  for it. `/healthz`, `/v1/status` and the header badge carry the deployed
  commit (`RENDER_GIT_COMMIT`), so the number and the code can be matched.

 ## [0.5.2] - 2026-09-21
 
 ### Added


## [0.13.0] - 2026-09-22

### Added
- **Running a fleet update, from the panel or a terminal.** Beyond "point at a
  build", the things an operator did by hand or could not see:
  - **What each node says about its update.** `GET /v1/node/release` takes
    `state`; the Build column's badge behind a target now says WHY -- the
    node's own word ("the broker wants X and has no file on the share yet"), a
    rollback, nothing to fetch for its platform, or that it has never asked and
    so cannot update itself (a Python worker, an E3D.exe from before releases).
    Before, every worker read "→ NEW" and nothing said whether anything was
    happening.
  - **A target every platform can reach.** Setting a target, or a canary, with
    no file for a platform live workers run on is refused (409, naming the
    platform); `force` insists. The catalog lists `published` and
    `missing_platforms` per build.
  - **Promote, roll back, kill switch.** `POST /v1/releases/promote` clears a
    canary's override and sets the fleet's target in one call;
    `POST /v1/releases/rollback` returns to the target before (remembered as
    `previous_target`), and with `block: true` refuses the build being left to
    every node at its next lease. Buttons for all three on the panel.
  - **Stuck.** A worker behind its target longer than a switch at the chosen
    boundary should take (`stuck_after`: now 30 min, direction 4 h, case 12 h)
    is called stuck, with the age on its badge; the fleet summary counts them.
  - **`casebroker release register|target|promote|rollback|list`.** The catalog
    from a terminal or a CI step (`--password-stdin`), reading the
    `release.json` the E3D node build writes instead of pasting it.
  - **Rates and a mean.** Per build: unconverged and failure rates, mean wall
    seconds (from `wall_seconds` in the metrics, or the lease's age); the
    target's row says "worse than <previous>" when both have enough cases and
    it is.
  - **Delete guard.** A build that is the target, a canary's target, or what a
    live worker runs cannot be removed from the catalog (409 says which).
  - **Shared worker id.** A build flipping back and forth under one id -- an E3D
    node and a Python worker started from the same machine.env -- is recorded
    as `id_conflict`, audited as `shared-id`, and badged; every change of build
    is audited as `build-changed`.
  - **Panel copy.** A one-line fleet summary; who published each build, when,
    and its notes; commit and compare links on GitHub (`release_repo` in the
    policy); the `require_build` switch says how many workers it would refuse.
  - `docs/releases.md` (the loop, the badges, the guards, the endpoints);
    `docs/e3d-contract.md` rewritten around the E3D node. Schema version 5.


## [0.12.3] - 2026-09-22

### Fixed
- **The Python worker declares its build.** Every lease now carries `build`,
  `version` and `platform`, read once at start-up from `e3d version --json`
  (`--e3d`, default `$EDDY3D_CLI`), so a machine driven by `casebroker.worker`
  shows on the fleet table as what it runs and whether it is behind the target
  -- rather than as "undeclared", which was every one of them: the broker
  recorded a build with each lease and only the E3D node ever sent one. An e3d
  too old to answer (it prints a bare version and ignores the flag), or no
  `EDDY3D_CLI`, leases exactly as before and stays undeclared, which is the
  truth. Recipes are declared only by hand (`--recipes` / `CASEBROKER_RECIPES`):
  `run_case.sh` is its own contract, and a worker that took e3d's word for v4
  would carry v4 cases into a runner that builds v3 boxes -- the mislabelled
  archive, back again. A 426 (the campaign insists on a build, or blocked this
  one) now stops the worker with exit code 3 and the broker's reason, where it
  retried every `idle_backoff` seconds for the whole walltime and never logged
  what was wrong. On Windows the worker translates machine.env's MSYS spelling
  of `EDDY3D_CLI` (`/e/wind/bin/e3d.exe`, what run_case.sh wants) itself.


## [0.12.2] - 2026-09-22

### Added
- **The Node builds table says when each build was first seen.** Dated by whichever happened first: its earliest completed or failed case, or, for a build with no case yet, its earliest publish. Previously a build with neither had no date at all.

## [0.12.1] - 2026-09-22

### Changed
- **Site Geometry: the views' caption sits directly under the three views**
  and names them -- "Plan: the whole 2608 m domain, north up · Isometric: the
  core, heights ×3, relief ×3 · Elevation: looking north, true metres, vertical
  ×59" -- instead of "Middle ... Bottom ..." in the legend, which no longer
  pointed at anything once the views sat in a row.
- **The legend says each thing once.** One sources line (GlobalBuildingAtlas
  LoD1 (TUM) · GEDTM30 · Meta/WRI canopy · cached) replaces the bare source
  label and the provenance sentence that repeated it; the RMSE (1.5-8.9 m) sits
  on the uncertainty line it qualifies, with the count of buildings beyond ±5 m;
  "meshed as porous crowns, not solids" joins the trees line. Removed: the
  "N porous crown cells" note (a count of the 21 m preview grid, not of what is
  meshed), the "Height variance median" line (the σ median already says it) and
  the zoom hint (the buttons show it).
- The legend sits beside the views whenever a 300 px column fits next to them,
  and below them otherwise.

## [0.12.0] - 2026-09-22

### Changed
- **Site Geometry: the three views are one size**, 300 x 300 each. The side
  elevation was 168 px tall; it now fills a square like the plan and the
  isometric, so its vertical exaggeration roughly doubles (about x30 to x59 on
  a typical site) -- the caption quotes the factor, as it always did.

### Added
- **Zoom buttons on each Site Geometry view**: + and − zoom 1.6x about the
  middle of what is on screen, reset returns to the whole drawing; − and
  reset are greyed on the whole drawing and + at the 40x limit. Scroll, drag,
  pinch and double-click work as before.
- A zoomed view **survives the minute's auto-refresh**. The refresh rebuilds
  the open case's panel, and every zoom used to revert within a minute; each
  view's zoom is now kept per case and put back after the rebuild.

## [0.11.0] - 2026-09-22

### Added
- The case card's **domain ↗** link draws the site too: the buildings and the
  tree canopy from the same `/footprints` payload the Site Geometry panel
  draws, over geojson.io's street or satellite map, beside the domain, the
  core and the centre. Buildings are grouped into height classes (under 10 m,
  10-20, 20-40, 40 m and taller; blue, darker is taller) and footprints
  without a height are outlines; the canopy is the 2 m-and-taller cells of the
  canopy height raster, merged into rectangles, in three green height classes
  that carry the vegetation class the runner applies. The link is upgraded in
  place when the site geometry lands, so it never waits for the next refresh.
  The whole drawing travels in the URL: 83-144 KB for three measured campaign
  sites, loaded by geojson.io in Chromium and in WebKit (Safari's engine) up
  to a 743 KB, 4,950-building test. Past 900 KB the buildings are left out
  and the link says so, rather than handing the browser a URL it refuses. The
  JSON punctuation is no longer percent-encoded, which made each link about
  40 % shorter.

## [0.10.0] - 2026-09-22

### Removed
- **Push notifications (ntfy)**, added in 0.9.0. The broker no longer runs a
  notifier; `GET`/`PUT /v1/notify` and `POST /v1/notify/test` are gone (`404`),
  as is the admin "Push notifications" panel in Settings -> Preferences and the
  `CASEBROKER_NOTIFY_*` / `CASEBROKER_PUBLIC_URL` variables (now ignored). The
  browser notifications in Preferences -- starts, meshing, solving, finishes,
  while the tab is open -- stay. The settings rows 0.9.0 left behind
  (`notify_cursor`, and any `notify_url`, `notify_token`, `notify_events`,
  `notify_public_url` an admin saved) are deleted on the first connect, on
  SQLite and Postgres, without an audit event. The audit line for a setting
  change shows its value again, as before 0.9.0 (only the notify keys were
  redacted).

### Fixed
- The case card's **domain ↗** link opened geojson.io on "Unterminated string
  in JSON at position 127": the page decodes its URL fragment twice and reads
  the `#` of a simplestyle colour (`"stroke":"#d97706"`) as the end of its
  data. The colours' `#` is now encoded once more (`%2523`), which is what the
  page reads back as `#d97706`; the domain, the sampled core and the centre
  marker draw as intended.

## [0.9.0] - 2026-09-22

### Added
- **Dashboard: mesh & solve, the dataset, where each case sits.** A 4th card in an
  opened case shows the node's mesh (checkMesh per mesh, cells, ranks, skewness and
  non-orthogonality flagged, the build that meshed it) and solve (directions,
  iteration, residuals). A header drawer shows the campaign as a dataset -- counts
  and, per metric, histograms for all cases or one LCZ -- and every opened case marks
  where it falls on each metric's distribution, against its own LCZ or all cases.
- **Dashboard: skeleton loading.** Regions waiting for data show the shape of what is
  coming (shimmering placeholder bars) instead of blanks and dashes; never over data
  already on screen.
- **Dashboard: notification settings.** Browser notifications per event (starts,
  meshing, solving, finishes) and, for admins, the broker's ntfy push configuration
  with a random-topic generator and a test button.
- **Dashboard: resizable drawers** (drag the left edge; remembered) and a
  **"domain ↗"** link drawing the sampled core and the mesh domain on geojson.io.
- **Push notifications (ntfy).** With `CASEBROKER_NOTIFY_URL` set to an ntfy
  topic, the broker announces when a case starts, begins meshing, begins solving,
  finishes, fails or is quarantined -- to a phone, with no dashboard open. One
  batched message per 30 s poll; no replay on restart; failed deliveries retried.
  See docs/operations.md, "Push notifications".
- **Telemetry from the node while it works.** `POST /v1/telemetry`
  (`{lease_id, case_id, kind, data}`, write scope) stores the node's latest
  structured report of one kind -- `site` (urban form, buildings, terrain relief,
  canopy), `mesh` (per-mesh quality, cells, ranks), `solve` (directions, iteration,
  residuals) -- on the case, replacing that kind only and stamped with when and by
  which worker. `409` when the lease is not the case's current one (the node stops
  sending for that case); `413` past 32 KiB of `data` or 16 kinds per case; `422`
  for a kind outside `^[a-z][a-z0-9_]{0,31}$`. Never `404`, which a node reads as
  a broker from before telemetry. A NaN (a diverging residual) is stored as null.
  Kept through complete, fail and release; deleted with the case.
  `GET /v1/cases/{id}` carries it parsed as `telemetry`; the case list does not.
  The 32 KiB is measured as stored (non-ASCII escaped), `data` may nest at most
  16 levels (`422` past that), a lone UTF-16 surrogate is stored as U+FFFD, and a
  per-machine credential may report only on a lease held under its own name
  (`409` otherwise). A lease that starts the case over clears the previous
  attempt's telemetry; a resume keeps it.
- **The campaign as a dataset.** `GET /v1/dataset` (read scope): counts by state,
  split, LCZ, recipe and country (the 40 largest listed by name, ties broken
  alphabetically, then `unknown` and `other`), and for 20 metrics --
  urban form, site, mesh, run times -- the distribution over every case and per
  LCZ on one shared set of p1..p99 histogram edges. From telemetry first and the
  completion metrics second; run times from `done` cases only. Read a page of
  2,000 cases at a time (one short locked read each; +65 MB peak at 30,000 cases
  on Postgres where one whole read measured +346 MB) and cached for 60 s, a
  failed computation included; a stale answer is served while one request
  refreshes it, and `503` only when there is no answer at all. Numbers beyond
  1e300 (or too large for a float) are ignored. `GET /v1/cases/{id}` adds
  `percentiles`: each value's exact rank among all cases and within its LCZ,
  never waiting for the aggregate (`{}` until the first one after a start is
  ready; it is started in the background at startup).
- New nullable column `cases.telemetry`, added in place by the schema reconciler
  on SQLite and Postgres. Schema version 5.

### Fixed
- **`POST /v1/release` answered 500 on Postgres for every live lease.** Refunding
  the attempt used `MAX(attempts - 1, 0)`, and Postgres has no two-argument scalar
  `MAX` (`function max(integer, integer) does not exist`), so a SIGTERM'd worker's
  graceful release failed and the case stayed leased until its TTL. Now a portable
  `CASE`; SQLite, which accepted it, never showed the bug.

## [0.8.0] - 2026-09-21

### Added
- **Zoomable site geometry.** Plan, isometric and elevation views zoom with the
  scroll wheel (toward the cursor) or a pinch, pan by dragging, and reset on
  double-click. Lines keep their width and the site marker its size when zoomed.

### Fixed
- The Location row no longer wraps mid-word.

## [0.7.0] - 2026-09-21

### Added
- **Where a case is.** The case inspector's new Location row gives the country
  (Natural Earth polygon the site is in) and the nearest town of 15,000+ people
  (GeoNames) with its distance, plus a map link. Offline -- two bundled files,
  no geocoding API. `GET /v1/cases/{id}` carries it as `place`.
- **Solve ETA.** A worker's current case shows when its solve should end,
  extrapolated from that lease's own progress lines (`current_eta` in
  `/v1/status`). An upper estimate: a direction that converges early stops
  before its iteration cap.

### Changed
- The workers table no longer has a Reliability column (Done and Failed say it).
- The site geometry caption is one line.

## [0.6.0] - 2026-09-21

### Added
- **Database storage page.** A header button opens how much space the database
  uses -- total, per table with rows and index share, largest first, bytes per
  case -- against the plan's limit when known (`CASEBROKER_DB_QUOTA_MB`; a
  Supabase DSN is assumed to be the 500 MB free plan and labelled as such).
  Backed by `GET /v1/storage` (read scope).
- **Nodes can be updated while a campaign runs.** The broker now knows WHICH
  BUILD every worker is (`build` = version+commit, sent with each lease -- the
  product version is the same for every push, so it could not tell two nodes
  apart), and holds the control plane for moving a fleet between builds, modelled
  on how SLURM does it: the controller says what to run and never ships code.
  - A **release catalog** (`POST /v1/releases`): the builds an operator published
    to the nodes' release share, per platform, with the sha256 a node verifies
    before running a byte. `GET /v1/node/release` tells one node its target, the
    file and hash, how eagerly to switch (`case` / `direction` / `now`), and
    whether it is draining.
  - A **fleet target** and a per-worker **canary** override
    (`PUT /v1/releases/target`, `PUT /v1/workers/{id}/target`), refused for a
    build nobody published. `build_stats` tallies done / unconverged / failed
    per build -- counted for the build the ARCHIVE names, since a case can be
    finished by a node updated after it started -- which is what a canary is
    promoted on.
  - **Drain** (`POST /v1/workers/{id}/drain`): no new case, the one in flight
    finishes, and the worker may still resume its OWN case -- which is how a node
    restarts onto a new build mid-case without losing it.
  - **Policy**: `require_build` refuses workers that declare none (every node
    from before build identity), `blocked_builds` refuses named ones; both answer
    426, not 403 -- the credential is fine and the build is not.
  - All of it admin-only and written to the audit trail: pointing a fleet at
    code is remote execution by design, so who may do it is the security model.
  - Dashboard: a Build column on the fleet table (with the target a worker is
    behind, and Draining/Drained), and a Node builds panel under Machines.
- **A case is only handed to a node that declared its recipe.** A lease may carry
  `recipes`; when it does, the claim is `recipe IN (...)`, resume included.
  Workers that declare nothing are unfiltered, as before. Schema version 4.

### Added
- **Copy all errors.** A button in the case browser copies every failing case as
  plain text -- case id, state, attempts, coordinates, the full error, and each
  failed attempt with the machine it failed on -- led by a count of the most
  common first lines, so the same failure on hundreds of cases reads as one bug.
  Backed by `GET /v1/errors` (read scope).

### Fixed
- **An archive over 2 GiB can be completed.** `cases.result_bytes` was `INTEGER`,
  which on Postgres is 32 bits, so any `/v1/complete` reporting more than
  2,147,483,647 bytes dies with "integer out of range" -- an unhandled 500. The
  worker retries nine times, can only report `HTTP 500`, and after three attempts
  the case is quarantined for work that had finished. Found from the symptom
  (cases quarantined 3/3 with exactly `HTTP 500`), not from the server log.
  SQLite's `INTEGER` is 64 bits, so the default suite could not see it. The column
  is `BIGINT` now, and because `CREATE TABLE IF NOT EXISTS` never compares types,
  `widen_columns` brings an existing database forward (int4 -> int8, lossless)
  the first time a version-3 broker connects. Schema version 3.

## [0.5.0] - 2026-09-17

### Added
- **The runner reports which building source it meshed.** `height_source` in the
  completion metrics, read from the geometry report beside the STLs the run used:
  the builder's `gba-lod1` tag, or `overture` for a report from its Overture path,
  which carries `height_provenance` and no tag. A run with no report -- STLs
  staged by the spec -- reports nothing rather than a guess.

### Fixed
- **A case is drawn from the source its mesh was built from.** The footprints
  endpoint always tried GBA first, so a case meshed from Overture before the
  switch was drawn from GBA the first time anyone opened it, and a row cached
  before the switch -- Overture, with no `source` -- was served for good, pending
  cases GBA will mesh included. It now takes the reported `height_source`,
  Overture for a case that finished before the builder could mesh GBA
  (2026-09-08 15:20 -04:00), and GBA otherwise; says which and how it knows
  (`mesh_source`, `mesh_source_basis`); queries a cached row again when it came
  from a source this case would not be drawn from now; and falls back in either
  direction, saying so in `fallback_from`. Overture is an optional extra, so a
  case meshed from it on an instance that will not read it is drawn from GBA and
  labelled, rather than failing or quietly passing GBA off as the mesh's own.
- **A rebuilt panel no longer starts a second query for an answer already on its
  way.** Caching per case after the fetch fixed the refresh case; a panel rebuilt
  WHILE the fetch was in flight still issued its own. A case now has one load,
  shared by every panel showing it and counted from when it started, keyed by
  case and state so a case that finishes while open is redrawn from its mesh's
  source rather than from the answer taken while it was pending.
- **A stalled GBA read times out.** duckdb 1.5.5 takes `http_timeout` in seconds
  and the broker passed `timeout * 1000`, so 300 s became 300,000 s and a hung
  read never fell back.
- **The first footprints request after a deploy no longer downloads ~72 MB.** The
  image installs duckdb's httpfs and spatial extensions at build time, instead of
  on first use into a container filesystem every Render deploy discards.

## [0.4.0] - 2026-09-17

### Added
- **Every change that lands on `main` now moves the version, and CI enforces
  it.** The version stalled twice: four merges after `v0.2.0`, then
  thirty-seven after `v0.3.0` — seven of them features — both times with the
  whole suite green, because every version test compared the three *copies* of
  the number to each other and those agreed perfectly. The first repair
  automated the tagging and left the bump as a step someone had to remember at
  the end of work that felt finished, which is why it failed again
  immediately. A step nobody is compelled to take is not a process.

  `scripts/bump_version.py --level minor` edits all three files that have to
  agree (`pyproject.toml`, `uv.lock`, and a dated `## [x.y.z]` heading in this
  file). `--suggest` derives the level from the conventional-commit subjects
  this repo already writes — a suggestion, since MAJOR means a break in the
  worker-facing protocol and no commit prefix can judge that. `--check` is the
  gate, run on every pull request, and it fails with the exact command to fix
  it. It also demands the changelog heading, so a version that `release.yml`
  would refuse to publish is caught before the merge rather than after.

  The bump stays *in* the change rather than in a bot commit afterwards: a
  commit pushed with `GITHUB_TOKEN` does not re-trigger workflows, so the
  deploy job would never run for it and the tag would claim a version the
  deployed service was not reporting.
- **A machine pairs itself from the browser — no password on a simulation
  node.** `POST /v1/pair/start` → a short code and a link; whoever is already
  signed in as an admin sees the request under Settings → Machines (the link
  `/?pair=CODE` opens straight to it), checks the code matches what the machine
  is showing, and approves. This is what `E3D --setup-simulation-node` talks to,
  and it replaces an enrolment that had an admin type their password on every
  node — shared cluster logins and lab boxes, the wrong place for it.

  It goes one step past the textbook device flow. There the *server* mints the
  token, which means holding it readable between "approve" and the node's next
  poll — the one place a live credential could be read back out of this
  database. Here the **node** generates the token and sends only its SHA-256, so
  approving promotes a hash into `worker_tokens` and the raw credential never
  exists on the broker at all; a test scans the database file for it. Requests
  expire in 10 minutes, are throttled per address, the queue is bounded, only an
  admin *session* can approve (not an operator, not another machine's token), a
  name with a live credential is refused at the node rather than discovered by
  the admin, and re-running setup replaces the earlier request instead of
  stacking a second card. The name is a strict charset: it arrives from a machine
  nobody has authenticated and is rendered in an admin's browser.
- **Trees are modelled over the core, matching the buildings.** Crowns were
  built across the full 1300 m box while buildings stop at 504 m
  (`watertight.build_pair` clips with `gba.massing(lat, lon, 504.0)`; the 520
  elsewhere is only a download margin). `canopy_zones.DOMAIN_HALF_M` is now 504,
  and the preview follows: `footprints.canopy()` spans the core, the elevation
  maps canopy by world coordinate rather than index fraction (which would have
  stretched the core's trees across the whole width), and the caption states
  both extents. The buffer is terrain and inlet roughness only — `z0_by_direction`
  already represents upwind surface as a roughness length, so buffer vegetation
  was in spirit counted twice. `PAYLOAD_VERSION` → 5.
- **The preview names the vegetation class and its drag.** The canopy payload
  now carries `vegetation` — label, LAD, Cd and `f = 2·Cd·LAD` — and the legend
  shows it. There is exactly ONE class per case and it is chosen by **latitude
  alone**, so a street tree, a park and a conifer stand all get the same drag;
  that table plus the site centre is the entire vegetation model. It was
  invisible before, while the caption's `f = 2·Cd·LAD` read like a measurement.
  The band edges are hard cuts and the one at 55° is steep: Copenhagen (55.68°N)
  gets Conifer at 1.25 m⁻¹, Hamburg (53.55°N) Deciduous at 0.48 — **2.6× the
  drag** across ~200 km of comparable northern-European city. Mirrors
  `canopy_zones.VEGETATION_BY_LATITUDE`, pinned by tests so it cannot drift from
  what the solve applies.
- **Cases that are not on land are refused at the door.** `POST /v1/cases` drops
  any site the building atlas does not cover and reports it as
  `rejected_not_on_land`, with a sample of what went. The rest of the batch
  still lands: a 5,000-case draw with twenty bad sites should not be blocked by
  them, and the sampler's loader raises on a rejected batch. The mask is the 922
  tile keys GBA actually publishes (a global 5° grid would be 2,592; the rest
  are ocean and ice), vendored in `casebroker/_gba_tiles.py`, so the land test
  and the building source are the same source. Coarse by design — it catches the
  mid-Atlantic and the ice sheets, not a point 2 km offshore — and it keeps every
  real Arctic city the sampler deliberately retains.
- **A Campaign tab in the settings drawer**, with the land audit behind two
  buttons: a read-only scan that reports what it found and changes nothing, and
  a quarantine button that does not appear until a scan has found something and
  names the number it is about to act on. It runs on the session you are already
  signed in with, so campaign housekeeping no longer means finding a bearer
  token. Write-scoped, not admin-only -- the broker gates it with
  `_may_write_as(("admin", "operator"))`, and an operator running the campaign is
  exactly who notices that the draw put cases in the ocean.
- **`POST /v1/cases/land-audit`** sweeps the cases that predate that gate.
  Dry-run by default; with `dry_run=false` it quarantines them rather than
  deleting them, so nothing leases them while the rows, their history and the
  campaign's own record of what the draw produced all survive. `done` cases are
  left alone.
- **A third view: the side elevation.** Looking north across the whole mesh
  domain, everything projected onto one vertical plane, with a true metre scale.
  Neither of the other two could answer whether the terrain or the buildings
  dominate what the wind meets: in plan the relief is a wash of colour, and the
  isometric exaggerates height against plan distance, so the comparison there is
  rigged by construction. Here both are the same axis. The terrain is drawn as a
  band rather than a line because each column spans 2608 m of ground north to
  south and both its extremes are true; the building mass is faint with a hard
  skyline over it, because a thousand roofs in a projection otherwise merge into
  one blue wall that hides the ground they stand on.

### Changed
- **Buildings pierce the terrain instead of sitting on it.** `watertight.py`
  extrudes every prism from its roof down to a common slab about 20 m below the
  lowest ground in the domain, which is what closes the solid where a footprint
  meets a hill -- the preview drew them perched on the surface, which hid that
  and, on a slope, left flat-bottomed boxes floating over the downhill side. The
  elevation draws the full buried length; the isometric shows only the first 9 m
  of it, because at that exaggeration a prism on a hilltop trails more ghost
  than building and 227 of them are stalactites.

### Security
- **The machine credential was briefly world-readable as it was written.**
  `casebroker worker setup` writes a live bearer token into `machine.env`, and
  `_write_env` created the file with `write_text()` — i.e. at whatever the umask
  allows, 0644 on a default login shell — and narrowed it to 0600 only
  afterwards. The token is on disk for the gap between those two calls, on
  cluster nodes whose home directories are routinely group-readable. The file is
  now created through `os.open` with mode 0600, and an existing permissive file
  is narrowed *before* the new token is written into it.
- **A worker credential could run script in an admin's dashboard.** The cluster
  name from `POST /v1/fleet` was interpolated into the campaign status card with
  `innerHTML` and no escaping, so any credential with write scope could store
  markup that executes in the browser of whoever next opened the dashboard.
  Session cookies are `HttpOnly`, so the cookie itself is not readable — but
  script running in that page can call the API *as the admin*, including creating
  another admin, which makes this a path from write scope to full control. A
  worker credential is the weakest link here by construction: it sits unattended
  on cluster nodes and Windows workstations. Verified by rendering the payload
  both ways in a real browser — the old interpolation produced a live
  `<img onerror>` element, the new one renders it as text.

  Four more sinks escaped alongside it: `result_sha256` (worker-supplied via
  `POST /v1/complete`), `state` in `badge()` — which lands in a `class`
  attribute as well as in text — and the two halves of the redacted database
  summary. `tests/test_dashboard_escaping.py` now fails the build if any
  server-supplied field reaches the DOM without `esc()`. The broker deliberately
  still stores these strings verbatim: a cluster name is data, and sanitising on
  the way in would corrupt legitimate names while still not making the dashboard
  safe.
- **Concurrent site previews multiplied the memory ceilings instead of sharing
  them.** `CASEBROKER_DUCKDB_MEMORY` and `CASEBROKER_GDAL_CACHE_MB` bound ONE
  call, and `/footprints` builds a fresh DuckDB and a fresh GDAL cache per
  request while holding a threadpool slot for the 8-15 seconds the remote reads
  take. Two simultaneous previews already ask for ~350 MB of geo on top of the
  ~280 MB library floor, on a 512 MB instance — and two browser tabs is enough to
  cause it. Previews now run one at a time
  (`CASEBROKER_GEO_CONCURRENCY`), and a request that waits out
  `CASEBROKER_GEO_QUEUE_SECONDS` gets `503` with `Retry-After` instead of
  hanging. The work is cached per case, so serialising costs a queued viewer a
  few seconds exactly once.
- **An anonymous caller could exhaust the instance's memory through
  `/v1/auth/login`.** Two faults compounding. The throttle keyed on
  `username|address`, and the username is attacker-chosen and need not exist, so
  every attempt with a fresh username opened a fresh bucket and the limit never
  applied. And nothing bounded concurrent password checks: scrypt is ~16 MB a
  call by design, uvicorn's threadpool is 40 wide, so 40 simultaneous attempts
  could ask for ~640 MB on a 512 MB instance already sitting at ~280 MB with the
  geo libraries resident. There is now a second throttle bucket keyed on the
  address alone, and a semaphore (`CASEBROKER_PASSWORD_CONCURRENCY`, default 4)
  bounding how much scrypt is in flight at once.

  That bound initially covered only the login path, which left four other
  call sites unbounded — including the password *change* path, reachable by any
  logged-in user and repeatable. Every scrypt call in `app.py` now goes through
  `_hash_password` / `_verify_password`, and a test fails the build if one does
  not: capping a single endpoint is not capping scrypt.
- **Response time enumerated accounts, via the code that existed to prevent
  that.** The login path verified against a decoy hash when the username did not
  exist, so a hit and a miss would cost the same — but it BUILT that decoy per
  request with `hash_password("decoy")`, which is itself a full scrypt. A miss
  therefore ran scrypt twice and a hit once: measured at exactly 2.0x, the same
  signal the decoy was meant to remove, with the sign flipped. The decoy is now
  `auth.DECOY_HASH`, computed once at import from random bytes. Measured after:
  0.95x.

### Added
- **The fleet strip is the whole fleet, not just the SLURM queues.** The panel is
  titled "Worker Fleet" and its top strip showed only clusters that had reported a
  scheduler queue — so two stale cluster cards were visible while every
  workstation actually solving cases was missing from it. Every place work
  happens now gets a card, workstations counted together rather than one card
  each.

  The two numbers come from different places and are kept apart: `working` is
  OBSERVED, workers holding a lease right now, which the broker knows exactly;
  `queued` is REPORTED by a scheduler nobody can see from here, and keeps its
  staleness marker. A machine that reports no queue shows its idle workers
  instead. A cluster whose report is old still appears with what its scheduler
  last said, because that is the one number only it knows.
- **Every column in both tables sorts.** Click a header; clicking the one already
  sorted flips the direction. The case browser sorts on the SERVER
  (`GET /v1/cases?sort=&direction=`), because the client holds one page of a
  40,000-row table and reordering what is on screen would answer a different
  question than the click asked. The fleet table sorts in the browser, where
  `/v1/status` has already handed over every worker seen in 24 hours, so there is
  nothing off-screen for it to be wrong about.

  The sortable columns are an allowlist: the name reaches an `ORDER BY`, where
  there is no placeholder to bind it with. Anything else falls back to the default
  instead of raising, so a stale bookmark cannot break the browser, and `case_id`
  breaks every tie — without it, paging a list sorted by a column with duplicates
  can show one row twice and skip another. The default ordering is unchanged and
  still uses `idx_cases_updated`.
- **The fleet view says what each worker is holding.** The `workers` table has no
  in-flight state of its own, so the table could report how many cases a worker
  had finished and never what it was doing — the question actually asked of it
  while a campaign runs. `/v1/status` now folds the case a worker currently holds,
  and that case's latest progress line, onto each row, through correlated
  subqueries rather than a join so an idle worker still appears. A new
  `idx_cases_lease_worker` index backs the lookup; without it the dashboard would
  scan every case once per worker.
- **A failed case says why without being opened.** `last_error` was in the case
  list payload for every row and reachable only by expanding one case at a time,
  so "7 failed" was as much as the table could say. The first line now shows in
  the list, full text on hover.
- **A progress bar for meshing and solving, on the case list and in the case
  detail.** The heartbeat has always carried a free-text `detail` line and the
  broker has always kept its history, but prose cannot be drawn, and the list
  never showed it at all — the data was in the payload for every row and simply
  not rendered. Nodes now put a grammar in front of that line (`mesh 3/5 ·
  03_snappyHexMesh`, `solve 3/8 dirs · iter 412/2000`) and the dashboard turns it
  into a bar, falling back to the text for anything that does not parse, so an
  older worker still reports and a phase can still say something no bar could.

  The bar is drawn only for a case that is actually `leased`: a finished case's
  last line is whatever it said before archiving, and a bar frozen at 87 % under
  a case marked done reads as stuck rather than finished.

  Two implementations of one format drift silently — a bar that never appears, or
  one that is wrong — so `test_progress_grammar.py` runs the shipped JavaScript,
  pulled out of `dashboard.html` rather than copied, against the exact strings
  Eddy3D's own `TestNodeProgress` pins on the writing side.
- **A way back from quarantine.** `POST /v1/cases/reopen` puts quarantined cases
  back in the pool with their attempts reset, filtered by what the case last
  failed with (`error_contains`) so it undoes one broken node rather than
  releasing every genuinely degenerate site. `dry_run` defaults to TRUE, as it
  does for the land audit and for purge. `runner/run_case.sh` has carried the
  warning since the first ICE run — a wrongly fatal error "silently removes a
  site from the campaign with no way back short of editing the database" — and
  until now there was no way back. **Settings ▸ Campaign** has the button:
  type what the cases last failed with, Scan to see how many match, then Reopen.

### Fixed
- **A machine that could not run anything was charging the campaign's cases for
  it.** COD-PKAST-7865 ran a worker with Docker Desktop stopped: it leased case
  after case and failed each one with "Docker daemon is not running", 7 failures
  and 0 completions, taking one case from attempt 2 to attempt 3. Attempts are
  finite and the third quarantines the case, so a local problem was deleting
  good sites from the campaign.

  The runner now says which kind of failure it is: exit **69** (sysexits'
  `EX_UNAVAILABLE`, "this machine cannot run cases") is the mirror of the 64 it
  already had for "this case cannot be run anywhere". The worker turns 69 into a
  RELEASE — refunding the attempt, the treatment preemption already gets — and
  stops, instead of walking the queue failing everything in it. `detect_runtime`
  also probes `podman info` the way it always probed `docker info`: a binary
  being installed says nothing about the machine being started, and picking a
  podman whose machine is down fails minutes later, mid-case. The matching fix on
  the Eddy3D side shipped as `061de886` there.
- **A worker solving a long case reported itself Offline.** The dashboard calls a
  worker Offline after 300 s without `last_seen`, and only lease, complete and
  fail moved it — never the heartbeat. So a node heartbeating every five minutes
  exactly as designed went Offline five minutes into a three-hour solve and
  stayed there until it finished, which is what the fleet view was showing while
  the nodes were in fact alive. The heartbeat now marks the worker seen: it IS
  the liveness signal for a long solve, and nothing else says one is alive.
- **`bootstrap_worker.ps1` built new Windows workers from the paper, not the
  campaign.** It cloned `JP-Wind-ML-Comparison` on `v2-dataset-extension` for
  `real_cities`, so every node bootstrapped from the dashboard's *Issue token*
  paste line ran the paper's geometry pipeline — the repo AGENTS.md says is not
  touched for campaign work and whose casebroker pin is stale on purpose. The
  clusters had already moved to `windcomfort-real-cities` (#10); this script,
  `setup_windows.ps1`'s hint, `machine.env.example` and `docs/windows-worker.md`
  had not. It now clones `windcomfort-real-cities` on `main` — its only branch,
  checked to carry `site_geometry.py` and the rest of the builder before the
  default changed, and `-b v2-dataset-extension` would have failed outright
  there. A node re-running the script gets the new checkout beside the old one
  and a `machine.env` pointing at it; the old `C:\src\JP-Wind-ML-Comparison` is
  left where it is.
- **The enrolment docs did not know pairing existed.** `docs/operations.md`
  now documents `eddy3d-cli setup-simulation-node` beside `casebroker worker
  setup` and *Issue token*, and `fleet.md` and `windows-worker.md` say the one
  thing that is easy to get wrong: a paired credential is stored for the native
  `run-simulation-node` runner and never lands in `machine.env`, so it does not
  feed `start_worker.sh`/`.ps1`. `fleet.md`'s `C:\rc2\syncthing\` path is also
  readable again: its `\r` had been stored as a carriage return, so it rendered
  as `C:c2\syncthing\`.
- **The setup wizard blamed the database for a `/healthz` nobody was waiting
  for.** Reported from a live dashboard reading "Step 1 of 5 — 2 done" with
  Database stuck on "Waiting for the broker to answer /healthz." while the
  broker was healthy and the connection pill said `connected`. `lastHealth` was
  assigned in `refresh()` but the wizard was redrawn only at the very end of it,
  after `/v1/status`, `loadCases()` and `checkFinished()` — and not at all from
  the catch. So three different things all printed the same sentence: a probe
  still in flight, a probe that had answered while a later request was slow, and
  a `/healthz` that had failed outright. Two of the three never cleared, and with
  auto-refresh off neither did the first.

  `checkHealth()` now owns the state — it is the only writer of `lastHealth`,
  it records `pending`/`ok`/`failed` separately (null meant both "not asked" and
  "asked and failed"), it shares one in-flight promise so the page's two
  load-time probes cost one request instead of two serialised ones, and it
  redraws the wizard as soon as the answer lands. `refresh()` redraws from its
  `finally`, so every exit including the error path leaves the wizard current.
  A failed `/healthz` no longer undoes a finished step either: `/v1/status` is
  the dashboard's data path (AGENTS.md) and is DB-backed, so a broker that
  answered it has demonstrably reached its database, and the step says which
  check failed instead of "Nothing to do here". `loadAuthState()` now gates the
  first `refresh()`, which stops a signed-in operator landing on "auth required"
  with an empty campaign until the next tick.
- **A credentialled `/healthz` raised during a database outage instead of
  answering `db_ok: false`.** `_db_state()` was already careful to fail soft, but
  the DSN summary is gated on `_is_authenticated()`, which resolves a session
  cookie through `db.session_user` and *any* bearer token through
  `db.worker_token_owner` — both database reads, neither guarded. An anonymous
  probe therefore reported the outage correctly while the dashboard's own
  request (its session cookie is scoped to `/`) got a 500: the operator who had
  signed in to diagnose the outage was the one caller who could not see it. A
  container HEALTHCHECK carrying a token would have restart-looped a broker
  whose only problem was its database, which is the confusion `db_ok` exists to
  remove. It now fails closed — the credential is unreadable, so the DSN stays
  hidden — and `test_healthz_survives_a_credential_it_cannot_resolve_during_an_outage`
  covers the anonymous, bearer and cookie callers together.
- **A case held for 7 days is released, however healthy the heartbeats look.**
  `lease_expires` answers "did a worker speak recently", and heartbeat pushed it
  forward indefinitely — so a worker that *dies* was caught within the TTL, but
  one that is alive, reporting, and simply never finishing held its case forever.
  That is not hypothetical: `worker.py`'s heartbeat thread runs independently of
  the runner subprocess, so a wedged solve renews its own lease while making no
  progress. A new `leased_at` column records when the current lease started and
  is deliberately *not* touched by heartbeat, which is what makes it an age
  rather than a liveness signal. Past `CASEBROKER_MAX_LEASE_AGE` (default 7 days,
  far beyond any real case) the next heartbeat is refused and the case returns to
  the pool, spending an attempt like any other retry; another worker's `lease()`
  will also reclaim it without waiting for the wedged one to call again. Leases
  predating the column start their clock on first contact rather than being
  exempt forever.
- **One case's completion retry could be confirmed by another case's result.**
  `complete` nulls the lease on success, so a retry after a lost response finds
  nothing and would be refused with 409 — which the worker reads as "another
  worker took this" and logs as a failure for work that actually landed. The
  guard against that matched on `result_uri` ALONE, so any done case carrying
  the same URI answered for this one: a runner deriving its URI from anything
  less unique than the case (a template, a constant, a date) would have retries
  on case B silently confirmed by case A's row, reporting work as landed that
  never ran. `POST /v1/complete` now takes an optional `case_id` that scopes the
  check. Additive, so a worker built before it is unaffected.
- **A hung solve heartbeated forever and burned the allocation.** The runner ran
  under `subprocess.run(capture_output=True)` with no timeout, and the heartbeat
  thread is INDEPENDENT of it — so a solve that wedged kept getting its own lease
  renewed. The broker never reclaimed the case, the worker never moved on, and
  the job ran to walltime with nothing to show; it self-corrected only when SLURM
  killed it. A case that outruns `CASEBROKER_CASE_TIMEOUT` (default 24 h, well
  beyond a real 66-core-hour case) is now killed and reported as a *retryable*
  failure — a hang says nothing about the case, so another machine may finish it.
  The kill signals the whole process group, because a solve is `mpirun` and its
  ranks, and killing only the direct child leaves those ranks holding the cores
  this worker is about to ask for again.
- **The worker held the entire OpenFOAM log in RAM.** `capture_output=True`
  buffers both streams in full, while the code needs exactly two things from
  them: the last stdout line, and a tail of stderr for the error message. Output
  is now streamed into bounded deques (`CASEBROKER_CAPTURE_LINES`, default 2000),
  so a chatty runner costs a fixed amount instead of its whole log — and the JSON
  result line still survives, because it is always last.

### Added
- **CI builds the Docker image.** Nothing did. Render builds from that
  Dockerfile, so the first thing that ever ran it was a deploy — meaning a
  dependency change that broke the image was discovered with the break already
  merged to main and production still on the previous version. The new job
  builds it, boots it, waits for `/healthz`, and asserts the geo path works on
  the BASE install (GBA tile keys, canopy quadkeys, the land mask, and importing
  every module), which is exactly what dropping a dependency risks. It runs on
  pull requests too, and `deploy-smoke-test` now depends on it, so a broken image
  fails before the merge rather than after.
- **A `.dockerignore`.** The image COPYs three paths, but the whole working tree
  was packed up and handed to the Docker daemon as build context first — 329 MB
  of `.venv` plus the entire `.git` history, on every build, for an image that
  uses none of it.

### Changed
- **The dashboard's case list no longer sorts the whole campaign on every poll.**
  `list_cases` orders by `updated_at DESC` and there was no index on it, so the
  plan was `SCAN cases` plus a temp B-tree — a full sort of every case, every 60
  seconds, for every open dashboard. That is not just a slow page: `list_cases`
  holds `db._LOCK` while it runs, so the sort stalls every worker's lease and
  heartbeat behind it. Measured at 50,000 cases: **8 ms → 0.4 ms** for the first
  page and **155 ms → 2.3 ms** for a deep one. The index is added to existing
  databases by the schema reconciler on connect, verified against a database
  created without it.
- **Overture is an optional extra, not a base dependency.** Its client pulls
  pyarrow — 122 MB of a 328 MB site-packages, 37% of the image — into every
  install, for a fallback that is off unless `CASEBROKER_OVERTURE_FALLBACK` is
  set and that runs in a *subprocess*, so the broker process never imports it
  even when it is there. Install it deliberately with
  `pip install casebroker[overture]`. Without it the fallback now says exactly
  that, and names GlobalBuildingAtlas as what to use instead, rather than
  surfacing a `No module named` fragment that reads like a broker bug.

  Measured on a clean base install, which is what the Docker image builds:
  **172 MB of site-packages, down from ~294 MB**. It boots, serves, and still
  does every piece of geo work that matters — GBA footprints, GEDTM30 terrain,
  Meta/WRI canopy and the land mask — none of which ever needed Overture.
- **The request threadpool is bounded at 12, not anyio's default 40.** Every sync
  endpoint runs there, and 40 is sized for a machine rather than for a 512 MB
  instance with a ~280 MB resident floor. It bought nothing either: `db._LOCK`
  serialises the database work those handlers exist to do, so the extra slots
  were only ever extra request bodies in flight and a queue that grows until the
  platform intervenes. Applied through the app's lifespan rather than a uvicorn
  flag, so it holds however the app is started
  (`CASEBROKER_REQUEST_CONCURRENCY`). Replacing the deprecated `on_event`
  startup hook with `lifespan` also took the suite from 337 warnings to 3.

### Fixed
- **A dropped connection could hand two workers the same case.** The broker opens
  ONE connection at startup and every route closes over it; FastAPI runs sync
  endpoints in a threadpool, so `db._LOCK` is the only thing making that safe.
  Four public readers (`status`, `get_case`, `get_footprints`, `fleet`) and two
  raw `conn.execute` calls in `app.py` skipped it. `status` backs `/healthz`,
  which is unauthenticated and polled by the platform every 30 seconds, so it ran
  on a timer against the same connection a `lease()` might have a transaction
  open on — and `PgConnection.execute` repairs a dead connection by swapping the
  underlying one IN PLACE. A failure between `BEGIN` and `COMMIT` therefore left
  the COMMIT running on a fresh connection with nothing in it: the lease UPDATEs
  died with the old connection while `lease()` returned its Lease objects anyway,
  so a worker held cases the database still listed as pending and the next worker
  leased the same ones. That is the one invariant `db.py` says matters most.

  All four readers now hold the lock, `/healthz` goes through a locked
  `db.ping()`, and `PgConnection` refuses to reconnect inside an open
  transaction — deferring the repair to the next call outside one, so a doomed
  transaction fails honestly instead of silently committing nothing.
  Verified under contention as well as in unit tests: 400 cases, 24 concurrent
  workers leasing/heartbeating/completing, and 8 threads hammering `/healthz`,
  `/v1/status` and `/v1/cases` throughout — zero double-leases, zero errors, and
  RSS flat at 70→73 MB. A smaller version of that runs in the normal suite.

  `tests/test_connection_safety.py` pins the structural rule (every public
  conn-taking function holds the lock, `app.py` never touches the raw
  connection) so it cannot regress quietly. The concurrent-reader test reproduced
  real corruption on SQLite before the fix: `InterfaceError('bad parameter or
  other API misuse')`.
- **A raster-host outage was frozen into the cache as "no trees".** `transient`
  — the flag that stops a failed fetch being cached — was set only when the
  *buildings* fetch failed. `terrain()` and `canopy()` never raise; they return
  `{"source": "unavailable"}`, and that was cached at the current payload version
  like a real answer. So a canopy read that timed out once was served as a
  treeless site for the life of the case, and no amount of reopening it helped.
  `unavailable` and `unknown` are facts about today and are no longer cached;
  `flat` and `none` are facts about the site and still are. `PAYLOAD_VERSION`
  goes to 3 so every case is re-fetched exactly once, flushing anything frozen.
  The dashboard now shows the raster layer's actual error string instead of a
  generic "unreachable", and the Docker CI job now performs a real `/vsicurl`
  read of both rasters from inside the Linux image — importing rasterio is not
  the same as rasterio being able to fetch a COG over HTTPS from that container.

  And that CI step found the actual reason there were never any trees in
  production: **`libexpat.so.1: cannot open shared object file`**. The rasterio
  wheel bundles GDAL, GDAL links against the system libexpat, and
  `python:3.12-slim` does not ship it — so rasterio installed cleanly, failed at
  import, and every case reported terrain and canopy as unavailable while the
  unit suite (on a dev machine that has the library) stayed green. The import
  guard compounded it by reporting any failure as "rasterio not installed". The
  Dockerfile now installs `libexpat1`, and both guards report the real exception.
- **The elevation's terrain was buried under the building mass.** Each building
  was drawn as one bar from its roof all the way down to the slab 20 m below the
  lowest ground — so a few hundred of them at 0.16 opacity accumulated to
  effectively opaque, covering the ground they were standing on. The ridge line
  drawn over the top was a single 1.2 px stroke against that, and on a low-relief
  site it sat exactly where the blue was densest.

  The mass now stops at the local ground and continues to the slab at a tenth of
  the opacity — the buried length is real and still drawn, it just no longer
  competes with the datum. And the ground is now a proper section rather than one
  ridge line: solid amber for the highest ground in each column, dashed for the
  lowest, drawn last over everything. On a 60 m-relief site it reads as what it
  is — a city in a valley with wooded slopes either side.
- **The side elevation drew no terrain.** A scatter/gather bug: the code walked
  the 48-column terrain grid and binned each column into one of 90 elevation
  columns, which leaves 42 of the 90 untouched, so the "band" was a comb of
  disjoint slivers that vanished under the building mass. Each destination
  column now asks the source what is under it, which is correct for any pair of
  resolutions; the canopy profile had the same bug (64 into 90). The ground line
  is also re-stroked over the buildings, because a thousand of them at any
  visible opacity accumulate into something solid and the terrain was the first
  thing they buried.
- **Nobody saw any trees, anywhere.** The footprints cache is keyed on
  `case_id` alone and carries no schema column, so a payload written before
  terrain and canopy existed was served forever -- every case anyone had already
  opened kept answering with neither, which is indistinguishable from a world
  with no trees in it. Payloads are now stamped with `payload_v` and a hit
  carrying anything else is treated as a miss, so the first open after a shape
  change re-queries once and caches the new answer.
- **A site the building atlas does not cover returned 502.** GlobalBuildingAtlas
  publishes 922 tiles of a possible 2,592; the rest are ocean and ice. A 404 on
  the tile URL propagated as `building query failed`, which took the terrain and
  the canopy down with it -- so a case in the Atlantic showed a transport error
  instead of the far more useful answer the other two sources were ready to
  give. A missing tile is now `TileNotPublished`, distinct from a transport
  failure, and comes back as an empty building list. The three layers are
  fetched independently, and when all three report a gap the panel says so
  outright: *this case is not on land*. A missing tile is cached (it is a fact
  about the site); an unreachable mirror is reported but NOT cached, so
  reopening the case retries instead of freezing a blip into an empty city.

### Added
- **The site preview shows terrain and trees, not just buildings.**
  `GET /v1/cases/{id}/footprints` now returns `terrain` (a GEDTM30 relief grid)
  and `canopy` (Meta/WRI 1 m tree heights) alongside the footprints, both over
  the full 1304 m mesh domain rather than the 520 m building box -- which is
  what `site_geometry.build_site` reads (`half_t = HALF_M + buffer_m`). The
  inspector draws all three: relief shaded under the plan view, canopy in green,
  and in the isometric the buildings now stand *on* the terrain with see-through
  green crown volumes beside them. Crowns are drawn see-through because that is
  what they are in the solve -- the upper 59% of each tree becomes a porous
  cellZone carrying `f = 2*Cd*LAD`, not a solid the flow goes around.

  A treeless site and a site the canopy model does not cover are reported
  differently (`canopy.source` is `meta-wri-chm-v1` with `frac_canopy: 0` versus
  `none`), because only one of them means something is wrong.

  The canopy tile key is computed rather than looked up: the Meta/WRI tiles are
  named by zoom-9 Bing quadkey, which the product's own 1.194 m resolution
  fixes, so the broker skips the 15 MB `tiles.geojson` index `canopy.py`
  downloads. Pinned against published objects on four continents in
  `tests/test_chm_tiles.py`.

### Fixed
- **The web service exceeded its memory limit and was restarted.** Two causes,
  both in the footprints path. DuckDB sizes `memory_limit` and `threads` from
  `/proc/meminfo`, which inside a container reports the HOST rather than the
  cgroup limit the platform enforces: it reported a 51.1 GiB limit and 12
  threads while running in a far smaller instance, so it never spilled and was
  OOM-killed instead. And the handler used a bare `duckdb.connect()` that was
  never closed, so every request leaked a whole buffer pool. Ceilings are now
  explicit (`CASEBROKER_DUCKDB_MEMORY`, `CASEBROKER_DUCKDB_THREADS`,
  `CASEBROKER_GDAL_CACHE_MB`) and the connection is a context manager. Measured
  after: ~55 MB at rest, ~280 MB once the geo libraries are resident, and flat
  across repeated queries instead of climbing. See "Sizing the instance" in
  `docs/operations.md`.
- **The Overture fallback is off unless asked for.** It shells out to a second
  Python interpreter that loads pyarrow and materialises a whole GeoJSON, which
  is the one part of this path no ceiling above can reach -- so it ran
  automatically on every GBA hiccup inside a memory-capped process. Set
  `CASEBROKER_OVERTURE_FALLBACK=1` to restore it while the mirror is down.
- **The preview's elapsed-time counter jumped around, and the drawing vanished
  once a minute.** The 60 s auto-refresh replaces the whole case table, which
  threw away any rendered panel and restarted its fetch against a new `t0` while
  the previous interval was still writing into an element both now shared -- so
  the count could run backwards. The counter is now scoped to its own panel and
  the payload is cached per case for the life of the page, so a refresh redraws
  instantly and issues no request.
- **The panel said "Overture" while drawing GlobalBuildingAtlas.** Labels,
  legend and captions now describe what is actually fetched, including that
  every GBA height is a PREDICTION (published RMSE 1.5-8.9 m) and what its
  per-building variance is -- the "measured vs inferred" split the panel used to
  show was an Overture-era question that GBA does not have.
- **Raster statistics were computed at drawing resolution.** Averaging a 65 m
  preview cell over trees, roofs and road reported Atlanta, a city of 25 m oaks,
  as having a tallest tree of 8 m. Both rasters are now read four times finer
  than they are drawn and the statistics taken there; the read costs the same,
  since what it fetches is fixed by the window and not by the shape asked back.

## [0.3.0] - 2026-09-15

Hooking heterogeneous machines into the campaign: Windows workstations (Docker
or native blueCFD-Core) alongside the PACE clusters, with progress visible on
the dashboard, stopped solves resuming on the same machine, and one archive per
finished case for Syncthing / a master-side pull to collect. See
`docs/fleet.md`. MINOR: every protocol change is an optional addition.

### Added
- **An `operator` role, and a Users tab to hand it out.** `admin` was the only
  role that could write anything, so "let this person run the campaign" and
  "let this person delete every account including yours" were the same grant --
  which is how a deployment ends up with everyone an admin. An operator adds
  cases, leases, heartbeats, completes, fails, releases and reports fleet
  counts, and manages nothing: no accounts, no machine credentials, and no
  purging. It is the role most accounts should have.

  Two things stay with `admin` deliberately. **Purging** (`DELETE /v1/cases`)
  takes the cases, their events and their footprints, and is the one campaign
  operation with nothing behind it. **Machine credentials** can write the
  campaign and outlive the account that issued them, so an operator who could
  mint one would be an admin with extra steps -- revoking the person would not
  revoke what they left behind. A write BEARER token can still purge, as it
  always could: the documented `curl` depends on it, and narrowing it would not
  make anything safer, since whoever holds the token can simply use it. What
  changed is that an operator session is not enough.

  Handing out a role no longer needs shell access to a box holding the DSN:
  **Settings ▸ Users** lists every account with its role and last login, adds
  one, changes a role (effective on that account's next request, with no
  re-login), resets a password and deletes. `GET /v1/auth/state` now reports
  the `roles` this broker accepts, so the picker is built from the server
  rather than from a list in the page that could drift -- a drift that would
  surface as a `400` at the moment someone is adding a colleague. Rows are
  wired by data attribute rather than inline `onclick`, since a username is
  attacker-chosen text. `casebroker account create --role operator` reads the
  same list, so the CLI cannot fall behind either.
- **Settings, with the first-run wizard behind it.** The dashboard opened on a
  Connection panel -- a form you had already filled in, a bearer-token box a
  signed-in operator has no use for, and a bar naming the live database host on
  a page that needs no credential to load. All of it moves behind a gear:
  Setup, Connection, Machines and Preferences, with the campaign now the first
  thing on the page. The wizard is `docs/operations.md`'s "First run" answered
  from state the page has already fetched -- a database, an admin account, a
  session, a machine credential, and a worker that has actually leased
  something -- so it costs no extra request. A finished step collapses to one
  line and only the first unfinished one expands, which is what makes it a
  checklist rather than five forms at once; when every step is done the gear's
  attention dot goes out and the panel says so in one line. The one state that
  cannot be left behind a gear -- a broker with no account at all -- still gets
  a banner on the page itself, because an operator cannot be expected to go
  looking for a drawer they have never opened.
- **One credential per cluster.** A machine token may lease as its own name or
  as any worker id under it -- `phoenix` covers `phoenix-<job>-<task>`, the id
  every SLURM task runs as (`slurm/*.sbatch`). Without this the per-machine
  model stopped at the workstation door: a cluster's tasks are named by the
  scheduler, one credential per task is impossible, and a token issued for
  `phoenix` refused every lease with a `403` -- so clusters stayed on the
  shared env token, precisely the un-revocable, un-attributed model the
  feature exists to replace. Attribution holds at the granularity a cluster
  credential can have: the lease records the per-task id and the credential
  is its prefix. The dash is load-bearing; `lab` does not cover `laboratory`.
- **A contract E3D can implement against** -- `docs/e3d-contract.md`. When
  `$E3D_TRACE_FILE` is set, the solver appends one JSON record per outer
  iteration; the runner tails the last line for the heartbeat and archives the
  whole file beside the result, so one file serves both readers and there is no
  second live-progress file to keep in sync. Undecimated on purpose: ~290 KB per
  2,000 iterations is noise beside the fields in the same archive, you can
  always downsample a full trace but never upsample a decimated one, and
  decimation hides exactly the oscillation worth finding later. A solver that
  writes no trace, or a truncated final record from a crash, falls back to
  parsing the log exactly as before -- that path is not deprecated.
  Deliberately NOT over HTTP: E3D never reads `CASEBROKER_TOKEN`, and not
  reading it is the guarantee that a misbehaving solver cannot touch the
  campaign.
- Heartbeats no longer write an event row per beat. The worker beats every 5
  minutes for the whole multi-hour solve and reports "alive" until the runner
  has a progress line, so a six-hour case left ~72 identical rows saying nothing
  the one before it did not -- millions across a 30,000-case campaign, kept for
  its lifetime. An identical detail now extends the lease without recording
  anything, via the existing `(case_id, id)` index.
- **`casebroker worker setup`** -- the one command to run ON a new worker box.
  It asks for your broker login, mints a credential for THAT machine, writes it
  into `machine.env` (preserving `WIND_NP` and the runtime paths already there),
  and drops the admin session again, so nothing long-lived is left on a shared
  lab machine. The worker id defaults to the hostname. Previously every machine
  cost an admin a browser round-trip -- sign in, Machines, Issue token, copy it
  out, carry it over -- which does not scale past a handful of boxes and is the
  step people skip, falling back to pasting the shared token everywhere and
  losing the per-machine attribution entirely.
- **A machine token may only lease as its own worker id.** The dashboard has
  always said the token name "must match the machine's CASEBROKER_WORKER_ID" and
  nothing enforced it, so every row in the Machines list and the workers table
  was a claim rather than a fact -- which is exactly the attribution that
  issuing one credential per box exists to provide. `/v1/lease` is the only
  place identity is asserted (heartbeat, complete, fail and release are keyed by
  `lease_id`, and the lease already records its holder), so the check lives
  there. Shared environment tokens are deliberately unaffected: they are shared
  by design, so there is no machine identity for a worker id to contradict, and
  enforcing there would strand the fleet the live campaign runs on.
- The product is the **E3D Simulation Broker** (was "Wind Simulation Broker").
- **Onboarding that a new operator can actually follow.** A complete first-run
  path -- database, admin account, per-machine credential -- and the tooling and
  documentation for each step. `casebroker account create|list|passwd|role|delete`
  manages the human accounts straight against the database, so a headless
  deployment can be bootstrapped and a forgotten password recovered without
  hand-writing an scrypt hash into production; `casebroker init-db` applies the
  schema without starting the service. Over HTTP the same is
  `GET|POST /v1/users`, `POST /v1/users/{username}/{role,password}` and
  `DELETE /v1/users/{username}`. Previously `/v1/auth/setup` was the ONLY way an
  account could come into being, it closed permanently after the first success,
  and nothing could add a second operator or change a password.
- **`role` now authorises something.** The column was stored, returned by every
  auth response, and read by nothing, so every account was an admin whatever its
  row said. `admin` and `viewer` are now enforced: a viewer reads the campaign
  and gets `403` from every mutating endpoint, from `/v1/users` and from
  `/v1/workers/tokens`. That is the attributable, individually revocable version
  of what a shared read-only env token was doing. The last admin cannot be
  deleted or demoted -- there is no recovery endpoint, so that would leave a
  deployment permanently unmanageable.
- **Setup no longer hands the admin account to a stranger.** `/v1/auth/setup`
  cannot require a login -- there is nobody to log in as yet -- and it used to
  be open to ANY anonymous caller whenever no account existed. That is exactly
  the shape production was in: `CASEBROKER_WRITE_TOKENS` set, no account
  created. Verified end to end before the fix -- an anonymous POST created the
  admin and then minted a worker token. Setup now asks whether the deployment
  already holds a credential identifying its operator, and demands it:
  `CASEBROKER_SETUP_TOKEN` if set, else one of `CASEBROKER_WRITE_TOKENS` if any
  are, else nothing (a laptop, or a host behind a firewall). A READ token is
  never enough -- a credential that cannot change the campaign must not create
  the account that can.
- **`CASEBROKER_SETUP_TOKEN`**, optional. `/v1/auth/setup` cannot require a
  login, so on a broker reachable before anyone has set it up, the first
  stranger to find the form became its permanent sole admin. Setting this makes
  setup demand a secret the operator already holds; the dashboard shows a field
  for it when `GET /v1/auth/state` reports `setup_token_required`.
- **A schema that upgrades itself.** Every `CREATE TABLE` is `IF NOT EXISTS`,
  which upgraded cleanly whenever a release added a TABLE -- the only kind of
  schema change this repo had ever made -- and did nothing whatsoever for a new
  COLUMN: the statement no-ops on an existing table without comparing columns,
  so the column never appeared and the first index over it failed at connect
  time with `no such column: priority`, which reads like a corrupt database
  rather than one release behind. The schema is now applied in three passes --
  create tables, `ALTER TABLE ADD COLUMN` whatever is missing, then build the
  indexes -- and records a version in a new `schema_meta` table. It only ever
  adds; a column declared `NOT NULL` with no `DEFAULT` cannot be added to an
  existing table on any engine, so startup refuses with a message naming the
  column instead of failing later and obscurely.
- Login throttling: 10 failures per account per source address in 5 minutes,
  then `429`. The slot is reserved BEFORE the password is checked and released
  on success -- counting the failure afterwards bounds nothing under
  concurrency, since verify_password is ~100 ms of scrypt, so a whole wave of
  simultaneous attempts passes while the count is still zero. Measured at 15
  attempts admitted against a limit of 10 before that change. Expired sessions
  are swept on login rather than accumulating, and the failure map is capped so
  unauthenticated callers cannot grow it without bound.
- compose forwards the DEPRECATED token names again. Dropping them while making
  the canonical ones optional was a fail-OPEN: there is no `env_file:` on the
  broker service, so a variable reaches the container only by being named, and
  every deployment predating the rename has `CASEBROKER_TOKENS` in its `.env`
  because it is the only name the old compose accepted. `docker compose up -d`
  after a pull would have restarted the broker with no tokens at all -- auth
  off, on a public TLS endpoint, with the live workers carrying on as if
  nothing had changed. The old `:?` at least refused to start; the new `:-`
  started wide open.
- `/healthz` no longer answers 500 when the database is unreachable. The account
  lookup added for the new posture ran unguarded in the handler, while every
  other database touch there goes through the cached probe that deliberately
  fails soft. That defeated the one distinction the endpoint exists to draw:
  the Dockerfile HEALTHCHECK reads a 500 as unhealthy and would have
  restart-looped a broker that was itself fine, and `casebroker health` reports
  an HTTP error as "could not reach", misdiagnosing a database outage as an
  unreachable service. The lookup is now folded into the same 30-second probe
  (so it is also no longer a query per unauthenticated request), reports
  `accounts: null` and `auth: "unknown"` when it cannot tell, and the cache is
  dropped the moment an account is created or deleted -- otherwise the first
  run would report "OPEN" for another 30 seconds, which is exactly when the
  instructions tell an operator to check it.
- `casebroker account` and `init-db` find a SQLite `CASEBROKER_DB`. Discovery
  matched only `postgres://`, so the usage the docs give without `--db` refused
  to run against the engine every local deployment uses.
- The column reconciler tolerates losing a race. `_LOCK` serialises one
  process; a rolling redeploy or several uvicorn workers start together, both
  see the column missing, both ALTER, and the loser gets "duplicate column".
  Losing that race is a success -- the column is there -- so it is swallowed
  only when a re-check confirms the column now exists, and re-raised otherwise
  so a genuinely broken migration still fails loudly. Bringing a database
  forward is also logged rather than silent, and `schema_meta` is written only
  when the version actually changed: apply_schema runs on every connection, and
  on a transaction pooler every connection is a new backend, so an
  unconditional upsert made opening a connection a write.
- A viewer's session cookie no longer vetoes a stronger credential on the same
  request. It rides along on every request from that browser, and rejecting on
  sight refused requests that also carried a perfectly good write token; the
  viewer is now checked last, after the machine and environment credentials.
- A non-ASCII credential no longer 500s. `hmac.compare_digest` refuses a
  non-ASCII `str` with TypeError, and the bearer header is attacker-chosen --
  the server decodes it as latin-1, so any byte becomes a character. A single
  `\xe9` in an Authorization header returned 500 from `/healthz`, which needs no
  credential to reach and which the uptime badge polls, and from `/v1/whoami`
  and `/v1/auth/setup`.
- **Accounts for people, per-machine tokens for machines.** First run serves a
  setup form (the one endpoint that cannot require auth, so it closes itself
  after the first account); thereafter password login and a server-side
  session, so the dashboard no longer asks a human to paste the same
  worker-grade secret that can delete the campaign. Machines get one credential
  each, issued from the dashboard and shown once -- the row carries the worker
  id and `last_seen_at`, and revoking one is a row update checked on every
  request, so it takes effect immediately rather than at the next redeploy. A
  machine token deliberately cannot mint machine tokens. The old shared env
  tokens keep working through the transition. New: `GET /v1/auth/state`,
  `POST /v1/auth/{setup,login,logout}`, `GET|POST /v1/workers/tokens`,
  `DELETE /v1/workers/tokens/{name}`.
- `casebroker doctor`: checks the identity tables (`users`, `sessions`,
  `worker_tokens`) and whether an admin account exists, and reports the schema
  version. It previously counted only the five campaign tables, so it reported
  "schema present" against a database with no auth layer at all. It also
  checks the database, the broker and the token in one go
  and names whichever is broken. It DISCOVERS every connection string it can
  find (`$CASEBROKER_DB`, `$DBSTRING`, `.env`, `DBSTRING.md`) and tests each
  rather than trusting the first, because the failure it was written for was
  three copies of the DSN in three files with two of them stale. It also
  translates the one error that actively misleads: Supabase's pooler answers a
  BAD PASSWORD with `password authentication failed for user "postgres"`,
  naming the upstream role instead of the `postgres.<project-ref>` supplied --
  which reads as a username problem, and the "fix" for that produces
  `Tenant or user not found`, which looks like progress and is not. Passwords
  are redacted in the output.
- `DELETE /v1/cases` and `db.purge_cases`: delete cases with their events and
  footprints, so retiring a superseded campaign is not a psql session against
  production. Three interlocks -- `dry_run` defaults to TRUE, `expect` aborts
  untouched when the caller's row count disagrees with the filter's, and cases,
  events and footprints go in one transaction. Optional `recipe`/`state`
  filters, since republishing under a new recipe name is the non-destructive
  alternative and the destructive form must be able to target only the old one.
  The response reports how many doomed rows carried a `result_uri`, because
  deleting a case does not delete the archive a worker already wrote.
- Dashboard: optional desktop notifications when cases finish. A "notify on
  finished cases" toggle asks for permission from its own click (the only
  moment a browser will grant it), then each 60 s refresh diffs the most
  recently finished cases and raises one notification naming them, with the
  true total taken from `/v1/status`. Opt-in, remembered, baselined on enable
  so a finished backlog is never announced, and disabled with the reason shown
  where the API cannot work (no https, no support). No broker change: it rides
  the refresh that already happens, and it works while the tab is open --
  surviving a closed tab would need a service worker and the Push API.
- `POST /v1/lease` accepts `resume_case_ids`: cases this worker holds a local
  checkpoint for are claimed first, and one still leased to the same
  `worker_id` is handed back without spending an attempt. Never honoured for a
  different worker.
- Case rows (`GET /v1/cases`, `GET /v1/cases/{id}`) carry `last_progress` and
  `last_progress_at`, the newest heartbeat `detail`; the dashboard's case
  detail shows it as a Progress row.
- Worker: `--progress-file` (the heartbeat ships the runner's one-line
  progress summary instead of `"alive"`) and `--cases-dir` (where
  `resume.json` markers are looked for). Both are passed to the runner as
  `CASEBROKER_PROGRESS_FILE` / `WIND_CASES`, with `CASEBROKER_WORKER_ID`.
- Runner: `WIND_RUNTIME` = `podman` | `docker` | `native` (blueCFD-Core 2024,
  OpenFOAM-12 + MS-MPI) | `auto`; checkpoint on SIGTERM/SIGINT and resume with
  `startFrom latestTime`; per-outer-iteration progress line
  (`runner/lib/progress.py`); one `<case_id>.tar.gz` per case in `WIND_DONE`
  holding the reconstructed last time step, mesh, dictionaries, logs and
  samples, written atomically.
- `setup_windows.ps1` + `docs/windows-worker.md`: one script that checks a
  Windows box's prerequisites (uv, Git bash, Docker Desktop or blueCFD, e3d,
  real_cities), writes `machine.env`, proves the token has write scope on the
  broker, and with `-Smoke` runs `runner/smoke_spec.json` through the whole
  runner. Rehearsed on a 48-core Docker workstation.
- `start_worker.sh`, `start_worker.ps1`, `machine.env.example`,
  `runner/run_case.cmd` (Windows launcher), `scripts/pull_done.sh` (master
  pulls archives from PACE over SSH), `docs/fleet.md`.

### Changed
- **The worker exits when its credential is refused.** A `401` or `403` on
  `/v1/lease` was caught by the same handler as a network blip and retried
  every `--idle-backoff` seconds -- forever. On a workstation that is a
  warning scrolling past; on Phoenix it is a twenty-task array holding twenty
  allocations for their whole walltime with nothing but `[warn] lease failed:
  403` in the logs, because a credential problem does not fix itself by
  waiting. The worker now prints the broker's reason and exits `2`, so the
  scheduler frees the nodes and the sbatch log ends with the sentence that
  explains it. Every other failure retries exactly as before.
- **The dashboard wears the RhinoPackages design language.** Its neutrals
  replace the GitHub Primer ones wholesale -- Tailwind gray 50/100/200/500/600/
  900 on white in the light theme, and in the dark the four zinc values that
  project's `tailwind.config.ts` overrides Tailwind's own zinc with (950
  `#0d1117`, 900 `#161b22`, 800 `#30363d`, 700 `#484f58`), which is a full step
  harder than the "Dark Dimmed" it replaces. Its brand pink arrives as a
  separate `--brand` family wired ONLY to identity and interaction: the logo
  mark's gradient, the primary button, the focus ring. It is deliberately not
  wired to `--accent`/`--primary`/`--warn`/`--bad`, because those four ARE the
  campaign's state scale -- they read green / blue / amber / red across the stat
  cards, the progress bar and every badge, and recolouring a "done" case to
  brand pink would make the dashboard prettier and unreadable at a glance.
  Every pairing was measured rather than eyeballed: brand-600 is the source's
  text colour but lands at 4.40:1 on this page's gray-50 canvas and 3.91:1 on
  its own brand-100 chip, so light uses brand-700, and dark lifts muted text a
  step to zinc-300/400 because zinc-500 on zinc-900 is 3.58:1. One deliberate
  deviation: `--border` stays at zinc-700 (2.09:1), faithful to the source, for
  dividers that carry no identification duty, while `--btn-border` is lifted to
  zinc-500 (3.58:1) so the edges of interactive controls clear WCAG 1.4.11.
- **The KPI row fits on one line by default.** The rule said eight columns; the
  row renders seven (total, done, leased, pending, quarantined, remaining, and
  the SLURM queue), so there was a permanently empty column making every card
  narrower than it needed to be, and the breakpoint that applied it sat at
  1480px -- above the 1280 and 1366 laptops most of this is read on, which left
  the set wrapping into two rows on the machines where reading the campaign's
  state as a single set matters most. Seven columns now, from 1240px up.
- **`casebroker doctor` now looks in sibling checkouts** (`../*/.env`), not
  only its own working directory. The credential that was actually live sat
  in a neighbouring repo, so doctor reported "no connection string found"
  while a working one lay a directory over -- the worst possible answer for a
  command whose job is to end exactly that confusion. Bounded to one level
  and to files named `.env`; each string is still reported once even when two
  paths reach the same file.
- **A finished case is no longer lost to a broker restart.** `/v1/complete` is
  the one call whose failure throws away real work -- the case is solved and
  the archive is on disk, and only the broker has not been told, so giving up
  means the lease expires and hours of CFD are recomputed elsewhere. Its retry
  budget was ~30 s, shorter than a platform redeploy, which made rotating the
  database credential quietly cost whichever case happened to finish during the
  restart. Now about four minutes. A `409` is still never retried.
- **Documented how to rotate the database password.** The DSN lives in four
  places (Supabase, Render, the `DBSTRING` Actions secret, and a workstation
  file) and missing the third turns CI red on a commit that is fine. See
  "Rotating the database password" in `docs/operations.md`.
- Runner: the inlet roughness is per wind direction. `build-case` gets
  `wind.roughnessByDirection` from the geometry report's `z0_by_direction`
  (real_cities `upstream_z0.py`: ESA WorldCover, log-mean z0 over a 3 km
  upwind sector beyond the domain edge, per direction); `roughness` 0.5 stays
  the fallback for a site without a WorldCover tile. Needs an `e3d` build
  with `WindConfig.RoughnessByDirection`; older builds ignore the key.
- Runner: porous tree crowns. The geometry step writes a crown-volume STL and
  a vegetation class (real_cities `canopy_zones.py`, Meta/WRI 1 m canopy
  height model, LAD/Cd from Eddy3D's vegetation library by latitude band);
  `build-case` gets `geometry.canopyStl` + `vegetation`, and the runner runs
  `topoSet` after meshing so the `canopy` cellZone carries the
  `porosityForce` sink (`f = 2·Cd·LAD`) into every direction case.
- Runner: optional Syncthing hand-off -- with `WIND_SYNCTHING_APIKEY` and
  `WIND_SYNCTHING_FOLDER` set, one `/rest/db/scan` for the new archive after
  it is renamed into place, so a folder with its watcher and rescans off
  moves nothing but finished cases.
- `result_uri` now points at the case archive rather than a `results/`
  directory; `result_bytes`/`result_sha256` describe the archive.
- The runner's default solver `writeInterval` is 200, not the whole iteration
  budget -- the old value wrote once at the very end, so a walltime-cut solve
  had nothing to resume from.
- `slurm/*_worker.sbatch` default `EDDY3D_CLI` to `$WC/bin/e3d` (the CLI's new
  name; a fresh `linux-x64` build was deployed to both clusters) and pass
  `--cases-dir`; ICE keeps checkpoints and archives on ice1 scratch, not the
  30 GB home.

### Fixed
- **Semantic versioning that nothing enforced had stopped happening.** Between
  `v0.2.0` and `v0.3.0` four pull requests merged, the version moved once, and
  nothing tagged it: the README's version badge read `v0.2.0` while the running
  service's `/healthz` read `0.3.0`. Every version test passed the entire time,
  because all seven of them compare the three *copies* of the number to each
  other — and those agreed perfectly. The guard was on the wrong axis: internal
  consistency, never release consistency. Merging a version bump now cuts the
  tag and publishes the release itself, after running the suite and checking
  `CHANGELOG.md` has a heading for that version; a merge that does not move the
  version is a no-op. Tagging by hand is unchanged, mismatch check included.
  The tag and the release are created in **one job** deliberately: a tag pushed
  with `GITHUB_TOKEN` does not start another workflow run, so splitting them
  would create tags that never became releases — the same bug, one layer
  quieter. `tests/test_version.py` gains the check that was missing, that the
  newest `CHANGELOG.md` release heading is the version the package declares.
- **A revoked machine could never be given a new credential.** Revoke-then-
  reissue is the documented recovery for a box that has lost its token --
  `casebroker worker setup --rotate`, and Revoke then Issue in the dashboard --
  and both answered `409`. `revoke_worker_token` MARKS the row rather than
  deleting it, so that `last_seen_at` and who issued it survive a revocation,
  and `UNIQUE(name)` then refused the re-issue as well. The 409 even read
  "revoke it first", advice that could not succeed. It matters more since a
  machine token may only lease as its own worker id: a box that lost its
  credential could not get a working one back under the id it runs as. A
  revoked row is now reclaimed in place, with `last_seen_at` cleared -- a fresh
  credential has not been seen, and inheriting the old one's timestamp would
  show a machine as alive on the strength of a token that no longer works. A
  LIVE credential is still never replaced silently, which is the stranding
  hazard the constraint exists for.
- **A stale `DBSTRING` no longer fails the build it says nothing about.** The
  production-database job turned `main` red whenever that secret drifted -- on
  a branch that gates deploys, which is how people learn to ignore a red X. It
  was also inconsistent: with the secret ABSENT the same job went green having
  tested exactly as much, because the module's `skipif` fires, so the line sat
  at "is a secret set" rather than at "did this coverage run". An unusable
  credential now skips the module. What it must never be is silent, and the
  first attempt was: pytest captures stdout inside a fixture and discards it
  for a skip, so a printed `::warning::` reached nobody (measured, not
  assumed). The reason now travels two ways that survive -- pytest's short
  summary, for which the workflow passes `-rs`, and `$GITHUB_STEP_SUMMARY`,
  which is a file and renders on the run's own page.
  `CASEBROKER_TEST_PG_REQUIRED=1` turns it back into a hard failure.
- The main-only Postgres CI job no longer amplifies a bad credential into a
  pooler outage. With the `DBSTRING` secret stale, sixteen tests each opened
  their own connection, psycopg tried three pooler addresses per attempt, and
  `fresh_conn`'s retry-on-`ECIRCUITBREAKER` backoff -- written for a transient
  burst -- turned each later refusal into five more: close to five minutes of
  failed logins per push to main. Supabase answers that by blocking NEW
  connections project-wide, which is what the live broker and every
  reconnecting worker need, and `deploy-smoke-test` triggers a Render deploy
  inside that very window. One pre-flight connection now runs before any test;
  if it is refused, the run stops there with the reason (a stale secret is
  named as such) after a single failed login. The throwaway-container job is
  unaffected: its connection succeeds and nothing else changes.
- **`/healthz` and `/v1/whoami` no longer report a secured broker as OPEN.**
  Both judged the auth posture from the environment token buckets ALONE, never
  asking whether an account existed -- so a deployment secured entirely by
  accounts (the whole from-scratch path) reported `"auth": "OPEN"`, and
  `whoami` returned `scope: write` for any string whatsoever. Both documented
  deploy gates therefore said the exact opposite of the truth: `casebroker
  health` exited non-zero on a correctly locked-down broker. `/healthz` now
  reports a third posture, `accounts`.
- **`whoami` recognises per-machine tokens and sessions**, which it never did.
  This broke the documented worker onboarding end to end: `bootstrap_worker.ps1`
  reaches `setup_windows.ps1`, which runs `casebroker token check --expect
  write`, which asks `whoami` -- and a dashboard-issued machine token, the
  credential the docs tell you to use, came back `scope: none`, so the script
  aborted. `token check` now also names which kind of credential answered.
- **`docker compose up -d` after `cp .env.example .env` failed immediately.**
  `compose.yaml` hard-required the DEPRECATED `CASEBROKER_TOKENS` while
  `.env.example` defined `CASEBROKER_WRITE_TOKENS`, so the documented sequence
  died before the broker started. No token is required to start at all now --
  the broker is secured by an account.
- **Documentation caught up with the accounts work.** `docs/dashboard.md` still
  told operators to "paste in the broker's URL and a write token value", which
  had not been true since the dashboard grew a login; `docs/operations.md` never
  mentioned accounts and its deploy checklist stated an auth rule the code no
  longer followed; `docs/protocol.md` listed none of the identity endpoints;
  `README.md`'s quickstart still generated a shared token inside a command
  substitution the operator never saw. There is now a "First run" section that
  goes from an empty database to a logged-in admin issuing machine credentials.
- `/healthz` no longer hands the DSN summary to anonymous callers. Masking the
  password was necessary but not sufficient -- what remained still named the
  exact database instance, its host, port and username, on an endpoint that by
  design needs no credential. That is reconnaissance for free, and it narrows an
  attack from "find their database" to "guess the password for this known
  tenant". `ok`, `version` and `db_ok` stay public (a badge needs to tell
  "service down" from "database down"); the `db` field is present-but-null
  unless the caller is authenticated.
- **The native blueCFD runtime never worked, and failed quietly.** `FOAM_MPI`
  was hardcoded to `MS-MPI-10.1` while the installed directory is
  `MS-MPI-10.1.2`, so blueCFD's MPI `libPstream.dll` was never on PATH and only
  `lib/dummy` was -- every rank loaded the SERIAL library. snappyHexMesh then
  "succeeded" with each rank printing "This dummy library cannot be used in
  parallel mode", mpiexec exited 1, and the run continued on the unrefined
  blockMesh background: 39,325 cells where 177,214 were expected. `FOAM_MPI` is
  discovered from disk now, and `bluecfd_env` refuses rather than proceeding if
  no MPI `libPstream.dll` is found.
- The inlet-flux gate only matched `sum(inlet)`; blueCFD prints `sum("inlet")`
  WITH QUOTES, so every native case reported `NONE` and then failed the
  non-negative-flux check -- which is fatal and non-retryable, so it would have
  quarantined every case on a blueCFD machine. Both spellings match now.
  With these two fixed, native and Docker agree exactly on the same case:
  177,214 cells, canopy zone 6,063 vs 6,064, inlet flux -15,280,149 both.
- **The pedestrian sample was not at pedestrian height.** The runner sliced one
  horizontal plane at `terrain_zmax + 1.5`; on a site with relief that is not
  "1.5 m above grade" anywhere but the summit. Measured on the campaign's own
  Nanjing tile (terrain -24.4 .. 38.5 m): the plane sat a MEDIAN 47.6 m above
  the ground and came within 10 m of it over 0.2% of the surface, so every
  pedestrian label on a site with terrain was free-stream flow tens of metres
  up. It is now a `distanceSurface` draped at `WIND_PEDESTRIAN_H` (default
  1.5 m) over the terrain triSurface, `signed false` because that STL is an open
  sheet. Verified end to end: the sample spans 62.6 m of z on a tile with
  62.8 m of relief.

  This one hid behind a plausible-looking render, and it also made the mesh look
  settled: up in the free stream two independently converged meshes agree to
  1.6%, while on the real pedestrian surface they differ by 24% in the mean and
  by more than 10% at 84% of points. No mesh should be called converged for
  training data on the old measurement.
- `start_worker.ps1 --max-cases 1` bound `--max-cases` to `-EnvFile` (PowerShell
  positional binding), so the profile was never read and the worker died with
  `set CASEBROKER_URL`; extra worker arguments are positional now and `-EnvFile`
  is named-only.
- Solve gate: the nan/inf scan matched the `sigFpe : Enabling floating point
  exception trapping` banner every OpenFOAM log opens with, and then matched
  `iNf` in the raw bytes of `format binary` field files -- both failed clean,
  converged solves. Only ascii fields are text-scanned now; binary fields are
  judged by `nan` in the solver's residual lines. The gate names the file and
  line it matched.
- Runner: the pedestrian-plane slice sample (and the preview PNG built from it)
  had never run. The `sliceFO` dictionary was written in an older syntax:
  no `FoamFile` header, a bare `libs (sampling)`, `surfaces` as a dictionary
  rather than a list, and no named function-object wrapper (OpenFOAM 12's
  `foamPostProcess -dict` reads a `functions` list). Now the exact form of the
  image's own `movingCone/system/cutPlane` tutorial, and the renderer reads
  the raw writer's `postProcessing/<fo>/<time>/<surface>.xy` layout.

## [0.2.0] - 2026-09-08

First tagged release. 0.1.0 was never cut, so everything below shipped under a
version that never moved: sixty commits, a dozen new endpoints, and `/healthz`
reporting `0.1.0` throughout. MINOR rather than MAJOR because every addition is
backwards compatible -- no endpoint changed shape, no field was removed, and the
deprecated `CASEBROKER_TOKENS` spelling still works.

New endpoints in this release: `GET /v1/whoami`, `GET /v1/share-token`,
`POST /v1/fleet`, `GET /v1/cases/{id}/footprints`. `/v1/status` gained
`version`, `db` and `fleet`; `/healthz` gained `version` and `scopes`.

### Added

- `/healthz` now reports `version`, so "is the commit I just pushed actually the
  one serving traffic?" is answerable from an unauthenticated endpoint rather
  than inferred from a deploy's own status field.
- `casebroker.__version__`, read from the installed distribution's metadata, is
  the single source the OpenAPI document, `/healthz` and the dashboard badge all
  report from.
- `tests/test_version.py` — asserts every surface agrees, and fails if a version
  literal is ever pasted back into a source file.
- `CHANGELOG.md` (this file).
- `.github/workflows/release.yml` — pushing a `v*.*.*` tag publishes a GitHub
  Release, refusing to do so if the tag disagrees with `pyproject.toml`.

- `CASEBROKER_WRITE_TOKENS` / `CASEBROKER_READ_TOKENS` — token variables named
  for the capability they grant. The old `CASEBROKER_TOKENS` never said anywhere
  that it was read **and** write, while its partner was explicitly `READONLY`, so
  the only way to learn the relationship was to read `app.py`. Both old spellings
  still work; setting a variable and its deprecated twin to *different* values is
  refused at startup rather than resolved by precedence.
- `GET /v1/whoami` — reports what the presented token can do (`write` / `read` /
  `none`). Unauthenticated and always `200`, so "this credential is wrong" stays
  distinguishable from "the broker is unreachable". Previously the only way to
  discover a token's scope was to attempt a mutating call against production.
- `/healthz` now reports `scopes` — the *count* of configured tokens per
  capability, never values — so "did my rotation actually land?" is answerable.
- The `casebroker` command is back, and now exists: `casebroker token new`,
  `casebroker token check --broker … --token …` (non-zero exit on `--expect`
  mismatch, so it works as a deploy gate) and `casebroker health --broker …`
  (non-zero exit when auth is OFF). Dependency-free, so it runs on a login node.

### Changed

- The Docker image no longer defaults `CASEBROKER_DB` to `/data/campaign.sqlite`
  with a `VOLUME`. That is correct on a VM and wrong on Render, which has no
  persistent disk: the campaign was written to a container filesystem discarded
  on every deploy, and nothing reported it — the service came back up healthy and
  empty. Production points at Supabase Postgres; `app.py` now warns on startup
  whenever `CASEBROKER_DB` resolves to SQLite. Docs name Supabase and the `6543`
  transaction-pooler port, which is why `prepare_threshold=None` is needed.

### Fixed

- The dashboard's `color-scheme` is now bound to the selected theme instead of
  the OS preference. Dark is the default theme, so on a machine set to light
  mode the browser was painting native scrollbars, `<select>`/`<input>`
  internals and the token field's autofill highlight in **light** on a dark
  page.
- The header brand no longer links to a hardcoded
  `https://casebroker.onrender.com/`. It is now `href="/"`, so on a local or
  self-hosted instance the logo goes to that instance's own dashboard rather
  than navigating away to production.
- The `casebroker` console script declared in `[project.scripts]` pointed at
  `casebroker.cli:main`, a module that has never existed — the command
  installed and then failed with `ModuleNotFoundError` on every invocation.
  Removed; the service runs as `uvicorn casebroker.app:app` and the worker as
  `python -m casebroker.worker`, neither of which used it.
- The theme toggle's tooltip described the current theme in one state and the
  resulting action in the other; both now describe what clicking does.

### Changed

- The GitHub Dark Dimmed palette is defined once. It had been duplicated between
  `[data-theme="dark"]` and a `@media (prefers-color-scheme: dark)` block — 26
  tokens and three component overrides restated verbatim. Because `data-theme`
  is always set explicitly, the media-query copy could never apply a *different*
  value, only silently disagree with the block that does. The remaining
  definition is annotated with the Primer token each value corresponds to.
- The dashboard header badge shows the running broker's version alongside the
  storage engine and auth mode. It previously shipped the literal string
  `v0.1.0`, which was a fourth hardcoded copy of the version and was overwritten
  by the health check on connect anyway.

## [0.1.0]

Initial version: the case database, the HTTP lease protocol, both storage
engines (SQLite and Postgres), the worker client, the runner seam and the
dashboard. No git tag was cut for this release.

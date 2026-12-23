"""HTTP API for the E3D Simulation Broker.

Deliberately small. Everything transactional lives in :mod:`casebroker.db`; this
module is transport, auth and shape-checking only, so the storage engine can be
swapped for Postgres without touching the protocol the workers speak.

Three kinds of principal, and the differences are deliberate. A HUMAN logs in
with a password and gets an expiring server-side session; an ``admin`` may change
the campaign and manage identity, a ``viewer`` may only read it. A MACHINE cannot
type a password, so it carries a long-lived per-machine token, checked against
the database on every request so revoking one box takes effect on its next call
rather than at the next redeploy -- and a machine token deliberately cannot mint
more machine tokens. A SHARED ENVIRONMENT TOKEN is the older model and still
works: the live fleet runs on one, and an auth change that stranded workers
mid-lease would be worse than carrying both for a while. A SHARE LINK is the
fourth: an admin makes one in the browser for a named person, it can only read,
it expires, and revoking it ends it on its holder's next click.

With no environment tokens and no accounts, auth is off entirely -- fine for a
laptop smoke test, and ``/healthz`` says so rather than leaving it silent.
See ``docs/operations.md`` for the first-run sequence.
"""

from __future__ import annotations

import email.utils
import faulthandler
import gzip
import hashlib
import hmac
import ipaddress
import json
import contextlib
import os
import re
import secrets
import signal
import sqlite3
import struct
import threading
import time
import pathlib
import sys
import weakref
from typing import Annotated, Any
from urllib.parse import quote, urlsplit, urlunsplit

import numpy as np
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES, GZipMiddleware
from pydantic import BaseModel, Field

from . import __version__, auth, dataset, db, footprints, ids, partstore, places, push, umag

# `docker kill -s USR1 casebroker` prints every thread's stack to the container log and the
# broker carries on. 2026-12-02 it hung for an hour -- unknown paths answered, every request
# thread waited on something -- and nothing said what (tests/test_thread_dump.py).
if hasattr(signal, "SIGUSR1"):
    faulthandler.register(signal.SIGUSR1, all_threads=True)

MAX_LEASE_SECONDS = 24 * 3600

# What a node may count on this broker for, said on /healthz rather than learned
# from a 404. A node used to decide "this broker predates telemetry" from a single
# 404 and stop sending for the rest of its process -- and a reverse proxy answers
# 404 too, for a moment during a deploy. With the list a node knows; without it
# (an older broker) it falls back to exactly the old heuristics. PROTOCOL moves
# when a set of worker-facing additions lands together; it is not the MAJOR
# version, which only a break moves. `part_store` is added per deployment.
PROTOCOL = 2
FEATURES = ("field_backfill", "field_reprobe", "fields", "handoff", "hardware", "heartbeat_stage",
            "machine_scoped_leases", "node_release", "parts", "parts_wanted",
            "residuals", "telemetry")

_FEATURE_NAME = r"^[a-z][a-z0-9_]{0,31}$"

# The dashboard shell (static/dashboard.html) carries no secrets -- it prompts the
# viewer for a bearer token client-side and calls the JSON API with it, exactly like
# any other API client. So it is served with no Auth dependency; the DATA it displays
# is still gated by the same token check as every other endpoint.
_STATIC_DIR = pathlib.Path(__file__).parent / "static"


def _redact_db_target(db_path: str) -> str:
    """A safe-to-display summary of what CASEBROKER_DB points at.

    For SQLite this is just a local file path -- not a secret. For a Postgres
    DSN it is the connection string with the PASSWORD masked (host, port,
    username and database name stay visible; they are diagnostically useful and
    none of them is the credential). /healthz is deliberately unauthenticated so
    infrastructure health checks work with no token, which is exactly why
    nothing bearing a credential may ever appear in what it returns.

    Found the hard way: an earlier version returned db_path verbatim, so hitting
    /healthz against a real Postgres deployment printed the live database
    password in plain text to whoever (or whatever terminal, log, or transcript)
    made the request -- with no auth required to trigger it.
    """
    if not db_path.startswith(("postgres://", "postgresql://")):
        return db_path
    parts = urlsplit(db_path)
    netloc = parts.netloc
    if parts.password:
        netloc = netloc.replace(f":{parts.password}@", ":***@")
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))


# -- payloads -----------------------------------------------------------------

# A name that goes in a URL path segment (DELETE /v1/users/{username},
# /v1/workers/tokens/{name}): one with a slash could never be revoked or deleted.
_PATH_NAME = r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$"


class SetupIn(BaseModel):
    username: str = Field(pattern=_PATH_NAME)
    password: str = Field(min_length=12, max_length=256)
    # Only consulted when the deployment sets CASEBROKER_SETUP_TOKEN. Accepted
    # in the body as well as a bearer header so the browser setup form can send
    # it without inventing a header.
    setup_token: str | None = Field(default=None, max_length=256)


def _commit() -> str | None:
    """The commit this process was built from, when the platform says: Render
    sets RENDER_GIT_COMMIT, Actions sets GITHUB_SHA, and CASEBROKER_COMMIT is
    for anything else. The version alone moves once per commit now, but a
    number does not say WHICH commit is live; this does."""
    sha = (os.environ.get("CASEBROKER_COMMIT") or os.environ.get("RENDER_GIT_COMMIT")
           or os.environ.get("GITHUB_SHA") or "").strip()
    return sha[:8] or None


class UploadIn(BaseModel):
    """The part a node is about to upload, or asking after: the file it holds."""
    sha256: str = Field(min_length=64, max_length=64)
    bytes: int = Field(ge=1, le=1 << 50)


class WantedIn(BaseModel):
    """The cases a node holds archives of (its done folder): which parts does the broker want?"""
    case_ids: list[str] = Field(max_length=500)


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class PairStartIn(BaseModel):
    # Arrives from a machine nobody has authenticated yet, and ends up in an
    # admin's browser -- so it is a strict charset. It is also the worker id the
    # machine will lease under, and ids are hostnames and cluster prefixes, never prose.
    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
    # SHA-256 of a token the NODE generated. The raw token never comes here.
    token_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    host: str | None = Field(default=None, max_length=128)
    platform: str | None = Field(default=None, max_length=64)


class PairPollIn(BaseModel):
    user_code: str = Field(min_length=4, max_length=16)


class WorkerTokenIn(BaseModel):
    # The worker id the machine will run under, so the credential and the
    # dashboard row are the same thing. PairStartIn's charset: the name is the
    # path segment it is revoked by.
    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class UserIn(BaseModel):
    username: str = Field(pattern=_PATH_NAME)
    password: str = Field(min_length=12, max_length=256)
    # Defaults to the LESSER privilege on purpose: an operator adding a
    # colleague to watch the campaign should have to ask for admin explicitly,
    # not discover afterwards that they handed over the keys.
    role: str = Field(default="viewer")


#: A link an admin makes lasts a week unless they say otherwise: long enough for a
#: friend to get round to it, short enough that a forgotten one stops being a
#: standing door.
SHARE_DEFAULT_TTL = 7 * 24 * 3600
SHARE_MAX_TTL = 365 * 24 * 3600
#: How long the browser keeps the cookie a redeemed link sets. The link itself is
#: checked against the database on every request, so this only decides how often
#: a holder of a long-lived link has to click it again.
SHARE_COOKIE_MAX_AGE = 30 * 24 * 3600


class ShareIn(BaseModel):
    # Who it is for. The admin's own note: shown in their list, never to the
    # holder -- so it can be as blunt as it likes.
    label: str = Field(min_length=1, max_length=80)
    # Seconds the link stays valid. Omitted: a week. Explicitly null: until revoked.
    ttl_seconds: int | None = Field(default=SHARE_DEFAULT_TTL, ge=300, le=SHARE_MAX_TTL)


class ShareOpenIn(BaseModel):
    token: str = Field(min_length=8, max_length=256)


class PasswordIn(BaseModel):
    # Required when changing your OWN password, so that a borrowed session
    # cannot lock the real owner out. An admin resetting someone ELSE'S
    # password does not supply it -- the whole point of a reset is that the
    # current one is lost.
    current_password: str | None = Field(default=None, max_length=256)
    new_password: str = Field(min_length=12, max_length=256)


class RoleIn(BaseModel):
    role: str = Field(min_length=1, max_length=32)


class CaseIn(BaseModel):
    lat: float
    lon: float
    recipe: str
    city_cluster: str
    lcz: str | None = None
    spec: dict[str, Any] = Field(default_factory=dict)
    # Bounded: the column is 32-bit (a larger number was a bare 500), and a case
    # with no attempts was quarantined by the first lease call without ever running.
    priority: int = Field(default=100, ge=-2**31, le=2**31 - 1)
    max_attempts: int = Field(default=3, ge=1, le=100)
    # Free key/value labels ("campaign": "v2-pilot"): filtered by later, shown
    # on the case. Re-posting a case rewrites them.
    labels: dict[str, str] | None = None
    # A case this one is built on and waits for (docs/mrt.md): leased to no node
    # until that case is done. Must name a case the broker has.
    needs: str | None = Field(default=None, max_length=64)


class ReceiptIn(BaseModel):
    """An artifact of a case that has arrived where results are kept (DOMAIN.md, "Custody")."""
    kind: str = Field(default="archive", max_length=32)
    location: str = Field(default="master", max_length=32)
    sha256: str = Field(min_length=64, max_length=64)
    size: int | None = Field(default=None, ge=0, alias="bytes")
    path: str | None = Field(default=None, max_length=1024)
    model_config = {"populate_by_name": True}


class CancelIn(BaseModel):
    reason: str | None = Field(default=None, max_length=300)
    # Quarantine it with the reason instead of putting it back in the pool.
    park: bool = False


_LABEL_KEY = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")


def _check_labels(labels: dict[str, str] | None) -> dict[str, str] | None:
    if not labels:
        return None
    if len(labels) > 16:
        raise HTTPException(422, "at most 16 labels per case")
    for k, v in labels.items():
        if not _LABEL_KEY.match(k):
            raise HTTPException(422, f"label key {k!r}: letters, digits, '_', '.', '-', up to 32")
        if not isinstance(v, str) or not v.strip() or len(v) > 64:
            raise HTTPException(422, f"label {k!r}: a value is 1 to 64 characters")
    return {k: v.strip() for k, v in labels.items()}


class LeaseIn(BaseModel):
    # Not empty: "" made a worker row that /v1/workers/{id}/... cannot reach.
    worker_id: str = Field(min_length=1, max_length=200)
    count: int = Field(default=1, ge=1, le=64)
    lease_seconds: int = Field(default=3600, ge=60, le=MAX_LEASE_SECONDS)
    splits: list[str] | None = None
    # Where this worker is actually running -- surfaced on the dashboard and in
    # the workers table so "what machine produced this case" is answerable
    # without grepping a SLURM log. Optional: an older worker build, or one run
    # by hand, simply reports unknown.
    host: str | None = None
    cluster: str | None = None
    # Cases this worker holds a local checkpoint for (see db.lease): claimed
    # first, and handed back without spending an attempt when still leased to
    # this same worker_id. A case on another worker's live lease is not taken;
    # a pending or expired one is taken like a fresh case, attempt spent (see
    # db.lease).
    resume_case_ids: list[str] | None = Field(default=None, max_length=64)
    # WHICH CODE is asking. All optional and additive: a worker built before
    # them still leases exactly as it did. `build` is version+commit -- the
    # product version is the same for every push, so it cannot tell two nodes
    # apart -- and `recipes` are the exact recipes this build can produce.
    build: str | None = Field(default=None, max_length=96)
    version: str | None = Field(default=None, max_length=64)
    platform: str | None = Field(default=None, max_length=32)
    recipes: list[str] | None = Field(default=None, max_length=64)
    # Whether the node could fetch a mesh from the Syncthing master, which is gone
    # (2026-10-06): read only to tell a node that says nothing about continuing (from
    # before parts: handed anything, as before -- it re-meshes, and reports no parts)
    # from one that does. True no longer means it can. A node from before the removal
    # also sends `syncthing_id`, which is ignored like any unknown field.
    can_continue: bool | None = None
    # Whether the node can fetch a mesh from the BROKER (GET .../parts/mesh/blob): it is
    # then handed a case another node started, while the broker holds its mesh.
    can_continue_from_broker: bool | None = None
    # Protocol 2: what the node can do (continue_from_broker, handoff,
    # heartbeat_stage, ...), the cores it gives a case and the memory it has. All
    # kept on the worker row; cpus and mem_gb also steer what it is handed
    # (db._hardware_sql).
    features: list[Annotated[str, Field(pattern=_FEATURE_NAME)]] | None = Field(default=None, max_length=32)
    cpus: int | None = Field(default=None, ge=1, le=4096)
    mem_gb: float | None = Field(default=None, ge=0.25, le=65536)
    # The card the node may solve on, by name: shown, and steers nothing.
    gpu: str | None = Field(default=None, min_length=1, max_length=100)


class ReleaseIn_(BaseModel):
    """One published build for one platform. Named with a trailing underscore
    because ReleaseIn is already the body of POST /v1/release (giving a case
    back), which is a different meaning of the same word."""
    build: str = Field(min_length=3, max_length=96)
    platform: str = Field(min_length=3, max_length=32)
    file: str = Field(min_length=1, max_length=200)
    sha256: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-fA-F]{64}$")
    notes: str | None = Field(default=None, max_length=500)


class TargetIn(BaseModel):
    build: str | None = Field(default=None, max_length=96)
    apply: str | None = Field(default=None, max_length=16)
    # Set a target some live platform has no file for anyway. Off by default:
    # the nodes on that platform would learn they should move and could not.
    force: bool = False


class PolicyIn(BaseModel):
    require_build: bool | None = None
    blocked_builds: list[str] | None = Field(default=None, max_length=64)
    # What a worker that declares no recipes may be handed (db._undeclared_recipes).
    # Omitted leaves it as it is; null clears it, so such a worker takes anything
    # again; [] hands it nothing.
    undeclared_recipes: list[str] | None = Field(default=None, max_length=64)
    # "owner/name" on GitHub, for the commit links the panel draws from build
    # names; "" clears it.
    release_repo: str | None = Field(default=None, max_length=120)
    # Below this many declared cpus a node is handed only cases already meshed at
    # the broker (db._hardware_sql); 0 turns it off.
    small_node_cpus: int | None = Field(default=None, ge=0, le=4096)


class PromoteIn(BaseModel):
    worker_id: str = Field(min_length=1, max_length=200)
    force: bool = False


class RollbackIn(BaseModel):
    # Also refuse the build being left, to every node, at once: the kill switch.
    block: bool = False


class DrainIn(BaseModel):
    reason: str | None = Field(default=None, max_length=200)


class FleetJobIn(BaseModel):
    """One job a scheduler holds: what the Worker Fleet table lists for a job that has
    not started yet, and so has no worker row."""
    id: str = Field(min_length=1, max_length=32)
    state: str = Field(min_length=1, max_length=24)
    reason: str | None = Field(default=None, max_length=80)
    submitted_at: int | None = None
    start_at: int | None = None       # the scheduler's own estimate, when it has one


class FleetIn(BaseModel):
    cluster: str
    queued: int = Field(default=0, ge=0, le=10**9)
    running: int = Field(default=0, ge=0, le=10**9)
    detail: str | None = None
    jobs: list[FleetJobIn] | None = Field(default=None, max_length=500)


class LeaseOut(BaseModel):
    case_id: str
    lease_id: str
    expires_at: int
    attempt: int
    spec: dict[str, Any]
    # What earlier attempts already shipped (db.report_part): the mesh to continue
    # from and the directions not to solve again. Empty for a
    # case nobody has shipped anything of; a node from before parts ignores it.
    parts: list[dict[str, Any]] = Field(default_factory=list)


class PartIn(BaseModel):
    """One archive a node shipped while the case ran; see db.report_part."""
    lease_id: str = Field(min_length=1, max_length=128)
    case_id: str = Field(min_length=1, max_length=128)
    part: str = Field(min_length=1, max_length=40)
    archive: str = Field(min_length=1, max_length=210)
    sha256: str = Field(min_length=64, max_length=64)
    bytes: int | None = Field(default=None, ge=0)
    # The mesh a direction was solved on; ignored for the mesh itself.
    mesh_sha256: str | None = Field(default=None, min_length=64, max_length=64)
    # A direction's convergence entry, as the node's gate writes it into the
    # manifest -- so the node that finishes the case can say whether directions
    # solved elsewhere converged. Small; bounded like telemetry.
    verdict: dict[str, Any] | None = None


class HeartbeatIn(BaseModel):
    lease_id: str
    lease_seconds: int = Field(default=3600, ge=60, le=MAX_LEASE_SECONDS)
    detail: str | None = None
    # Protocol 2: the stage `detail` belongs to, in the node's own words
    # (stages.STAGES); stored with the progress line. A name this broker does not
    # know is kept and ignored, so a node can grow a stage before the broker does.
    stage: str | None = Field(default=None, pattern=r"^[a-z][a-z-]{0,23}$")


class CompleteIn(BaseModel):
    lease_id: str
    # Optional, and additive on purpose: a worker built before this field still
    # completes normally. It scopes the "was this already written?" check that
    # makes a lost response safe to retry -- without it that check matches any
    # done case carrying the same result_uri, which is only unique if the runner
    # made it so.
    case_id: str | None = None
    result_uri: str
    sha256: str | None = None
    bytes: int | None = None
    metrics: dict[str, Any] = Field(default_factory=dict)


class FailIn(BaseModel):
    lease_id: str
    error: str
    retryable: bool = True


class ReleaseIn(BaseModel):
    lease_id: str
    reason: str = "released"
    # Protocol 2, sequential chunks: the node solved its share on purpose and
    # passes the rest on. Refunded like any release, and kept from this host for
    # db.HANDOFF_COOLDOWN_SECONDS so another machine continues it.
    handoff: bool = False


class TelemetryIn(BaseModel):
    """One kind of structured telemetry for the case a lease holds; see
    db.post_telemetry. `case_id` is required, unlike CompleteIn's: telemetry is
    new, so there is no older node to stay compatible with, and it is what stops
    one case's report landing on another."""
    lease_id: str = Field(min_length=1, max_length=128)
    case_id: str = Field(min_length=1, max_length=128)
    kind: str = Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")
    data: dict[str, Any]



def _is_postgres_dsn(target: str) -> bool:
    return target.startswith(("postgres://", "postgresql://"))


def _split_tokens(raw: str) -> list[str]:
    return [t.strip() for t in raw.split(",") if t.strip()]


def _tokens_from_env(canonical: str, legacy: str) -> list[str]:
    """One token bucket, read from its canonical variable or the old spelling.

    The old names said what a token WAS (``CASEBROKER_TOKENS``) rather than what it
    GRANTS, so the only way to learn that the plain one is read+write -- and that the
    "readonly" one is a strictly smaller subset of it rather than an alternative to
    it -- was to read this file. ``*_WRITE_TOKENS`` / ``*_READ_TOKENS`` name the
    capability, and the legacy spellings keep working so no deployment breaks.

    Both spellings set to DIFFERENT values is refused rather than resolved by
    precedence. Two plausible intents exist there and silently honouring one leaves
    the operator believing a credential is live when it is not -- the failure mode
    is "a token you think you revoked still works", which must never be quiet.
    """
    new = _split_tokens(os.environ.get(canonical, ""))
    old = _split_tokens(os.environ.get(legacy, ""))
    if new and old and set(new) != set(old):
        raise RuntimeError(
            f"{canonical} and {legacy} are both set, to different values. "
            f"{legacy} is the deprecated spelling of {canonical}; set only one."
        )
    return new or old


# How many sync request handlers may run at once.
#
# FastAPI runs every sync endpoint in anyio's threadpool, which defaults to 40.
# That number is sized for a machine, not for a 512 MB instance whose resident
# floor is already ~280 MB once DuckDB and GDAL load -- and it buys nothing here,
# because the database work those handlers exist to do runs at most
# PG_POOL_SIZE at a time (one, under db._LOCK, on SQLite). What it does buy is 40
# simultaneous request bodies, 40 stack frames deep in scrypt or a GeoJSON parse,
# and a queue that grows until the platform kills the process. Lower is not
# slower for this workload; it is the same throughput with a bound on the worst
# case.
REQUEST_CONCURRENCY = int(os.environ.get("CASEBROKER_REQUEST_CONCURRENCY", "12"))

# How many Postgres connections the broker holds (db.PgPool), i.e. how many
# database calls run at once. One shared connection serialised everything -- a
# heartbeat waited behind a dataset page or a field insert. Four lets a scan, a
# write and two heartbeats proceed together on the self-hosted server; 1 is the
# old single connection under the lock. SQLite ignores it.
PG_POOL_SIZE = int(os.environ.get("CASEBROKER_PG_POOL", "4"))


def _apply_thread_limit() -> None:
    """Bound the running event loop's threadpool. Never fatal.

    anyio's limiter is per event loop, which is why this is a function called at
    startup rather than a value set at import: at import time there is no loop to
    set it on.
    """
    try:
        import anyio.to_thread
        anyio.to_thread.current_default_thread_limiter().total_tokens = (
            REQUEST_CONCURRENCY)
    except Exception as e:                               # noqa: BLE001
        print(f"[warn] could not bound the threadpool: {e}", file=sys.stderr)


# How many password verifications may run at once, process-wide.
#
# scrypt at RFC 7914's interactive parameters is ~16 MB per call, and that cost
# is the point -- it is what makes a stolen hash expensive. But uvicorn's default
# threadpool is 40 wide and /v1/auth/login needs no credential, so nothing
# stopped 40 simultaneous attempts asking for ~640 MB on a 512 MB instance that
# already sits at ~280 MB once DuckDB and GDAL are resident. Four at a time caps
# it near 64 MB; the cost is that a burst of logins queues rather than the
# platform killing the process mid-lease.
PASSWORD_CONCURRENCY = int(os.environ.get("CASEBROKER_PASSWORD_CONCURRENCY", "4"))
_password_slots = threading.Semaphore(PASSWORD_CONCURRENCY)


def _hash_password(password: str) -> str:
    """scrypt, under the concurrency bound. Every caller in this module goes through it."""
    with _password_slots:
        return auth.hash_password(password)


def _verify_password(password: str, stored: str) -> bool:
    """scrypt, under the concurrency bound."""
    with _password_slots:
        return auth.verify_password(password, stored)


def _may_lease_as(credential_name: str, worker_id: str) -> bool:
    """Whether a per-machine credential may claim work as ``worker_id``.

    Exact match is the workstation case. The prefix form is the CLUSTER case:
    the sbatch scripts run every SLURM task as ``phoenix-<job>-<task>``, ids
    the scheduler hands out, so one credential per task is impossible and an
    exact-match rule left clusters on the shared env token forever -- the
    un-revocable, un-attributed model per-machine credentials exist to
    replace. A credential named ``phoenix`` therefore covers everything under
    ``phoenix-``. Attribution holds at the only granularity a cluster credential
    can have: the lease records the per-task id, and the credential that
    produced it is its prefix.

    The dash is load-bearing: ``lab`` does not cover ``laboratory``.
    """
    return worker_id == credential_name or worker_id.startswith(credential_name + "-")


def _if_none_match(header: str | None, etag: str) -> bool:
    """Whether an `If-None-Match` header matches, by RFC 7232's WEAK comparison.

    The weak part is not pedantry. The deployed broker sits behind Cloudflare,
    which gzips the dashboard and, doing so, rewrites the strong ETag this app
    sends into a weak one -- the browser then sends back `W/"33c77-18d6ee..."`
    for an entity tagged `"33c77-18d6ee..."`. An exact string comparison says no
    to every one of those, which is a 304 path that can never fire in production
    while passing every test written against the app directly. Measured after
    deploying exactly that: HTTP 200, 212,087 bytes, for a request carrying the
    server's own tag back.

    A weak validator is the right comparison for a cache revalidation anyway:
    it asks "is this the same representation", which is what a browser reusing
    a cached page needs, not "is this byte-for-byte the same entity".
    """
    if not header:
        return False
    opaque = etag[2:] if etag.startswith(("W/", "w/")) else etag
    for raw in header.split(","):
        candidate = raw.strip()
        if candidate == "*":
            return True
        if candidate.startswith(("W/", "w/")):
            candidate = candidate[2:]
        if candidate == opaque:
            return True
    return False


# -- the dashboard, as the browser gets it -----------------------------------
#
# dashboard.html is one file on purpose: no build step, and the tests read the
# SHIPPED JavaScript straight out of it. Served that way it was also the slowest
# thing about the dashboard. Measured 2026-10-06 against the server deployment: the
# app answers in 2 ms, but every load moved all 461,050 bytes from the server to
# Cloudflare uncompressed (Cloudflare compressed it only on the way out), and
# none of it could be cached at the edge, so a distant viewer waited on a
# round trip to the origin for 417 KB of script and style that change only when
# the broker is deployed.
#
# So the file stays one file, and the app splits it when it first serves it:
# the <style> and the <script> become /assets/dashboard.<sha>.css and .js,
# named by their content, and the page that remains is ~44 KB. A name that
# changes whenever the content does is what makes `immutable` true: a browser
# and Cloudflare's edge (which caches .css and .js by extension) keep them for a
# year, and a deploy that changes either one publishes it under a new name. The
# shell still revalidates on every load -- it is what names the current assets.
_ASSET_CACHE = "public, max-age=31536000, immutable"


class _DashboardBundle:
    """dashboard.html split into a shell and content-named assets, each kept
    plain and gzipped. Built once per process: the file only changes with a
    deploy, which restarts the process."""

    _SPLITS = (
        ("style", "css", "text/css; charset=utf-8", '<link rel="stylesheet" href="{url}">'),
        ("script", "js", "text/javascript; charset=utf-8", '<script src="{url}"></script>'),
    )

    def __init__(self, path: pathlib.Path):
        html = path.read_text(encoding="utf-8")
        self.assets: dict[str, tuple[bytes, bytes, str]] = {}
        for tag, ext, media, link in self._SPLITS:
            # Only a bare tag, and only when there is exactly one: anything else is
            # left inline, which is slower but cannot be wrong.
            blocks = re.findall(rf"<{tag}>(.*?)</{tag}>", html, re.S)
            if len(blocks) != 1:
                continue
            body = blocks[0].encode("utf-8")
            name = f"dashboard.{hashlib.sha256(body).hexdigest()[:12]}.{ext}"
            html = html.replace(f"<{tag}>{blocks[0]}</{tag}>", link.format(url=f"/assets/{name}"), 1)
            self.assets[name] = (body, gzip.compress(body, 9, mtime=0), media)
        self.shell = html.encode("utf-8")
        self.shell_gz = gzip.compress(self.shell, 9, mtime=0)
        # WEAK, because the gzipped and the plain shell are two representations
        # of one page -- a strong tag on both would claim they are byte-identical.
        # And weak is what survives Cloudflare: measured against the server, the
        # strong tag this page used to carry did not reach the browser at all.
        self.etag = 'W/"' + hashlib.sha256(self.shell).hexdigest()[:20] + '"'
        # When THIS process built the bundle, not the file's mtime. A rollback
        # deploys an older file; judged by its mtime, a browser holding the newer
        # shell would be told "not modified" and keep asking for assets that the
        # older broker no longer has. Content served since this moment is this
        # bundle, whatever the file says.
        self.built_at = int(time.time())
        self.last_modified = email.utils.formatdate(self.built_at, usegmt=True)

    def not_modified(self, request: Request) -> bool:
        inm = request.headers.get("if-none-match")
        if inm is not None:
            return _if_none_match(inm, self.etag)
        ims = request.headers.get("if-modified-since")
        if not ims:
            return False
        try:
            when = email.utils.parsedate_to_datetime(ims)
        except (TypeError, ValueError):
            return False
        return when is not None and when.timestamp() >= self.built_at


def _accepts_gzip(request: Request) -> bool:
    return "gzip" in request.headers.get("accept-encoding", "")


def _encoded(request: Request, plain: bytes, gz: bytes, headers: dict) -> tuple[bytes, dict]:
    headers = {**headers, "Vary": "Accept-Encoding"}
    if _accepts_gzip(request):
        return gz, {**headers, "Content-Encoding": "gzip"}
    return plain, headers


def _is_unique_violation(exc: Exception) -> bool:
    """A UNIQUE refusal on either engine; psycopg is not imported here, so by SQLSTATE."""
    return isinstance(exc, sqlite3.IntegrityError) or getattr(exc, "sqlstate", None) == "23505"


def create_app(db_path: str | None = None, tokens: list[str] | None = None,
               readonly_tokens: list[str] | None = None,
               setup_token: str | None = None,
               parts_dir: str | None = None,
               push_notifier: bool | None = None) -> FastAPI:
    """Build an app bound to one database and token set(s).

    Two independent buckets, not one list with a flag on each entry: ``tokens``
    can do everything (what a worker carries), ``readonly_tokens`` can only see
    (what a shared dashboard link carries -- "send this to a friend" needs a
    credential that literally cannot lease/complete/fail/release a case or add
    new ones, not a UI that merely hides the buttons for it, since anyone can
    still curl the API directly with whatever token the link handed them).

    A factory rather than module globals, because module-global config makes the
    tests lie: each test would have to reload the module to rebind the database,
    and ``from casebroker import app`` returns the STALE module after a
    ``sys.modules`` pop (the parent package keeps its own attribute), so one
    test's connection silently serves the next test's requests. Found exactly
    that way -- a test that passed alone and failed in the suite.
    """
    from_env = db_path is None
    db_path = db_path or os.environ.get("CASEBROKER_DB", "casebroker.sqlite")
    # A deployment that resolves to SQLite is almost always a misconfiguration:
    # the container filesystem it lands on does not survive a redeploy, and the
    # campaign disappears with no error at any point -- the service comes back
    # up healthy and simply empty. Only warned when the path came from the
    # ENVIRONMENT, which is the deployment path; the test suite passes db_path
    # explicitly and stays quiet.
    if from_env and not _is_postgres_dsn(db_path):
        print(f"[warn] CASEBROKER_DB is a SQLite file ({db_path}). This does NOT "
              "survive a container redeploy. Point it at Postgres for anything "
              "that is not a laptop.", file=sys.stderr)

    if tokens is None:
        tokens = _tokens_from_env("CASEBROKER_WRITE_TOKENS", "CASEBROKER_TOKENS")
    if readonly_tokens is None:
        readonly_tokens = _tokens_from_env("CASEBROKER_READ_TOKENS",
                                           "CASEBROKER_READONLY_TOKENS")
    # Optional, and the answer to "who gets to be the admin of a broker that is
    # already on the internet?". /v1/auth/setup cannot require a session -- there
    # is nobody to authenticate as yet -- so on a public deployment the first
    # stranger to find it becomes the permanent sole admin. Setting this makes
    # setup require a secret the operator already holds. Unset keeps the open
    # first-run flow, which is right for a laptop or a broker behind a firewall.
    if setup_token is None:
        setup_token = os.environ.get("CASEBROKER_SETUP_TOKEN", "").strip() or None

    # Applied on startup rather than in the Dockerfile's CMD so it holds however
    # the app is started -- uvicorn, gunicorn, or a test client -- instead of
    # only in the one invocation someone remembered to pass a flag to.
    @contextlib.asynccontextmanager
    async def _lifespan(_app: FastAPI):
        _apply_thread_limit()
        # The first dataset aggregate after a start is the expensive one (every
        # site's country is looked up once, then remembered), so it is started
        # now, in the background, rather than by whoever first opens a case.
        try:
            dataset_cache.peek()
        except Exception as e:                           # noqa: BLE001
            print(f"[warn] could not start the dataset warm-up: {e}", file=sys.stderr)
        # Fields stored before the broker summarised them on arrival get their
        # statistics now, a few at a time so a lease never waits long behind them.
        threading.Thread(target=_summarise_stored_fields, name="field-stats", daemon=True).start()
        # Browser push (casebroker/push.py). Only for a broker configured from the
        # environment -- the deployment -- unless asked: the suite builds apps with
        # an explicit db_path, and a notifier thread outliving its test would read
        # the next test's database.
        notifier = None
        if (push_notifier if push_notifier is not None else from_env) and push.enabled():
            notifier = push.Notifier(conn, role_of=_push_role_of,
                                     store_usage=(store.usage if store is not None else None))
            notifier.start()
        app.state.push_notifier = notifier
        try:
            yield
        finally:
            if notifier is not None:
                notifier.stop()

    app = FastAPI(title="E3D Simulation Broker", version=__version__,
                  lifespan=_lifespan)
    # JSON and GeoJSON compress 5-10x and crossed from the server to Cloudflare as
    # they were. A field blob does not: it is float32, which gzip takes to 87%,
    # so it is left alone rather than paid for on a 4-core CPU. Level 6, not
    # Starlette's 9, for the same reason; and a response that set its own
    # Content-Encoding (the dashboard, precompressed) passes through untouched.
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6,
                       exclude_content_types=(*DEFAULT_EXCLUDED_CONTENT_TYPES, "application/octet-stream"))
    conn = (db.connect(db_path, pool=PG_POOL_SIZE) if _is_postgres_dsn(db_path)
            else db.connect(db_path))
    app.state.db_path = db_path
    # Per app, not per module, for the reason this is a factory at all: a
    # module-level cache would serve one test's campaign to the next test.
    # Exposed on app.state so a test can drive its clock.
    dataset_cache = dataset.DatasetCache(lambda: dataset.stream_rows(conn))
    app.state.dataset = dataset_cache

    def _summarise_stored_fields() -> None:
        try:
            total = 0
            while True:
                out = db.summarise_stored_fields(conn, limit=10)
                total += out["summarised"]
                if not out["summarised"] or not out["remaining"]:
                    break
                time.sleep(0.2)
            if total or out["remaining"]:
                print(f"[fields] summarised {total} stored field(s); {out['remaining']} still without "
                      "statistics", file=sys.stderr)
        except Exception as e:                           # noqa: BLE001
            print(f"[warn] could not summarise the stored fields: {e}", file=sys.stderr)

    def _supplied_token(request: Request) -> str:
        header = request.headers.get("authorization", "")
        prefix = "Bearer "
        return header[len(prefix):] if header.startswith(prefix) else ""

    SESSION_COOKIE = "wsb_session"
    # A second cookie rather than a second kind of session in the first: a person
    # who is logged in and opens a share link (to see what it shows) keeps their
    # login, and neither can overwrite the other.
    SHARE_COOKIE = "wsb_share"

    def _session_principal(request: Request):
        """The logged-in human behind this request, if any."""
        raw = request.cookies.get(SESSION_COOKIE)
        if not raw:
            return None
        return db.session_user(conn, auth.hash_token(raw))

    def _machine_principal(request: Request):
        """The machine behind this request's bearer token, if the token is a
        per-machine one issued from the admin UI.

        Checked against the DATABASE, not a cached environment list, which is
        what makes revocation take effect on the very next request instead of
        at the next redeploy.
        """
        supplied = _supplied_token(request)
        if not supplied:
            return None
        return db.worker_token_owner(conn, auth.hash_token(supplied))

    def _share_principal(request: Request):
        """The share link behind this request, if it carries a LIVE one.

        Either as the cookie the dashboard holds after a link was redeemed, or
        as a bearer token (a script can read with it too). Checked against the
        database every time, as a machine token is, so a revoked or expired link
        stops working on its holder's very next request.
        """
        for raw in (request.cookies.get(SHARE_COOKIE), _supplied_token(request)):
            if raw:
                link = db.live_share_link(conn, auth.hash_token(raw))
                if link:
                    return link
        return None

    def _auth_is_open() -> bool:
        """No env tokens configured AND no accounts: every caller has full
        access. Fine for a laptop smoke test, never how this should face a
        network.

        Both halves matter, and the account half was missing from everything
        that reported this posture (`/healthz`, `/v1/whoami`) while being
        present in the gates themselves. A deployment secured entirely by
        accounts -- the from-scratch path -- therefore reported "OPEN" and
        handed `scope: write` to any string at all, which made `casebroker
        health` and `casebroker token check` report the exact opposite of the
        truth on a correctly secured broker.
        """
        return not tokens and not readonly_tokens and db.count_users(conn) == 0

    def _ct_eq(a: str, b: str) -> bool:
        """Constant-time equality that cannot raise.

        `hmac.compare_digest` refuses a non-ASCII str with TypeError, and the
        credential compared here is attacker-chosen: a bearer header (which the
        server decodes as latin-1, so any byte becomes a character) or a JSON
        body. A single `\xe9` in an Authorization header used to 500 /healthz --
        an endpoint that by design needs no credential to reach, and that the
        uptime badge polls. Encoding both sides first makes every input
        comparable without changing the timing property.
        """
        return hmac.compare_digest(a.encode("utf-8", "surrogatepass"),
                                   b.encode("utf-8", "surrogatepass"))

    def _env_token_ok(supplied: str, bucket) -> bool:
        # Constant-time against each configured token, and it does not reveal
        # which one matched.
        return any(_ct_eq(supplied, t) for t in bucket)

    def require_write_token(request: Request) -> None:
        """Three ways to be allowed to write, in the order they are cheapest.

        A logged-in human, a per-machine token from the database, or one of the
        shared environment tokens. The last is the OLD model and is kept working
        on purpose: the fleet is running on one right now, and an auth change
        that strands live workers mid-lease is a worse outcome than a
        transitional period with both.
        """
        # Neither bucket configured AND no accounts means auth is OFF entirely
        # -- fine for a laptop smoke test, never how this should face a network
        # -- /healthz reports which mode it is in so a misconfigured deployment
        # is visible rather than silent. Once an account exists the service is
        # no longer open, even with no env tokens set.
        if _may_write_as(request, ("admin", "operator")):
            return
        user = _session_principal(request)
        if user:
            # Checked LAST, not on sight: a viewer's cookie rides along on every
            # request from that browser, and rejecting immediately would refuse
            # a request that also carried a perfectly good write credential.
            raise HTTPException(
                status_code=403,
                detail=f"this account is a {user['role']}; it can read the "
                       "campaign but not change it")
        if _share_principal(request):
            raise HTTPException(
                status_code=403,
                detail="this is a read-only link; it can look at the campaign "
                       "but not change it")
        raise HTTPException(status_code=401, detail="log in, or send a valid bearer token")

    def require_campaign(request: Request) -> None:
        """The write gate without the machine token, for parking and reopening
        cases: a node never calls those, and its token sits in a file on a
        shared lab PC. Adding and respec'ing cases stay on the write gate: the
        admit and move scripts post them with whatever write token they hold."""
        if _may_write_as(request, ("admin", "operator"), machine=False):
            return
        if _machine_principal(request):
            raise HTTPException(
                status_code=403,
                detail="a machine credential cannot park or reopen cases; that "
                       "needs an admin or operator login, or an environment write token")
        require_write_token(request)

    def require_node(request: Request) -> None:
        """For GET /v1/node/release: a node asks it with a bearer token, and it
        WRITES (a worker row, `unfit`, a failed update). A session cookie must
        not pass it. The cookie is SameSite=Lax, which a browser sends on a
        cross-site top-level GET, so a link in a chat would put a phantom unfit
        worker on the fleet table under whoever is logged in. Nodes never hold
        a session, so refusing one here strands nothing."""
        if _auth_is_open() or _machine_principal(request) \
                or _env_token_ok(_supplied_token(request), tokens):
            return
        raise HTTPException(status_code=401,
                            detail="a node asks this with its bearer token; a login does not")

    def require_purge(request: Request) -> None:
        """For DELETE /v1/cases, which retires a whole campaign.

        Identical to the write gate except that an `operator` session is not
        enough: adding, leasing and completing cases is the daily work, while
        deleting them and their events and footprints is the one campaign
        operation with nothing behind it. An admin passes, and so does an
        environment write token, which only whoever deploys the broker holds. A
        machine token does not: an operator can issue one, so accepting it
        here would hand every operator the purge. Nodes never purge.
        """
        if _may_write_as(request, ("admin",), machine=False):
            return
        if _machine_principal(request):
            raise HTTPException(
                status_code=403,
                detail="a machine credential cannot purge a campaign; that "
                       "needs an admin login or an environment write token")
        user = _session_principal(request)
        if user:
            raise HTTPException(
                status_code=403,
                detail=f"this account is a {user['role']}; purging a campaign "
                       "needs an admin")
        if _share_principal(request):
            raise HTTPException(
                status_code=403,
                detail="this is a read-only link; it can look at the campaign "
                       "but not change it")
        raise HTTPException(status_code=401, detail="log in, or send a valid bearer token")

    def _may_write_as(request: Request, roles: tuple[str, ...], machine: bool = True) -> bool:
        """Shared by the write and purge gates, which differ in which logged-in
        roles they accept, and in whether a machine token passes (not for purge).

        The order matters and is the same in both: a session of a sufficient
        role, then a machine token, then an environment write token. A session
        whose role is too weak falls THROUGH to the token checks rather than
        refusing on sight, so a browser that is logged in as a viewer and also
        carrying a real write token is not turned away by the cookie.
        """
        if _auth_is_open():
            return True
        user = _session_principal(request)
        if user and user["role"] in roles:
            return True
        if machine and _machine_principal(request):
            return True
        # Configuring ONLY readonly_tokens (no worker tokens at all) is a valid,
        # if unusual, deployment -- it must lock writes out entirely rather than
        # silently falling back to open, which is why this checks `tokens`
        # alone and never falls through to readonly_tokens.
        return _env_token_ok(_supplied_token(request), tokens)

    def require_read_token(request: Request) -> None:
        if _auth_is_open():
            return
        if _session_principal(request) or _machine_principal(request):
            return
        if _env_token_ok(_supplied_token(request), (*tokens, *readonly_tokens)):
            return
        # Last, and the only one of these that can say no without a reason to
        # look: a share link is the credential most likely to be dead.
        if _share_principal(request):
            return
        raise HTTPException(status_code=401, detail="log in, or send a valid bearer token")

    def require_admin(request: Request):
        """For the endpoints that manage identity itself. A machine token is
        deliberately NOT enough here: a worker credential that could mint more
        worker credentials would defeat the point of issuing them per machine.
        """
        user = _session_principal(request)
        if not user:
            raise HTTPException(status_code=401, detail="admin session required")
        if user["role"] != "admin":
            # The `role` column existed from the start and nothing read it, so
            # every account was an admin whatever its row said. An operator that
            # could mint machine credentials or create accounts would make the
            # role decorative -- and a credential it issued would outlive the
            # account that issued it.
            raise HTTPException(
                status_code=403,
                detail=f"this account is a {user['role']}; this needs an admin")
        return user

    def require_operator(request: Request):
        """For running the fleet, the way a GitHub "Maintain" role runs a repo:
        confirming a device, issuing a machine credential, making a read-only
        link, pointing nodes at an already-registered build, draining a node
        (Patrick, 2026-10-20). Nothing an operator can do here deletes, revokes,
        blocks or throws work away: revoking a link or a credential, the kill
        switch, switching nodes "now", registering or removing a build, the
        release policy, accounts and purging stay with `require_admin`
        (see `_admin_for` for the destructive form of an operator call).

        A session is required: a machine token is NOT enough, for the reason
        `require_admin` gives -- a worker credential that could mint more would
        defeat issuing them per machine. A credential an operator issues
        outlives that operator's account; revoke it under Machines.
        """
        user = _session_principal(request)
        if not user:
            raise HTTPException(status_code=401, detail="admin or operator session required")
        if user["role"] not in ("admin", "operator"):
            raise HTTPException(
                status_code=403,
                detail=f"this account is a {user['role']}; this needs an admin "
                       "or operator")
        return user

    def _admin_for(user, what: str) -> None:
        """The destructive form of a call an operator may otherwise make."""
        if user["role"] != "admin":
            raise HTTPException(
                status_code=403,
                detail=f"this account is a {user['role']}; {what} needs an admin")

    def _no_inherited_now(user) -> None:
        """Before an operator changes a target: the apply mode is stored, and one
        an admin left on "now" would make this change drop the fleet's cases
        too. It goes back to "case"; "now" is the admin's choice each time."""
        if user["role"] != "admin" and db.get_settings(conn).get("target_apply") == "now":
            db.set_setting(conn, "target_apply", "case", by=user["username"])

    def require_session(request: Request):
        """Any logged-in human, viewer included. For the endpoints a viewer must
        reach on their own behalf -- changing their own password."""
        user = _session_principal(request)
        if not user:
            raise HTTPException(status_code=401, detail="log in first")
        return user

    WriteAuth = Depends(require_write_token)
    CampaignAuth = Depends(require_campaign)
    PurgeAuth = Depends(require_purge)
    ReadAuth = Depends(require_read_token)
    AdminAuth = Depends(require_admin)
    OperatorAuth = Depends(require_operator)
    SessionAuth = Depends(require_session)

    # -- routes -------------------------------------------------------------------

    # /healthz is what the uptime badge and the deploy smoke test poll, and it
    # answered only "did FastAPI start?". That is a weaker claim than it looks:
    # the process starts fine against a database it cannot reach, so the badge
    # read "live" for a broker that could not have served a single case. When
    # this repo's own .env stopped authenticating against Supabase there was no
    # way to tell from outside whether production was in the same state.
    #
    # Cached, because anyone who can reach the service can poll this: an uncached
    # probe is a free way to make the broker open a connection per request, and
    # Supabase's pooler answers a flood of those by tripping its breaker --
    # turning the health check into the outage it exists to detect.
    _db_probe: dict[str, Any] = {"at": 0.0, "ok": None, "accounts": None}

    def _db_state() -> tuple[bool | None, bool | None]:
        """(is the database reachable, does it hold any account) -- one cached
        probe for both.

        The account count belongs in HERE, not in the handler body. Every
        database touch on this endpoint has to fail SOFT: an unguarded count
        made /healthz answer 500 during an outage instead of `db_ok: false`,
        which is the single distinction the endpoint exists to draw. The
        Dockerfile HEALTHCHECK reads a 500 as unhealthy, so a database blip
        would have restart-looped a broker that was itself fine, and
        `casebroker health` would have reported "could not reach" -- a database
        outage misdiagnosed as an unreachable service, exactly the confusion
        `db_ok` was added to remove.

        Caching it matters for the same reason the reachability probe is cached:
        this endpoint is unauthenticated and the badge polls it, so an uncached
        count is a free way to make anyone open a connection per request.
        """
        now = time.monotonic()
        if _db_probe["ok"] is not None and now - _db_probe["at"] < 30.0:
            return _db_probe["ok"], _db_probe["accounts"]
        try:
            db.ping(conn)
            ok: bool | None = True
        except Exception:                                    # noqa: BLE001
            # Deliberately not re-raised, and deliberately undetailed: this
            # endpoint is unauthenticated, so WHY a connection failed -- host,
            # role, TLS posture -- is not ours to publish. False is the whole
            # signal; the logs carry the rest.
            ok = False
        accounts: bool | None = None
        if ok:
            try:
                # Separately guarded, and separate from `select 1` on purpose: a
                # database that predates the identity tables answers the former
                # and not the latter, and that is a schema problem, not an
                # unreachable database.
                accounts = db.count_users(conn) > 0
            except Exception:                                # noqa: BLE001
                accounts = None
        _db_probe.update({"at": now, "ok": ok, "accounts": accounts})
        return ok, accounts

    def _forget_db_probe() -> None:
        """Drop the cached posture after something that changes it.

        Without this, creating the first account leaves /healthz reporting
        "OPEN" for up to the cache window -- which is precisely the moment an
        operator runs `casebroker health` to confirm the opposite, because the
        first-run instructions tell them to.
        """
        _db_probe.update({"at": 0.0, "ok": None, "accounts": None})

    # HEAD too: the shields.io uptime badge probes with HEAD, and a 405 read as "down".
    @app.api_route("/healthz", methods=["GET", "HEAD"])
    def healthz(request: Request) -> dict[str, Any]:
        # `version` is safe to expose unauthenticated -- it is already in the
        # public OpenAPI document and in the repo -- and it is what lets the
        # deploy smoke test assert that the RUNNING service is the commit that
        # was just pushed, instead of trusting a deploy's own status field.
        # "accounts" is a THIRD posture, and reporting it as OPEN was the bug
        # that made `casebroker health` exit non-zero -- its documented use as a
        # deploy gate -- against a broker that was properly locked down.
        db_ok, has_accounts = _db_state()
        # Every database touch on this endpoint has to fail SOFT -- the same rule
        # _db_state() above states, and the same bug one line further out.
        # The check below resolves a session cookie through db.session_user and
        # ANY bearer token through db.worker_token_owner (the env token included,
        # because revocation is checked against the database), so during an
        # outage a CREDENTIALLED /healthz raised where an anonymous one answered
        # db_ok: false. The dashboard's session cookie is scoped to "/", which
        # made the operator signed in to diagnose the outage the one caller who
        # could not see it: the wizard said "Waiting for the broker to answer
        # /healthz." instead of "cannot reach its database". A container
        # HEALTHCHECK carrying a credential would have restart-looped a broker
        # that was itself fine, which is what db_ok exists to prevent.
        try:
            # Not "anybody at all": a share link, a viewer and a read token are
            # credentials too, and none of them runs the broker. Open auth lets
            # everyone "write", so it is ruled out first.
            authed = not _auth_is_open() and _may_write_as(request, ("admin", "operator"))
        except Exception:                                    # noqa: BLE001
            # Failing CLOSED: the only field this gates is the DSN summary, so a
            # credential that cannot be resolved must hide it, never expose it.
            authed = False
        if tokens or readonly_tokens:
            posture = "token"
        elif has_accounts:
            posture = "accounts"
        elif has_accounts is None:
            # The database is unreachable, so whether an account exists is not
            # knowable. Saying "OPEN" here would raise a false alarm about auth
            # during what is really a database outage -- and `db_ok` below
            # already reports that outage accurately.
            posture = "unknown"
        else:
            posture = "OPEN"
        return {"ok": True, "version": __version__, "commit": _commit(),
                "auth": posture,
                # A boolean, never the count: /v1/auth/state already tells an
                # anonymous caller whether this broker has been set up, so this
                # discloses nothing new, and the exact number of operators is
                # not the internet's business.
                "accounts": has_accounts,
                # COUNTS, never values: how many credentials of each capability
                # exist is what an operator needs to answer "did my rotation
                # actually land?", and it discloses nothing usable.
                "scopes": {"write": len(tokens), "read": len(readonly_tokens)},
                # Whether a node may upload parts here (POST .../parts/{part}/upload).
                "parts_store": store is not None,
                # What a node may count on (see FEATURES): read once at its start
                # and again after an outage, in place of probing routes for a 404.
                "protocol": PROTOCOL,
                "features": sorted(FEATURES + (("part_store", "release_files") if store is not None else ())),
                # kept for older dashboards that read this field by name
                "readonly_auth": bool(readonly_tokens),
                # Whether the broker can actually REACH its database, as opposed
                # to merely having started. `ok` stays True either way: the
                # process is up, and collapsing the two would leave the badge
                # unable to tell "service down" from "database down".
                "db_ok": db_ok,
                # The DSN summary is for OPERATORS, not for the internet.
                # Masking the password is necessary but not sufficient: what is
                # left still names the exact database instance, its host, port
                # and username, which is reconnaissance handed out for free on
                # an endpoint that by design needs no credential. `db_ok` above
                # is the part a health check actually needs, and it stays
                # public; the key stays present-but-null so a client reading it
                # by name does not break.
                "db": _redact_db_target(db_path) if authed else None}


    @app.get("/v1/share-token", dependencies=[WriteAuth])
    def share_token(request: Request) -> dict[str, Any]:
        """The read-only token, for building a shareable link. An ADMIN session
        or an environment write token.

        This is not an escalation, which is the only reason it can exist: a write
        token already passes every read gate, so a caller who can call this can
        already do strictly more than the credential it returns. Handing them the
        lesser one discloses nothing they could not otherwise reach.

        But the token it returns cannot be revoked short of a redeploy, so a
        credential that CAN be (a machine token, an operator account) must not
        fetch it: revoking that one would not end its read access.

        It exists because the alternative was worse in practice -- the dashboard
        asked an operator to go and fetch CASEBROKER_READ_TOKENS out of the
        hosting provider's environment tab and paste it into a form, which is a
        procedure that ends with production credentials in clipboards and chat
        messages. One click that never shows the value is safer than a workflow
        that requires copying a secret by hand.

        404 rather than an empty string when no read token is configured: the
        dashboard must say "no read-only token is set on this broker" instead of
        silently offering a link that cannot authenticate.
        """
        if not _may_write_as(request, ("admin",), machine=False):
            raise HTTPException(
                403, "the read-only token cannot be revoked, so only an admin or an "
                     "environment write token may fetch it; make a share link "
                     "instead (Settings > Sharing, POST /v1/shares)")
        if not readonly_tokens:
            raise HTTPException(404, "no read-only token is configured on this broker")
        return {"token": readonly_tokens[0]}

    @app.get("/v1/whoami")
    def whoami(request: Request) -> dict[str, Any]:
        """What can the presented token do? Deliberately unauthenticated.

        Holding a token string, the only previous way to discover its capability was
        to attempt a mutating call and see whether it 401'd -- which means the way to
        find out was to try to change production data. This answers it directly, and
        answers it the same way the real dependencies do (same constant-time compare,
        same buckets), so it cannot drift from what the gates actually enforce.

        200 in every case, including a bad token (`scope: "none"`): distinguishing
        "this credential is wrong" from "the broker is unreachable" is the entire
        point, and a 401 would conflate them. This reveals no more than any guarded
        endpoint already does -- the token is either in a bucket or it is not.
        """
        # Most specific principal first, so the answer names WHICH credential
        # was recognised rather than merely what it can do.
        user = _session_principal(request)
        if user:
            # The same roles require_write_token lets through.
            return {"scope": "write" if user["role"] in ("admin", "operator") else "read",
                    "auth": "session", "user": user["username"],
                    "role": user["role"]}
        machine = _machine_principal(request)
        if machine:
            # Previously absent, and the reason the documented worker
            # onboarding aborted: setup_windows.ps1 (since retired with the Python
            # worker) ran `token check --expect write` against this endpoint, and a dashboard-issued per-machine
            # token -- the credential the docs tell you to use -- came back
            # `scope: none`.
            return {"scope": "write", "auth": "machine", "machine": machine["name"]}
        supplied = _supplied_token(request)
        if _env_token_ok(supplied, tokens):
            return {"scope": "write", "auth": "token"}
        if _env_token_ok(supplied, readonly_tokens):
            return {"scope": "read", "auth": "token"}
        if _share_principal(request):
            return {"scope": "read", "auth": "share"}
        if _auth_is_open():
            return {"scope": "write", "auth": "OPEN",
                    "detail": "no tokens and no accounts; every caller has full access"}
        return {"scope": "none", "auth": "token"}

    bundle: list[_DashboardBundle] = []

    def _bundle() -> _DashboardBundle:
        if not bundle:
            bundle.append(_DashboardBundle(_STATIC_DIR / "dashboard.html"))
        return bundle[0]

    @app.get("/", include_in_schema=False)
    def dashboard(request: Request) -> Response:
        """A minimal ops UI: campaign status, workers, one-case lookup. Vanilla HTML/JS,
        no build step, no external requests other than to this broker's own API.

        The conditional request is answered HERE. `FileResponse` computed an ETag
        and then ignored the `If-None-Match` the browser sent back, so every load
        re-downloaded the whole page; measured against the deployed broker, a
        request carrying the exact ETag the server had just issued came back
        `200` with all 203,794 bytes. Both validators are honoured, because
        `Last-Modified` is the one Cloudflare was seen to pass through.

        `no-cache` rather than a max-age, deliberately: the shell must never be
        served stale from a cache after a deploy -- it names the current assets,
        and talks to this broker's API. `no-cache` means "revalidate every time",
        and the 304 makes that round trip carry no payload."""
        b = _bundle()
        headers = {"ETag": b.etag, "Last-Modified": b.last_modified, "Cache-Control": "no-cache"}
        if b.not_modified(request):
            return Response(status_code=304, headers=headers)
        body, headers = _encoded(request, b.shell, b.shell_gz, headers)
        return Response(content=body, media_type="text/html; charset=utf-8", headers=headers)

    @app.get("/assets/{name}", include_in_schema=False)
    def dashboard_asset(name: str, request: Request) -> Response:
        """The dashboard's script and style, under names that ARE their content
        hash: cacheable for a year, at the edge and in the browser, because a
        changed file is a different name. A name from an earlier deploy is a 404
        -- the shell that asked for it was itself revalidated away."""
        asset = _bundle().assets.get(name)
        if asset is None:
            raise HTTPException(404, "no such asset")
        plain, gz, media = asset
        body, headers = _encoded(request, plain, gz, {"Cache-Control": _ASSET_CACHE})
        return Response(content=body, media_type=media, headers=headers)


    # -- identity: who you are, and which machine that is -------------------

    @app.get("/v1/auth/state")
    def auth_state(request: Request) -> dict[str, Any]:
        """What the login UI needs before anything is entered.

        Unauthenticated on purpose -- it is what tells a first-time visitor
        whether to show the SETUP form or the LOGIN form, and it leaks nothing
        beyond "does this deployment have an account yet", which is already
        obvious from whether logging in is possible.
        """
        user = _session_principal(request)
        # A person who is logged in is that person, whatever else the browser
        # holds. Otherwise a visitor through a share link: a viewer who is nobody.
        share = None if user else _share_principal(request)
        return {
            "needs_setup": db.count_users(conn) == 0,
            # So the setup form can ask for the bootstrap secret up front
            # instead of failing the submit. Whether one is REQUIRED is not
            # itself a secret; its value never leaves the server.
            "setup_token_required": bool(setup_token or tokens or readonly_tokens)
                                    and db.count_users(conn) == 0,
            "user": user["username"] if user else None,
            "role": user["role"] if user else ("viewer" if share else None),
            # Set while this visitor is looking through a share link. Only WHEN
            # it ends: the label is the admin's private note on the link, and
            # the holder is not told it.
            "share": {"expires_at": share["expires_at"]} if share else None,
            # An env token still works; the UI says so, so the transition is
            # visible rather than a mystery when a pasted token keeps working.
            "env_tokens": bool(tokens or readonly_tokens),
            # So the dashboard's role pickers offer exactly what this broker
            # accepts. Restating the list in the page would let the two drift,
            # and the drift shows up as a 400 at the moment someone is trying to
            # add a colleague. The names are public -- they are in the docs and
            # in every auth response -- so this leaks nothing.
            "roles": list(db.ROLES),
        }

    @app.post("/v1/auth/setup")
    def auth_setup(body: SetupIn, request: Request, response: Response) -> dict[str, Any]:
        """Create the FIRST account. Open only while there are none.

        This is the one endpoint that cannot require authentication -- there is
        nobody to authenticate as yet -- so it closes permanently the moment it
        succeeds. A second caller gets 409, not another admin.
        """
        if db.count_users(conn) > 0:
            raise HTTPException(409, "already set up -- log in instead")
        # WHO may claim the first account.
        #
        # Nobody can be authenticated here -- there is no account yet -- so the
        # question is whether this deployment already holds a credential that
        # identifies its operator. If it does, setup must demand one.
        #
        # Without this, a broker running on a shared env token -- which is
        # EXACTLY what production looks like before anyone has set it up -- hands
        # its permanent admin account, and with it the power to mint machine
        # credentials, to the first stranger who finds the form. Read tokens are
        # deliberately not accepted: a credential that cannot change the campaign
        # must not be able to create the account that can.
        if setup_token:
            accepted = [setup_token]
            hint = "the setup token (CASEBROKER_SETUP_TOKEN)"
        elif tokens:
            accepted = list(tokens)
            hint = "one of its write tokens (CASEBROKER_WRITE_TOKENS)"
        elif readonly_tokens:
            # Locked for writes (see _may_write_as), so not "nothing configured".
            raise HTTPException(
                403, "this broker has read tokens only; set CASEBROKER_SETUP_TOKEN "
                     "to create its first account")
        else:
            accepted = []       # nothing configured: a laptop, or behind a firewall
            hint = ""
        if accepted:
            # EITHER carrier. Giving the header precedence would mean a stale
            # bearer token left in a client's config blocked a correct body value.
            offered = [t for t in (_supplied_token(request), body.setup_token or "") if t]
            if not any(_ct_eq(o, a) for o in offered for a in accepted):
                # 403 rather than 401: the caller is not expected to have a
                # session, so "authenticate yourself" would be misleading.
                raise HTTPException(
                    403, f"this broker requires {hint} to create its first account")
        if len(body.password) < 12:
            # Length over composition rules: this guards a service reachable
            # from the internet, and a short password is the only property that
            # reliably predicts a guessable one.
            raise HTTPException(400, "password must be at least 12 characters")
        # Explicitly admin: this is the account that has to be able to create
        # every other one, and UserIn defaults the other direction.
        user = db.create_user(conn, body.username,
                              _hash_password(body.password), role="admin")
        _forget_db_probe()          # this deployment is no longer "OPEN"
        _issue_session(request, response, user["id"])
        return {"username": user["username"], "role": user["role"]}

    def _is_https(request: Request) -> bool:
        """Whether this request arrived over TLS.

        Drives the cookie's Secure flag, and getting it wrong fails in a way
        that gives no clue: a Secure cookie sent over http is DISCARDED by the
        client silently, so login appears to succeed and the next request is
        anonymous. Setting it from a static config is the footgun -- production
        and localhost would need different values and nobody would remember.

        X-Forwarded-Proto first because Render (like every TLS-terminating
        proxy) speaks plain http to the app, so request.url.scheme alone would
        say "http" in production and drop the Secure flag exactly where it
        matters most.
        """
        forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip()
        if forwarded:
            return forwarded == "https"
        return request.url.scheme == "https"

    def _issue_session(request: Request, response: Response, user_id: int) -> str:
        raw = auth.new_token()
        db.start_session(conn, user_id, auth.hash_token(raw), auth.session_expiry())
        response.set_cookie(
            SESSION_COOKIE, raw,
            max_age=auth.SESSION_TTL_SECONDS,
            httponly=True,      # JavaScript must never be able to read it
            samesite="lax",     # a cross-site POST must not carry it
            secure=_is_https(request),
            path="/",
        )
        return raw

    # Failed logins, for the throttle below. In-process, so it resets on a
    # redeploy and is per worker process -- the honest scope for it. The goal is
    # to make ONLINE guessing impractical against a handful of lab accounts, not
    # to survive a distributed attack; scrypt already makes each attempt cost
    # ~100 ms, and this caps how many of those an attacker gets.
    _login_failures: dict[str, list[float]] = {}
    _login_lock = threading.Lock()
    LOGIN_FAIL_WINDOW = 300.0
    LOGIN_FAIL_LIMIT = 10
    # Higher than the per-account limit because one address is legitimately many
    # people behind a TLS-terminating proxy or a university NAT, but still a hard
    # ceiling on how much scrypt an anonymous caller can buy.
    LOGIN_FAIL_ADDR_LIMIT = 25
    # The username is attacker-chosen and need not exist, so without a cap an
    # anonymous caller can grow this map indefinitely. Well above any real
    # deployment's account count, and evicting the stalest entry is correct
    # behaviour rather than a mere safeguard: the stalest is also the one whose
    # window is most likely to have expired anyway.
    LOGIN_FAIL_MAX_KEYS = 4096

    def _client_addr(request: Request) -> str:
        """The caller's address, for the anonymous throttles.

        The SOCKET address, not X-Forwarded-For: that header's leftmost value
        is supplied by the caller, so keying on it would let an attacker rotate
        it and evade the throttle entirely. But as deployed (Cloudflare -> the
        host's reverse proxy -> this container, deploy/self-hosted) the socket
        peer is the docker bridge for EVERY caller on the internet, so one
        bucket held the whole world: 25 bad logins from anywhere locked every
        human out for five minutes, and ten pairing requests stopped every
        machine from pairing. Cloudflare OVERWRITES CF-Connecting-IP with the
        visitor's address, so it is honoured -- only when the peer is a private
        or loopback address, i.e. a proxy on this host; a broker facing the
        network directly ignores it.
        shortcut: a caller who reaches the host proxy without going through
        Cloudflare can forge the header and rotate buckets; the per-username
        bucket and the scrypt semaphore still bound what that buys. A trusted
        proxy list is the upgrade if the origin is ever reachable that way.
        """
        peer = request.client.host if request.client else "?"
        forwarded = request.headers.get("cf-connecting-ip", "").strip()
        if forwarded:
            try:
                if ipaddress.ip_address(peer).is_private:
                    return forwarded
            except ValueError:          # "testclient", or no address at all
                pass
        return peer

    def _throttle_key(request: Request, username: str) -> str:
        return f"{username}|{_client_addr(request)}"

    @app.post("/v1/auth/login")
    def auth_login(body: LoginIn, request: Request, response: Response) -> dict[str, Any]:
        key = _throttle_key(request, body.username)
        now = time.monotonic()
        # The slot is RESERVED before the password is checked, and released
        # again only on success. Counting a failure afterwards instead would
        # bound nothing under concurrency: verify_password is ~100 ms of scrypt,
        # so a whole wave of simultaneous attempts passes the check while the
        # count is still zero and only the NEXT wave sees the failures. Measured
        # at 15 attempts admitted against a limit of 10 before this.
        # TWO buckets, and the address one is the load-bearing half. Keying only
        # on `username|address` bounded nothing an attacker cares about: the
        # username is attacker-chosen and need not exist, so every attempt with a
        # fresh username opened a fresh bucket and the limit never applied. Each
        # of those attempts is a full scrypt -- ~100 ms and ~16 MB by design --
        # from an endpoint that needs no credential to reach.
        addr_key = f"|addr|{_client_addr(request)}"
        with _login_lock:
            for k, limit in ((key, LOGIN_FAIL_LIMIT),
                             (addr_key, LOGIN_FAIL_ADDR_LIMIT)):
                recent = [t for t in _login_failures.get(k, [])
                          if now - t < LOGIN_FAIL_WINDOW]
                if len(recent) >= limit:
                    _login_failures[k] = recent
                    raise HTTPException(
                        429, "too many failed logins from this address; "
                             "wait a few minutes")
                _login_failures[k] = recent + [now]
            if len(_login_failures) > LOGIN_FAIL_MAX_KEYS:
                stalest = min(_login_failures, key=lambda k: _login_failures[k][-1])
                _login_failures.pop(stalest, None)
        user = db.get_user(conn, body.username)
        # Verify even when the user does not exist, against a decoy hash, so a
        # wrong USERNAME and a wrong PASSWORD take the same time. Otherwise the
        # response time enumerates accounts. The decoy is precomputed at import
        # (auth.DECOY_HASH) rather than built here: building it is itself a full
        # scrypt, which made a miss cost exactly twice a hit.
        stored = user["password_hash"] if user else auth.DECOY_HASH
        # Bounded, because scrypt is ~16 MB a call and the threadpool is 40 wide:
        # unbounded, 40 simultaneous logins ask for ~640 MB on a 512 MB instance
        # that already sits at ~280 MB once the geo libraries are resident. The
        # queue costs a slow login under load; the alternative is the platform
        # killing the process, which is what actually happened to this service.
        ok = _verify_password(body.password, stored)
        if not ok or not user:
            # The reservation above stands as the failure record.
            raise HTTPException(401, "wrong username or password")
        with _login_lock:
            _login_failures.pop(key, None)      # success releases the whole run
            _login_failures.pop(addr_key, None)
        # The one place a sweep costs nothing and cannot be forgotten: expiry is
        # already enforced at read time, so this only stops the table growing
        # without bound over a long-lived campaign.
        db.purge_expired_sessions(conn)
        _issue_session(request, response, user["id"])
        return {"username": user["username"], "role": user["role"]}

    @app.post("/v1/auth/logout")
    def auth_logout(request: Request, response: Response) -> dict[str, Any]:
        raw = request.cookies.get(SESSION_COOKIE)
        if raw:
            db.end_session(conn, auth.hash_token(raw))
        response.delete_cookie(SESSION_COOKIE, path="/")
        # Both: logging out of this browser leaves nothing of the broker behind
        # in it, a share link's cookie included ("Leave this view").
        response.delete_cookie(SHARE_COOKIE, path="/")
        return {"ok": True}

    # -- share links -------------------------------------------------------
    #
    # How a friend looks at the dashboard without an account. An admin makes a
    # link (POST /v1/shares); the friend's browser trades the token in it for a
    # cookie (POST /v1/auth/share) and the token leaves the address bar; every
    # read after that is checked against the database, so DELETE /v1/shares/{id}
    # ends it at once. Only the hash of a token is ever stored.

    @app.post("/v1/auth/share")
    def auth_share(body: ShareOpenIn, request: Request, response: Response) -> dict[str, Any]:
        """Redeem a share link: trade its token for a read-only cookie.

        Unauthenticated by necessity -- the visitor has nothing else -- so it is
        throttled per address on tokens this broker does not know. A token that
        is known but dead (expired, withdrawn) is NOT counted: holding it already
        proves the link was given to you, and a friend retrying a stale link
        should be told so, not locked out.

        Someone who is already logged in keeps their login and gets no cookie:
        they can already see more than the link shows, and a second identity in
        the same browser would only make "log out" mean two things. The reply
        says so, so the page can tell them to open the link in a private window
        if they want to see what the friend sees.
        """
        addr_key = f"|share|{_client_addr(request)}"
        now_m = time.monotonic()
        with _login_lock:
            recent = [t for t in _login_failures.get(addr_key, [])
                      if now_m - t < LOGIN_FAIL_WINDOW]
            # An address with nothing to remember is not kept: a redeemed link
            # must not grow this map by a key per visitor.
            if recent:
                _login_failures[addr_key] = recent
            else:
                _login_failures.pop(addr_key, None)
            if len(recent) >= LOGIN_FAIL_ADDR_LIMIT:
                raise HTTPException(
                    429, "too many attempts with a link this broker does not know; "
                         "wait a few minutes")
        link = db.share_link_by_token(conn, auth.hash_token(body.token))
        state = db.share_link_state(link) if link else None
        if state != "live":
            if state is None:
                with _login_lock:
                    _login_failures.setdefault(addr_key, []).append(now_m)
                    if len(_login_failures) > LOGIN_FAIL_MAX_KEYS:
                        stalest = min(_login_failures, key=lambda k: _login_failures[k][-1]
                                      if _login_failures[k] else 0.0)
                        _login_failures.pop(stalest, None)
                raise HTTPException(
                    401, "this broker does not know that link; it may have been cut "
                         "short when it was copied")
            raise HTTPException(
                410, "this link has " + ("expired" if state == "expired" else "been withdrawn")
                     + "; ask whoever sent it for a new one")
        user = _session_principal(request)
        if user:
            # Not counted as an open: "last seen" and "opened" are how an admin
            # learns that the PERSON looked, and their own preview in the same
            # browser would read as the friend having done it.
            return {"ok": True, "already_signed_in": True,
                    "user": user["username"], "role": user["role"]}
        db.note_share_link_opened(conn, link["id"])
        now = int(time.time())
        remaining = None if link["expires_at"] is None else int(link["expires_at"]) - now
        max_age = SHARE_COOKIE_MAX_AGE if remaining is None else max(60, min(remaining, SHARE_COOKIE_MAX_AGE))
        response.set_cookie(
            SHARE_COOKIE, body.token,
            max_age=max_age,
            httponly=True,      # JavaScript must never be able to read it
            samesite="lax",
            secure=_is_https(request),
            path="/",
        )
        return {"ok": True, "expires_at": link["expires_at"]}

    @app.get("/v1/shares")
    def list_shares(user=OperatorAuth) -> dict[str, Any]:
        """Every link on record, live or not, with when it was last used. The
        token is not here and cannot be got back: see create_share."""
        return {"shares": db.list_share_links(conn)}

    @app.post("/v1/shares")
    def create_share(body: ShareIn, request: Request, user=OperatorAuth) -> dict[str, Any]:
        """Make a read-only link and return it ONCE.

        Admin-only, and never an escalation: the link sees what a `viewer`
        account sees, which the admin who makes it can already see. It is a
        credential, so only its hash is stored -- a response that could be asked
        for again is a token an attacker could read out of the database -- and it
        rides in the URL's FRAGMENT, which a browser does not send to the server
        or put in a Referer, so the broker's own access log never holds it.
        """
        label = body.label.strip()
        if not label or not label.isprintable():
            raise HTTPException(422, "label: say who it is for, in plain text")
        raw = auth.new_token()
        now = int(time.time())
        expires_at = None if body.ttl_seconds is None else now + body.ttl_seconds
        try:
            link = db.create_share_link(conn, label, auth.hash_token(raw),
                                        created_by=user["username"],
                                        expires_at=expires_at, now=now)
        except ValueError:
            raise HTTPException(
                409, f"{db.MAX_ACTIVE_SHARE_LINKS} links are live already; revoke one "
                     "you no longer need, then make this one")
        link["state"] = "live"
        scheme = "https" if _is_https(request) else "http"
        host = request.headers.get("host") or request.url.netloc
        return {**link, "token": raw, "url": f"{scheme}://{host}/#share={raw}",
                "hint": "copy it now -- only its hash is stored, so it cannot be shown again"}

    @app.delete("/v1/shares/{link_id}")
    def revoke_share(link_id: int, user=AdminAuth) -> dict[str, Any]:
        """Take a link back. Effective on its holder's next request: the check
        is a row read, not something a cookie carries."""
        if not db.revoke_share_link(conn, link_id, by=user["username"]):
            raise HTTPException(404, f"no live link numbered {link_id}")
        return {"id": link_id, "revoked": True}

    # -- per-machine credentials -------------------------------------------

    @app.get("/v1/workers/tokens")
    def list_tokens(user=OperatorAuth) -> dict[str, Any]:
        """Every machine credential, with when it was last used.

        `last_seen_at` is the question a shared secret could never answer: which
        box is this, and is it still alive?
        """
        return {"tokens": db.list_worker_tokens(conn)}

    # -- pairing: a machine asks, an admin or operator approves in the browser ---
    #
    # What `E3D --setup-sim-node` talks to. The old enrolment needed an
    # admin to type their PASSWORD on every simulation node, which is the wrong
    # place for it: those are shared cluster logins and lab boxes. Here the node
    # shows a short code and opens the dashboard; whoever is already signed in as
    # an admin or operator confirms the code matches and clicks Approve. Nothing
    # secret is ever typed on the node.
    #
    # The node generates its own token and sends only the hash (see the pairings
    # table in db.py), so approval is a row insert and there is no moment at
    # which the broker holds a readable credential.
    _PAIR_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"     # no 0/O, 1/I
    _pair_starts: dict[str, list[float]] = {}
    PAIR_START_WINDOW = 600.0
    PAIR_START_LIMIT = 10

    def _norm_code(code: str) -> str:
        return "".join(ch for ch in code.upper() if ch.isalnum())

    def _show_code(code: str) -> str:
        return code[:4] + "-" + code[4:]

    @app.post("/v1/pair/start")
    def pair_start(body: PairStartIn, request: Request) -> dict[str, Any]:
        """Ask to join. Unauthenticated by necessity -- the machine has nothing to
        authenticate with yet -- so it is throttled per address and the queue is
        bounded, and the only thing it can cause is a card in an admin's browser.
        """
        addr = _client_addr(request)
        now_m = time.monotonic()
        with _login_lock:
            recent = [t for t in _pair_starts.get(addr, []) if now_m - t < PAIR_START_WINDOW]
            if len(recent) >= PAIR_START_LIMIT:
                _pair_starts[addr] = recent
                raise HTTPException(429, "too many pairing requests from this address; "
                                         "wait a few minutes")
            _pair_starts[addr] = recent + [now_m]
            if len(_pair_starts) > 4096:
                _pair_starts.pop(min(_pair_starts, key=lambda k: _pair_starts[k][-1]), None)

        last: Exception | None = None
        for _ in range(5):                  # a user_code collision is a retry, not an error
            code = "".join(secrets.choice(_PAIR_ALPHABET) for _ in range(8))
            try:
                made = db.create_pairing(conn, code, body.name, body.token_hash,
                                         host=body.host, platform=body.platform,
                                         requested_ip=addr)
                break
            except ValueError as e:
                reason = str(e)
                if reason == "name-in-use":
                    raise HTTPException(
                        409, f"{body.name!r} already has a live credential. Revoke it in "
                             "the dashboard (Settings > Machines) first, or pick another "
                             "name with --name.") from e
                if reason == "token-in-use":
                    raise HTTPException(409, "that token is already registered; "
                                             "generate a new one") from e
                raise HTTPException(429, "too many machines are waiting for approval; "
                                         "ask an admin to clear the queue") from e
            except Exception as e:          # noqa: BLE001 -- UNIQUE(user_code)
                last = e
        else:
            raise HTTPException(503, "could not allocate a pairing code") from last

        scheme = "https" if _is_https(request) else "http"
        host = request.headers.get("host") or request.url.netloc
        return {"user_code": _show_code(code),
                "verification_url": f"{scheme}://{host}/?pair={_show_code(code)}",
                "expires_in": made["expires_at"] - int(time.time()),
                "interval": 3}

    @app.post("/v1/pair/poll")
    def pair_poll(body: PairPollIn, request: Request) -> dict[str, Any]:
        """Has it been approved yet? Proven by presenting the token itself: only
        the machine that started this pairing can produce a token with this hash.
        An unknown code and a wrong token get the same 404, so the endpoint cannot
        be used to find out which codes are live.
        """
        supplied = _supplied_token(request)
        row = db.get_pairing(conn, _norm_code(body.user_code))
        if (not supplied or row is None
                or not _ct_eq(auth.hash_token(supplied), row["token_hash"])):
            raise HTTPException(404, "no such pairing")
        out: dict[str, Any] = {"status": row["status"], "name": row["name"]}
        if row["status"] == "pending":
            out["expires_in"] = max(0, row["expires_at"] - int(time.time()))
        return out

    @app.get("/v1/pair/pending")
    def pair_pending(user=OperatorAuth) -> dict[str, Any]:
        rows = db.list_pending_pairings(conn)
        for r in rows:
            r["user_code"] = _show_code(r["user_code"])
        return {"pending": rows}

    def _resolve(user_code: str, approve: bool, user) -> dict[str, Any]:
        status = db.resolve_pairing(conn, _norm_code(user_code), approve, user["username"])
        if status == "missing":
            raise HTTPException(404, "no such pairing request")
        if status == "expired":
            raise HTTPException(410, "that request expired; run the setup on the machine again")
        if status == "conflict":
            raise HTTPException(409, "that name or token was claimed by another credential "
                                     "in the meantime; run the setup on the machine again")
        return {"status": status}

    @app.post("/v1/pair/{user_code}/approve")
    def pair_approve(user_code: str, user=OperatorAuth) -> dict[str, Any]:
        return _resolve(user_code, True, user)

    @app.post("/v1/pair/{user_code}/deny")
    def pair_deny(user_code: str, user=OperatorAuth) -> dict[str, Any]:
        return _resolve(user_code, False, user)

    @app.post("/v1/workers/tokens")
    def issue_token(body: WorkerTokenIn, user=OperatorAuth) -> dict[str, Any]:
        """Mint a credential for one machine and return it ONCE.

        Only the hash is stored, so this response is the only time the token
        exists in readable form. That is deliberate: a credential the server can
        show you again is a credential an attacker can read out of the database.
        """
        raw = auth.new_token()
        try:
            db.create_worker_token(conn, body.name, auth.hash_token(raw),
                                   created_by=user["username"])
        except Exception as exc:
            if not _is_unique_violation(exc):
                raise           # an outage is not a name clash
            # UNIQUE(name), and only for a LIVE credential: re-issuing over one
            # would silently strand whichever token the box is actually using.
            # A revoked one is reclaimed instead (see db.create_worker_token),
            # so "revoke it first" is now advice that works rather than the
            # dead end it used to be.
            raise HTTPException(409, f"{body.name!r} already has a live credential. "
                                     "Revoke it first, then issue a new one -- that "
                                     "reclaims the name.")
        return {"name": body.name, "token": raw,
                "hint": "copy it now -- only its hash is stored, so it cannot be shown again"}

    @app.delete("/v1/workers/tokens/{name}")
    def revoke_token(name: str, user=AdminAuth) -> dict[str, Any]:
        """Revoke one machine. Effective on its next request: the check is a row
        read, not a cached environment variable, so there is no redeploy."""
        if not db.revoke_worker_token(conn, name):
            raise HTTPException(404, f"no active token named {name!r}")
        return {"name": name, "revoked": True}

    # -- accounts ----------------------------------------------------------
    #
    # Until these existed there was exactly ONE way an account could come into
    # being -- the one-shot /v1/auth/setup -- and no way at all to add a second
    # operator, change a password, or recover from a forgotten one. A lab
    # broker with one permanent credential and no reset is a deployment one
    # departure away from being unmanageable.

    @app.get("/v1/users")
    def list_accounts(user=AdminAuth) -> dict[str, Any]:
        return {"users": db.list_users(conn)}

    @app.post("/v1/users")
    def create_account(body: UserIn, user=AdminAuth) -> dict[str, Any]:
        """Add an account. Admin-only, and never a way to escalate: the caller
        is already an admin, so it grants nothing it does not itself hold.

        Defaults to `viewer` rather than `operator`: the least privilege that is
        still useful is the right default for the endpoint a script calls, and
        the caller has to say `operator` or `admin` on purpose.
        """
        if body.role not in db.ROLES:
            raise HTTPException(400, "role must be one of %s" % ", ".join(db.ROLES))
        try:
            created = db.create_user(conn, body.username,
                                     _hash_password(body.password), role=body.role)
        except Exception as exc:
            if not _is_unique_violation(exc):
                raise           # an outage is not a name clash
            # UNIQUE(username). Deliberately not "does this user exist?" as a
            # separate probe -- this endpoint is admin-only, so there is no
            # enumeration concern, but one code path is one thing to get wrong.
            raise HTTPException(409, f"an account named {body.username!r} already exists")
        _forget_db_probe()
        return {"username": created["username"], "role": created["role"]}

    @app.delete("/v1/users/{username}")
    def delete_account(username: str, user=AdminAuth) -> dict[str, Any]:
        try:
            removed = db.delete_user(conn, username)
        except ValueError as exc:
            raise HTTPException(409, str(exc))
        if not removed:
            raise HTTPException(404, f"no account named {username!r}")
        _forget_db_probe()
        return {"username": username, "deleted": True}

    @app.post("/v1/users/{username}/role")
    def set_account_role(username: str, body: RoleIn, user=AdminAuth) -> dict[str, Any]:
        try:
            changed = db.set_role(conn, username, body.role)
        except ValueError as exc:
            # Covers both an unknown role and demoting the last admin, which is
            # the one change that can leave a deployment unmanageable.
            raise HTTPException(409, str(exc))
        if not changed:
            raise HTTPException(404, f"no account named {username!r}")
        return {"username": username, "role": body.role}

    @app.post("/v1/users/{username}/password")
    def change_password(username: str, body: PasswordIn, request: Request,
                        response: Response, caller=SessionAuth) -> dict[str, Any]:
        """Change your own password, or -- as an admin -- reset someone else's.

        Changing your OWN requires the current one even for an admin: a session
        cookie that leaked from a logged-in laptop should not be enough to lock
        the actual owner out of their account.
        """
        target = db.get_user(conn, username)
        if not target:
            raise HTTPException(404, f"no account named {username!r}")
        if caller["username"] == username:
            # The login counter, reserved before the check as auth_login does: a
            # stolen cookie otherwise guesses the password here with no limit.
            key, now = _throttle_key(request, username), time.monotonic()
            with _login_lock:
                recent = [t for t in _login_failures.get(key, []) if now - t < LOGIN_FAIL_WINDOW]
                if len(recent) >= LOGIN_FAIL_LIMIT:
                    raise HTTPException(429, "too many wrong passwords; wait a few minutes")
                _login_failures[key] = recent + [now]
            if not body.current_password or not _verify_password(
                    body.current_password, target["password_hash"]):
                raise HTTPException(403, "current password is wrong")
            with _login_lock:
                _login_failures.pop(key, None)
        elif caller["role"] != "admin":
            raise HTTPException(403, "only an admin can reset another account's password")
        db.set_password(conn, username, _hash_password(body.new_password))
        if caller["username"] == username:
            # set_password revoked every session this account held, this one
            # included. Re-issue so changing your own password does not log you
            # out of the tab you changed it in.
            _issue_session(request, response, caller["id"])
        return {"username": username, "password_changed": True,
                "sessions_revoked": True}


    @app.post("/v1/cases", dependencies=[WriteAuth])
    def add_cases(cases: list[CaseIn]) -> dict[str, Any]:
        """Append cases to the campaign. Safe to re-run: existing ids are skipped,
        so growing 5k -> 15k is 'post the new list' and nothing else.

        **Sites that are not on land are dropped here**, and reported back rather
        than refused. The sampler's LCZ raster reads snow, ice and open water as
        built classes, and its purity test cannot catch that -- a uniformly
        misread ice sheet is 100% "pure" -- so the draw has produced sites in
        Antarctica and in the open ocean. Its polar gate handles the poles by
        latitude, which by construction cannot catch 7.5N 37.5W in the middle of
        the Atlantic.

        Dropped rather than rejecting the batch, because a 5,000-case draw with
        twenty bad sites in it should still land the other 4,980, and the caller
        is told exactly what went and why. The check is coarse on purpose; see
        :func:`footprints.on_land`.
        """
        if len(cases) > 5000:
            raise HTTPException(413, "post at most 5000 cases per request")
        # A need names a case the broker has, or it is a typo that would wait
        # forever: refused before anything in the batch is written.
        needed = {c.needs for c in cases if c.needs}
        for need in sorted(needed):
            if db.get_case(conn, need) is None:
                raise HTTPException(422, f"needs: no such case {need}")
        rows, rejected = [], []
        for c in cases:
            if not footprints.on_land(c.lat, c.lon):
                rejected.append({"lat": c.lat, "lon": c.lon,
                                 "city_cluster": c.city_cluster, "lcz": c.lcz,
                                 "tile": footprints.gba_tile_for(c.lat, c.lon)
                                 if -90.0 <= c.lat <= 90.0 and -180.0 <= c.lon <= 180.0
                                 else None})
                continue
            rows.append({
                "case_id": next((i for i in ids.legacy_case_ids(c.lat, c.lon, c.recipe)
                                 if db.get_case(conn, i)), None)
                or ids.case_id(c.lat, c.lon, c.recipe),
                "spec": {**c.spec, "lat": c.lat, "lon": c.lon, "recipe": c.recipe},
                "recipe": c.recipe,
                "city_cluster": c.city_cluster,
                "lcz": c.lcz,
                "split": ids.split_for(c.city_cluster),
                "priority": c.priority,
                "max_attempts": c.max_attempts,
                "labels": _check_labels(c.labels),
                "needs_case": c.needs,
            })
        out: dict[str, Any] = dict(db.add_cases(conn, rows))
        # Always present, so a caller can read it without a version check, and
        # a draw that produced none can say so rather than staying silent.
        out["rejected_not_on_land"] = len(rejected)
        if rejected:
            # A sample, not the lot: twenty bad sites are a bug in the draw and
            # five of them show it, while 5,000 would be the response body.
            out["rejected_examples"] = rejected[:5]
        return out


    @app.post("/v1/cases/land-audit", dependencies=[CampaignAuth])
    def land_audit(dry_run: bool = True, limit: int = Query(50, ge=1, le=5000)) -> dict[str, Any]:
        """Find cases already in the campaign that are not on land, and park them.

        The gate on `POST /v1/cases` protects only what was added after it
        existed. The published campaign predates it -- AGENTS.md has carried
        "production holds the ungated draw, including sites in Antarctica and one
        in the open Pacific" as a known problem -- and each of those is 66
        core-hours aimed at an empty flat plane.

        They are quarantined, not deleted: nothing leases a quarantined case, the
        row and its event trail stay auditable, and the decision is reversible.
        Deleting them would also quietly shrink the campaign's own record of what
        its sampler produced, which is the thing worth keeping.

        `dry_run` defaults to TRUE, as it does for purge. Finding out how bad it
        is must not be the same keystroke as changing production.
        """
        return db.quarantine_not_on_land(conn, footprints.on_land,
                                         dry_run=dry_run, limit=limit)

    @app.post("/v1/cases/park", dependencies=[CampaignAuth])
    def park_cases(case_id: list[str] = Query(..., min_length=1, max_length=5000),
                   reason: str = Query(..., min_length=1, max_length=300),
                   dry_run: bool = True, limit: int = Query(50, ge=1, le=5000)) -> dict[str, Any]:
        """Quarantine named PENDING cases with `reason` as their error; `reopen`
        with `error_contains=<reason>` undoes it. A leased case is skipped (that
        is `cancel`), as are done and quarantined ones. `dry_run` defaults to
        TRUE and `limit` bounds the writes, as for reopen."""
        return db.park_cases(conn, case_id, reason, dry_run=dry_run, limit=limit)

    @app.post("/v1/cases/reopen", dependencies=[CampaignAuth])
    def reopen_cases(error_contains: str | None = None, dry_run: bool = True,
                     limit: int = Query(50, ge=1, le=5000),
                     case_id: list[str] | None = Query(None),
                     include_pending: bool = False) -> dict[str, Any]:
        """Put quarantined cases back in the pool, attempts refunded.

        Quarantine means "this site is broken everywhere". It also collects cases
        that merely met three machines that could not run anything: a stopped
        container daemon charged an attempt per lease, and three of those
        quarantine a site with nothing wrong with it. `runner/run_case.sh` (the
        retired Python runner) carried the warning from the first ICE run -- a wrongly fatal error
        "silently removes a site from the campaign with no way back short of
        editing the database" -- and this is that way back.

        `error_contains` matches the case's LAST failure text, which is what makes
        this "undo what that one broken node did" rather than "reopen everything".

        `dry_run` defaults to TRUE, as it does for the land audit and for purge.

        `limit` bounds how many cases are REOPENED, not merely how many are shown
        back. The reply carries `matched` and `capped` so a larger backlog is
        visible; call again to take the next batch.

        `case_id` (repeatable) names cases outright. The database layer always
        took a list; the endpoint never passed one through, so an operator looking
        at ONE wrongly quarantined case had only a substring match over everybody's
        errors to reach it with. Combines with `error_contains` as an AND.

        `include_pending` also refunds PENDING cases that were charged an attempt.
        A broken machine leaves far more of those than quarantines: COD-358-21's
        full disk failed 663 cases once each in 38 minutes, and none of them was
        in reach. Refused (422) without `error_contains` or `case_id`, since it
        would otherwise forgive every real failure in the queue too.
        """
        try:
            return db.reopen_cases(conn, error_contains=error_contains, case_ids=case_id,
                                   dry_run=dry_run, limit=limit,
                                   include_pending=include_pending)
        except ValueError as e:
            raise HTTPException(422, str(e))

    @app.post("/v1/cases/respec", dependencies=[WriteAuth])
    def respec_cases(request: Request, recipe: str = Query(..., min_length=1, max_length=128),
                     error_contains: str | None = Query(None, max_length=300),
                     reason: str | None = Query(None, max_length=300),
                     dry_run: bool = True, limit: int = Query(50, ge=1, le=5000),
                     case_id: list[str] | None = Query(None)) -> dict[str, Any]:
        """Move cases to another recipe, so the nodes that cannot build the old
        one stop spending attempts on them.

        Each site is admitted again under `recipe` -- a NEW case, since a case id
        is a function of site and recipe -- and the case it came from is parked in
        quarantine with a pointer to it. A node is handed only the recipes it
        declares, so the new case waits for one that knows the new recipe; and
        because it has a new id, no machine can resume the old recipe's mesh as
        it. `GET /v1/cases/{id}` shows the link both ways (`moved_to`,
        `moved_from`).

        Selection is reopen's: `case_id` (repeatable), `error_contains` (the
        case's last failure), or both. A leased case is skipped -- cancel it
        first; nothing here releases a live lease -- and so is a done one, whose
        result stands. A recipe no worker has declared and no case carries is
        refused as a typo; `known_to_builds` names the builds that declare it.

        `dry_run` defaults to TRUE and `limit` bounds how many are moved, as for
        reopen. Who moved them, and `reason`, go in both cases' trails.
        """
        # Named when the credential has a name: an account, or a machine's own
        # token. A shared env token has none, and the trail then says nothing
        # rather than something untrue.
        user = _session_principal(request)
        machine = None if user else _machine_principal(request)
        by = user["username"] if user else (machine["name"] if machine else None)
        try:
            return db.respec_cases(conn, recipe, case_ids=case_id, error_contains=error_contains,
                                   reason=reason, by=by, dry_run=dry_run, limit=limit)
        except ValueError as e:
            raise HTTPException(422, str(e))

    @app.delete("/v1/cases", dependencies=[PurgeAuth])
    def purge_cases(expect: int | None = None, recipe: str | None = None,
                    state: str | None = None, dry_run: bool = True) -> dict[str, Any]:
        """Delete cases from the campaign, with their events and footprints.

        Exists so that "the 5,000 cases were built from a superseded recipe and
        have to go" does not become a psql session against production. It runs
        HERE because this is where the database credentials already are -- the
        alternative is distributing them to every operator's laptop.

        `dry_run` defaults to TRUE: the destructive form has to be asked for
        explicitly, so a half-remembered curl reports what it would have done
        instead of doing it. `expect` is the real interlock -- state the row
        count you believe you are deleting and a mismatch aborts untouched,
        which is what catches a filter that is subtly wrong rather than empty.

        Deleting a case does not delete the archive a worker already wrote;
        result_uri points at a file on the machine that produced it. The
        response says how many doomed rows carried one, so orphaned archives
        are a number you were told rather than one you discover later.
        """
        return db.purge_cases(conn, recipe=recipe, state=state,
                              expect=expect, dry_run=dry_run)


    @app.post("/v1/lease", response_model=list[LeaseOut], dependencies=[WriteAuth])
    def lease(body: LeaseIn, request: Request) -> list[LeaseOut]:
        """Claim the next case(s) to simulate. An empty list means the campaign is
        drained (or everything left is leased by someone else) -- the worker should
        back off and retry, not treat it as an error."""
        # A per-machine credential may only claim work AS its own machine.
        #
        # Identity is asserted here, and every call keyed by the lease after it
        # (heartbeat, complete, fail, release, telemetry, parts, fields) checks
        # the lease's worker against the same rule: a lease_id alone is not proof
        # of holding it (see _lease_holder_test).
        #
        # The dashboard has always told operators the token name "must match the
        # machine's CASEBROKER_WORKER_ID" and nothing enforced it, which made
        # every row in the Machines list and the workers table a claim rather
        # than a fact -- exactly the attribution that issuing one credential per
        # box exists to provide. Env tokens are deliberately unaffected: they are
        # shared by design, so there is no machine identity to contradict.
        #
        # "Its own" includes every id UNDER its name (see _may_lease_as): a
        # cluster credential named `phoenix` covers the `phoenix-<job>-<task>`
        # ids its SLURM tasks actually run as.
        machine = _machine_principal(request)
        if machine and not _may_lease_as(machine["name"], body.worker_id):
            raise HTTPException(
                403, f"this credential belongs to {machine['name']!r}, so it "
                     f"cannot lease as {body.worker_id!r}. Use that machine's own "
                     "token, or set CASEBROKER_WORKER_ID to match it -- or to "
                     f"anything under it, such as {machine['name']}-<job>-<task>.")
        # 426, not 403: the credential is fine and the BUILD is not. A node that
        # sees it knows to wait for its update rather than to re-pair.
        refused = db.lease_refusal(conn, body.build)
        if refused:
            raise HTTPException(426, refused)
        got = db.lease(conn, body.worker_id, count=body.count,
                       lease_seconds=body.lease_seconds, splits=body.splits,
                       host=body.host, cluster=body.cluster,
                       resume_case_ids=body.resume_case_ids,
                       build=body.build, version=body.version,
                       platform=body.platform, recipes=body.recipes,
                       can_continue=body.can_continue,
                       can_continue_from_broker=body.can_continue_from_broker,
                       features=body.features, cpus=body.cpus, mem_gb=body.mem_gb, gpu=body.gpu)
        return [LeaseOut(case_id=g.case_id, lease_id=g.lease_id, expires_at=g.expires_at,
                         attempt=g.attempt, spec=g.spec, parts=list(g.parts)) for g in got]


    # -- node releases -----------------------------------------------------
    #
    # The broker says WHICH build a node should run and what its file must hash
    # to, and -- when it holds the file (see "release files" in the part-store
    # section) -- where to fetch it. A node verifies the file against the hash
    # given here, over the one channel that is already authenticated per machine,
    # whether it came from the broker or from a release share of its own.

    def _held(sha: str | None) -> int | None:
        """The size of a release file the broker holds, or None."""
        if store is None or not sha:
            return None
        try:
            path = store.object_path(sha)
        except partstore.PartStoreError:
            return None
        try:
            return path.stat().st_size
        except OSError:
            return None

    def _catalog() -> dict[str, Any]:
        """The release catalog, with whether the broker holds each file: a target whose
        files are held is one the nodes can reach by themselves."""
        out = db.list_releases(conn)
        for r in out.get("releases", []):
            size = _held(r.get("sha256"))
            r["stored"] = size is not None
            r["bytes"] = size
        out["release_files"] = store is not None
        out["release_keep"] = release_keep
        return out

    @app.get("/v1/node/release", dependencies=[Depends(require_node)])
    def node_release(request: Request, worker_id: str = Query(min_length=1, max_length=200),
                     platform: str | None = Query(None, max_length=32),
                     build: str | None = Query(None, max_length=96),
                     failed_build: str | None = None,
                     failed_reason: str | None = None, state: str | None = None,
                     unfit: str | None = None, cpu: str | None = None) -> dict[str, Any]:
        """What this node should be running. Asked before every lease, and
        during a solve so an update does not have to wait for the case.

        `failed_build` is a node saying it TRIED a build, could not start it and
        rolled back: the one thing an unattended update must never hide.
        `state` is what it says about the move it was last told to make, shown
        on the fleet table beside the target it is behind. `unfit` is why it will
        not take a case at all -- its own check refused (a full disk, an engine that
        is not running) -- shown on its row until it says nothing or leases. `cpu`
        is how busy the whole machine is, in percent: taken as text and dropped when
        it is not a percentage, so a measurement can never fail the ask.

        `url` (with `bytes`) is where to fetch the target's file when the broker
        holds it; null otherwise, and a node then looks on its release share."""
        machine = _machine_principal(request)
        if machine and not _may_lease_as(machine["name"], worker_id):
            raise HTTPException(403, f"this credential belongs to {machine['name']!r}")
        out = db.node_release(conn, worker_id, platform, build,
                              failed_build=(failed_build or "")[:96] or None,
                              failed_reason=failed_reason,
                              state=(state or "")[:200] or None,
                              unfit=unfit, cpu=cpu)
        out["url"], out["bytes"] = None, None
        size = _held(out.get("sha256")) if platform else None
        if size is not None:
            out["url"] = "/v1/releases/%s/%s/file" % (quote(out["target_build"], safe=""),
                                                      quote(platform, safe=""))
            out["bytes"] = size
        return out

    @app.get("/v1/releases", dependencies=[ReadAuth])
    def releases() -> dict[str, Any]:
        return _catalog()

    @app.post("/v1/releases")
    def register_release(body: ReleaseIn_, user=AdminAuth) -> dict[str, Any]:
        """Record a published build. Admin only, like everything below: pointing
        a fleet at a build is remote code execution by design, so who may do it
        is the whole security model."""
        db.register_release(conn, body.build, body.platform, body.file, body.sha256,
                            body.notes, by=user["username"])
        return {"build": body.build, "platform": body.platform}

    @app.delete("/v1/releases/{build}")
    def delete_release(build: str, user=AdminAuth) -> dict[str, Any]:
        # Not only the fleet's target: a canary pointed at it would be left with
        # a target nobody can fetch, and a node RUNNING it would show as behind
        # a catalog that no longer names what it is on.
        why = db.release_in_use(conn, build)
        if why:
            raise HTTPException(409, why)
        named = db.release_shas(conn, build)
        removed = db.delete_release(conn, build, by=user["username"])
        # Its files go with it, unless another build or a case's part is the same content.
        freed = 0
        if store is not None:
            for sha in named - db.referenced_blobs(conn):
                freed += bool(store.remove(sha))
        return {"removed": removed, "files_removed": freed}

    def _unstored_platforms(build: str | None, worker_id: str | None = None) -> list[str]:
        """Live platforms (or one worker's platform) whose registered file for `build`
        is not held in the broker's part store. Empty when this broker has no store."""
        if store is None or not build:
            return []
        used = db.live_platforms(conn, worker_id=worker_id)
        if not used:
            return []
        missing: list[str] = []
        for platform in sorted(used):
            row = db.release_row(conn, build, platform)
            if row is not None and _held(row["sha256"]) is None:
                missing.append(platform)
        return missing

    def _guard_target(build: str, *, worker_id: str | None = None, force: bool = False) -> None:
        if not any(r["build"] == build for r in db.list_releases(conn)["releases"]):
            raise HTTPException(409, f"{build} has no published file; register it first")
        # ...and a file for every platform the LIVE fleet (or this canary) runs on,
        # or the nodes on the missing one would be told to move and could not.
        gaps = db.platform_gaps(conn, build, worker_id=worker_id)
        if gaps and not force:
            if worker_id is not None:
                raise HTTPException(409, f"{build} has no file for {gaps[0]}, which {worker_id} "
                                         "runs on; register one, or pass force=true")
            raise HTTPException(
                409, f"{build} has no file for {', '.join(gaps)}, which live workers "
                     "run on; register one, or pass force=true to leave them behind")
        unstored = _unstored_platforms(build, worker_id=worker_id)
        if unstored and not force:
            who = f"{worker_id} runs on" if worker_id is not None else "live workers run on"
            raise HTTPException(
                409, f"{build} is not held by this broker for {', '.join(unstored)}, which {who}; "
                     "upload it first, or pass force=true to rely on a release share")
        if worker_id is None:
            # ...and it has to KNOW the recipes the queue holds, or every node on
            # it would refuse those cases at the lease. Checked only when some
            # worker on that build has said what it knows.
            lacks = db.recipe_gaps(conn, build)
            if lacks and not force:
                raise HTTPException(
                    409, f"{build} does not know "
                         + ", ".join(f"{g['recipe']} ({g['cases']} queued)" for g in lacks)
                         + "; every node on it would refuse those cases. Pass force=true to "
                           "point the fleet at it anyway")

    @app.put("/v1/releases/target")
    def set_release_target(body: TargetIn, user=OperatorAuth) -> dict[str, Any]:
        """Point the whole fleet at a build (or, with build=null, at nothing).

        Refused for a build with no published file: every node would learn it
        should move and none of them could."""
        # Every check, and the one write that can still refuse, before the write
        # that cannot: a refused request leaves nothing of itself behind.
        if body.apply is not None:
            if body.apply not in db.APPLY_MODES:
                raise HTTPException(422, f"apply must be one of {', '.join(db.APPLY_MODES)}")
            if body.apply == "now":
                _admin_for(user, "switching nodes now (it gives the case in flight back)")
        if "build" in body.model_fields_set:
            if body.build:
                _guard_target(body.build, force=body.force)
            _no_inherited_now(user)
            try:
                db.set_target(conn, body.build, by=user["username"])
            except ValueError as exc:  # a blocked build: the database refuses it
                raise HTTPException(409, str(exc))
        if body.apply is not None:
            db.set_setting(conn, "target_apply", body.apply, by=user["username"])
        return _catalog()

    @app.put("/v1/releases/policy")
    def set_release_policy(body: PolicyIn, user=AdminAuth) -> dict[str, Any]:
        # Every check before the first write, so a refusal leaves nothing of the
        # request written. Blocking the target answers 426 to every lease, and
        # db.set_blocked_builds checks and writes as one, so it is the first write.
        wanted = body.undeclared_recipes
        if wanted is not None:
            wanted = sorted({r.strip() for r in wanted})
            if any(not r or len(r) > 128 for r in wanted):
                raise HTTPException(422, "undeclared_recipes are recipe names, 1-128 characters each")
        repo = (body.release_repo or "").strip()
        if repo and not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
            raise HTTPException(422, "release_repo is owner/name on GitHub, e.g. Eddy3D-Dev/Eddy3D")
        if body.blocked_builds is not None:
            try:
                db.set_blocked_builds(conn, body.blocked_builds, by=user["username"])
            except ValueError as e:
                raise HTTPException(409, str(e))
        if body.require_build is not None:
            db.set_setting(conn, "require_build", "1" if body.require_build else "0", by=user["username"])
        if "undeclared_recipes" in body.model_fields_set:
            db.set_setting(conn, "undeclared_recipes", None if wanted is None else json.dumps(wanted),
                           by=user["username"])
        if body.small_node_cpus is not None:
            db.set_setting(conn, "small_node_cpus", str(body.small_node_cpus) if body.small_node_cpus else None,
                           by=user["username"])
        if body.release_repo is not None:
            db.set_setting(conn, "release_repo", repo or None, by=user["username"])
        return _catalog()

    @app.post("/v1/releases/promote")
    def promote_canary(body: PromoteIn, user=OperatorAuth) -> dict[str, Any]:
        """The canary's build becomes the fleet's target, in one call."""
        exists, build = db.worker_target(conn, body.worker_id)
        if not exists:
            raise HTTPException(404, f"no worker named {body.worker_id!r}")
        if not build:
            raise HTTPException(409, f"{body.worker_id} is not a canary: it follows the fleet")
        _guard_target(build, force=body.force)
        _no_inherited_now(user)
        try:
            db.promote_canary(conn, body.worker_id, by=user["username"])
        except KeyError:
            raise HTTPException(404, f"no worker named {body.worker_id!r}")
        except ValueError as e:
            raise HTTPException(409, str(e))
        return _catalog()

    @app.post("/v1/releases/rollback")
    def roll_back(body: RollbackIn, user=OperatorAuth) -> dict[str, Any]:
        """Back to the target before this one; with `block`, the kill switch."""
        if body.block:
            _admin_for(user, "the kill switch (it blocks a build)")
        _no_inherited_now(user)
        try:
            db.roll_back(conn, by=user["username"], block=body.block)
        except ValueError as e:
            raise HTTPException(409, str(e))
        return _catalog()

    @app.get("/v1/workers/{worker_id}/cases", dependencies=[ReadAuth])
    def worker_cases(worker_id: str, outcome: str | None = Query(None, max_length=32),
                     limit: int = Query(50, ge=1), offset: int = Query(0, ge=0)) -> dict[str, Any]:
        """Every case this worker took, newest first, with how its last go ended
        and the errors it keeps hitting: the page to open when a machine misbehaves.
        ``outcome`` is one of ``db.WORKER_OUTCOMES``."""
        out = db.worker_cases(conn, worker_id, outcome=outcome, limit=limit, offset=offset)
        if out is None:
            raise HTTPException(404, f"no worker named {worker_id!r}")
        return out

    @app.get("/v1/clusters/{cluster}/cases", dependencies=[ReadAuth])
    def cluster_cases(cluster: str, outcome: str | None = Query(None, max_length=32),
                      limit: int = Query(50, ge=1), offset: int = Query(0, ge=0)) -> dict[str, Any]:
        """Every case any of a cluster's jobs took: the worker page for a whole
        SLURM pool, whose jobs each lease under an id of their own and leave the
        Workers table a day after they end. ``cluster`` is the name its nodes
        declare (``--cluster Phoenix``), in any letter case; a job whose id is
        under ``<cluster>-`` counts too, whatever it declared (db.cluster_cases)."""
        out = db.cluster_cases(conn, cluster, outcome=outcome, limit=limit, offset=offset)
        if out is None:
            raise HTTPException(404, f"no worker has declared the cluster {cluster!r}")
        return out

    @app.put("/v1/workers/{worker_id}/target")
    def set_worker_target(worker_id: str, body: TargetIn, user=OperatorAuth) -> dict[str, Any]:
        """The canary: move ONE worker to a build, ahead of the fleet."""
        if body.build:
            _guard_target(body.build, worker_id=worker_id, force=body.force)
        _no_inherited_now(user)
        try:
            found = db.set_worker_target(conn, worker_id, body.build, by=user["username"])
        except ValueError as exc:  # a blocked build: the database refuses it
            raise HTTPException(409, str(exc))
        if not found:
            raise HTTPException(404, f"no worker named {worker_id!r}")
        return {"worker_id": worker_id, "target_build": body.build}

    @app.post("/v1/workers/{worker_id}/drain")
    def drain_worker(worker_id: str, body: DrainIn, user=OperatorAuth) -> dict[str, Any]:
        if not db.set_worker_drain(conn, worker_id, True, body.reason, by=user["username"]):
            raise HTTPException(404, f"no worker named {worker_id!r}")
        return {"worker_id": worker_id, "drain": True}

    @app.post("/v1/workers/{worker_id}/undrain")
    def undrain_worker(worker_id: str, user=OperatorAuth) -> dict[str, Any]:
        if not db.set_worker_drain(conn, worker_id, False, by=user["username"]):
            raise HTTPException(404, f"no worker named {worker_id!r}")
        return {"worker_id": worker_id, "drain": False}

    def _lease_holder_test(request: Request):
        """For a per-machine credential, the test a lease's worker must pass for
        that credential to act on it (the rule /v1/lease applies); None for a
        session or a shared env token, which are not confined to one machine.

        Every call after /v1/lease is keyed by lease_id, and a lease_id is no
        secret: it used to be on every case row any reader could list. So "the
        lease already records who holds it" was true and not enough -- nothing
        compared that record with who was ASKING, and one machine's token could
        heartbeat, complete, fail or release another machine's case.
        """
        machine = _machine_principal(request)
        if not machine:
            return None
        name = machine["name"]
        return lambda worker: bool(worker) and _may_lease_as(name, worker)  # noqa: E731

    @app.post("/v1/heartbeat", dependencies=[WriteAuth])
    def heartbeat(body: HeartbeatIn, request: Request) -> dict[str, bool]:
        ok = db.heartbeat(conn, body.lease_id, body.lease_seconds, body.detail,
                          worker_ok=_lease_holder_test(request), stage=body.stage)
        # 409, not 404: the lease existed, it is just no longer the worker's. The
        # worker must abandon the case rather than retry the call.
        if not ok:
            raise HTTPException(409, "lease expired or superseded; stop work on this case")
        return {"ok": True}


    @app.post("/v1/complete", dependencies=[WriteAuth])
    def complete(body: CompleteIn, request: Request) -> dict[str, bool]:
        if not db.complete(conn, body.lease_id, body.result_uri, body.sha256,
                           body.bytes, body.metrics, case_id=body.case_id,
                           worker_ok=_lease_holder_test(request)):
            raise HTTPException(409, "lease expired or superseded; result rejected")
        return {"ok": True}


    @app.post("/v1/fail", dependencies=[WriteAuth])
    def fail(body: FailIn, request: Request) -> dict[str, bool]:
        if not db.fail(conn, body.lease_id, body.error, body.retryable,
                       worker_ok=_lease_holder_test(request)):
            raise HTTPException(409, "lease expired or superseded")
        return {"ok": True}


    @app.post("/v1/release", dependencies=[WriteAuth])
    def release(body: ReleaseIn, request: Request) -> dict[str, bool]:
        """Graceful preemption. Refunds the attempt, unlike fail()."""
        if not db.release(conn, body.lease_id, body.reason,
                          worker_ok=_lease_holder_test(request), handoff=body.handoff):
            raise HTTPException(409, "lease expired or superseded")
        return {"ok": True}


    @app.post("/v1/telemetry", dependencies=[WriteAuth])
    def telemetry(body: TelemetryIn, request: Request) -> dict[str, bool]:
        """Structured telemetry from the node: the latest `data` for one `kind`
        of one case, replacing that kind only. See db.post_telemetry.

        Never 404 from here, whatever is wrong: a node reads 404 as "this broker
        predates telemetry" and stops sending it for the rest of its life, so a
        stale lease or an unknown case is 409 -- stop for THIS case -- exactly
        as a heartbeat would answer it."""
        # Checked before db._LOCK is taken: a body that is too large or too
        # deep is refused without holding up anyone's heartbeat.
        outcome, _ = db.prepare_telemetry(body.kind, body.data)
        if outcome == "ok":
            # A per-machine credential may report only on a lease held under
            # its own name, as /v1/lease lets it claim only under its own name.
            # lease_id is no secret -- the case list shows it to any reader --
            # so without this, one machine's credential could post invented
            # mesh numbers into another machine's case, stamped with the OTHER
            # machine's name, and into the dataset's statistics. 409, never
            # 403 or 404: to the node it means "stop for this case", which is
            # the only right reaction to a lease it does not hold.
            worker_ok = _lease_holder_test(request)
            outcome = db.post_telemetry(conn, body.lease_id, body.case_id, body.kind,
                                        body.data, worker_ok=worker_ok)
        if outcome == "ok":
            return {"ok": True}
        if outcome == "gone":
            raise HTTPException(409, "lease expired or superseded, or not this case's, or "
                                     "not this credential's; stop sending telemetry for "
                                     "this case")
        if outcome == "too_many_kinds":
            raise HTTPException(413, f"a case holds at most {db.TELEMETRY_MAX_KINDS} "
                                     "telemetry kinds")
        if outcome == "too_many_directions":
            raise HTTPException(413, f"a case holds residual series for at most "
                                     f"{db.RESIDUAL_MAX_DIRECTIONS} directions")
        if outcome == "bad_series":
            raise HTTPException(422, "a residuals record needs `direction` (a case directory name, "
                                     "case_...), `iterations` (1 to "
                                     f"{db.RESIDUAL_MAX_POINTS} numbers) and `fields` (1 to "
                                     f"{db.RESIDUAL_MAX_FIELDS} field names, each a list of numbers or "
                                     "null as long as `iterations`)")
        if outcome == "too_large":
            raise HTTPException(413, f"telemetry data is limited to "
                                     f"{db.TELEMETRY_MAX_BYTES} bytes of JSON per post "
                                     "(compact, non-ASCII escaped as \\uXXXX)")
        if outcome == "too_deep":
            raise HTTPException(422, f"telemetry data may nest objects and arrays at most "
                                     f"{db.TELEMETRY_MAX_DEPTH} levels deep")
        raise HTTPException(422, "kind must match ^[a-z][a-z0-9_]{0,31}$ and data must be an object")


    @app.get("/v1/cases/{case_id}/residuals", dependencies=[ReadAuth])
    def get_residuals(case_id: str,
                      direction: str | None = Query(None, max_length=64)) -> dict[str, Any]:
        """The residual curves of a CFD case: which wind directions have one
        (`directions`: `direction`, `source`, `n` points, the last `iteration`,
        `end_time`, `reported_at`, `worker`) and the series of one of them.

        `series` is `{iterations, fields: {Ux: [...], ...}, total, complete}`:
        the initial residual of every solved field at every point, null where a
        field was not solved or was not finite. It belongs to `direction`, the
        one asked for, else the one reported most recently (the one to watch on
        a live solve); null when the case has none. `source` is `trace` for the
        solver's own series (decimated by the node) and `reports` for a coarse
        one the broker built from a node's `solve` reports. A case that is not
        CFD, or whose node has reported no solve yet, has none: 200 with an
        empty list, not 404 -- 404 is for a case that does not exist."""
        out = db.case_residuals(conn, case_id, direction)
        if out is None:
            raise HTTPException(404, "no such case")
        return out


    @app.post("/v1/parts", dependencies=[WriteAuth])
    def report_part(body: PartIn, request: Request) -> dict[str, bool]:
        """A part of the case the node shipped: the mesh once meshing passed, or one
        finished direction. See db.report_part.

        409 when the lease is not this case's current one or not this
        credential's (as /v1/telemetry), and when a direction was solved on a mesh
        that is no longer the case's -- in both, the node stops reporting for
        this case. Never 404: a node reads that as "a broker from before parts"."""
        worker_ok = _lease_holder_test(request)
        outcome = db.report_part(conn, body.lease_id, body.case_id, body.part, body.archive,
                                 body.sha256, body.bytes, body.mesh_sha256, verdict=body.verdict,
                                 worker_ok=worker_ok)
        if outcome == "ok":
            return {"ok": True}
        if outcome == "gone":
            raise HTTPException(409, "lease expired or superseded, or not this case's, or not "
                                     "this credential's; stop reporting parts for this case")
        if outcome == "stale_mesh":
            raise HTTPException(409, "this direction was solved on a mesh that is no longer "
                                     "the case's; it is not kept")
        raise HTTPException(422, "part must be 'mesh' or 'case_<dir>', archive a .tar.gz "
                                 "name, and sha256/mesh_sha256 64 hex characters")

    @app.get("/v1/cases/{case_id}/parts", dependencies=[ReadAuth])
    def get_parts(case_id: str) -> dict[str, Any]:
        """What of a case already reached the master, mesh first."""
        return {"case_id": case_id, "parts": db.case_parts(conn, case_id)}

    @app.delete("/v1/cases/{case_id}/parts")
    def delete_parts(case_id: str, user=AdminAuth) -> dict[str, Any]:
        """Forget what a case shipped, so the next node meshes it afresh -- for a
        master that is gone for good, since a node will not solve a case on a mesh
        it cannot fetch."""
        return {"case_id": case_id, "dropped": db.reset_parts(conn, case_id, by=user["username"])}

    # -- parts the broker holds: the case itself, not a pointer to it ---------------------
    #
    # With CASEBROKER_PARTS_DIR set, a node uploads each part of a case to the broker as
    # it ships it: the mesh, every finished direction, the case's archive last. Chunks,
    # because Cloudflare takes at most 100 MB a request and a part is up to ~450 MB; a
    # chunk lands at the offset the broker says the upload stands at, so a node that
    # stops anywhere resumes from there. The content must hash to what the node reported
    # for the part (POST /v1/parts, or the completion's sha256 for the archive) -- the
    # store holds nothing the broker did not already know the content of.
    #
    # Without the setting every route here answers 404, which a node reads as "a broker
    # that stores no parts": its parts then stay on its own disk only.

    parts_root = parts_dir if parts_dir is not None else (os.environ.get("CASEBROKER_PARTS_DIR", "").strip() or None)
    store = None
    if parts_root:
        reserve_gb = float(os.environ.get("CASEBROKER_PARTS_RESERVE_GB", "100") or 100)
        max_gb = float(os.environ.get("CASEBROKER_PARTS_MAX_GB", "0") or 0)
        store = partstore.PartStore(parts_root, reserve_bytes=int(reserve_gb * 1024**3),
                                    max_bytes=int(max_gb * 1024**3) or None)
    app.state.parts = store
    # Which parts this broker keeps: a campaign case is ~8.5 GB, 32 directions of it, and
    # the volume may have room for the meshes and archives of every case but not for all
    # of their directions. A part of a kind not kept is DECLINED (200, state "declined"):
    # not an error, the node simply keeps that kind on its own disk.
    keep = {k.strip() for k in os.environ.get("CASEBROKER_PARTS_KEEP", "mesh,direction,archive").split(",")
            if k.strip()}

    def _parts_store() -> partstore.PartStore:
        if store is None:
            raise HTTPException(404, "this broker stores no parts (CASEBROKER_PARTS_DIR is not set)")
        return store

    # An async route is not bounded by REQUEST_CONCURRENCY, and each chunk is held in
    # memory whole (64 MiB at most): this many at once, the rest wait their turn.
    import asyncio
    upload_slots = asyncio.Semaphore(max(1, int(os.environ.get("CASEBROKER_UPLOAD_CONCURRENCY", "8"))))  # 0 would hang every upload

    def _chunk_fits(request: Request) -> None:
        """413 from the Content-Length alone, before a byte of the body is read."""
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > partstore.MAX_CHUNK:
            raise HTTPException(413, f"a chunk is at most {partstore.MAX_CHUNK} bytes")

    def _field_fits(request: Request) -> None:
        """413 from the Content-Length alone, as _chunk_fits; the read is checked again after."""
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > db.FIELD_MAX_BYTES:
            raise HTTPException(413, f"the field is {declared} bytes; the limit is {db.FIELD_MAX_BYTES}")

    def _kind(part: str) -> str:
        return "mesh" if part == "mesh" else ("archive" if part == db.BLOB_ARCHIVE else "direction")

    def _by(request: Request) -> str | None:
        user = _session_principal(request)
        machine = None if user else _machine_principal(request)
        return user["username"] if user else (machine["name"] if machine else None)

    def _expected(case_id: str, part: str) -> dict[str, Any]:
        try:
            return db.blob_expected(conn, case_id, part)
        except db.ReceiptRefused as exc:
            raise HTTPException(exc.status, str(exc))

    def _stored(case_id: str, part: str, sha: str, size: int, by: str | None) -> None:
        try:
            db.record_blob(conn, case_id, part, sha, size, by=by)
        except db.ReceiptRefused as exc:
            # The case moved on while the bytes travelled (a new mesh, a reset). The
            # file stays unreferenced, and the next sweep removes it.
            print(f"[parts] {case_id} {part}: stored but not recorded: {exc}", file=sys.stderr)

    def _refused(exc: partstore.PartStoreError) -> HTTPException:
        detail: Any = str(exc)
        if exc.extra:
            detail = {"detail": str(exc), **exc.extra}
        return HTTPException(exc.status, detail)

    def _upload_state(case_id: str, part: str, sha: str, size: int, by: str | None) -> dict[str, Any]:
        st = _parts_store()
        held = db.blob_of(conn, case_id, part)
        # The file too, not the row alone: a row whose file is gone would answer
        # "stored" for ever, and the node would never send the part again.
        if held and held["sha256"] == sha and st.has(sha):
            return {"state": "stored", "offset": size}
        if st.has(sha):
            # The content is here already: an upload that finished before its row was
            # written, or the same bytes under another name. Record it; nothing to send.
            _stored(case_id, part, sha, size, by)
            return {"state": "stored", "offset": size}
        state = st.state(sha)
        if state == "verifying":
            return {"state": "verifying", "offset": size}
        if _kind(part) not in keep:
            return {"state": "declined", "offset": 0,
                    "reason": f"this broker does not keep {_kind(part)} parts (CASEBROKER_PARTS_KEEP)"}
        try:
            offset = st.admit(sha, size)
        except partstore.PartStoreError as exc:
            raise _refused(exc)
        if offset == size:
            st.verify_in_background(sha, size, lambda s: _stored(case_id, part, s, size, by))
            return {"state": "verifying", "offset": size}
        out = {"state": "partial" if offset else "absent", "offset": offset,
               "chunk_bytes": partstore.SUGGESTED_CHUNK, "max_chunk_bytes": partstore.MAX_CHUNK}
        if state.startswith("failed: "):
            out["last_failure"] = state[len("failed: "):]
        return out

    @app.post("/v1/cases/{case_id}/parts/{part}/upload", dependencies=[WriteAuth])
    def start_part_upload(case_id: str, part: str, body: UploadIn, request: Request) -> dict[str, Any]:
        """Begin, resume or ask after the upload of one part: ``{sha256, bytes}`` of the file
        the node holds. Answers where the upload stands -- ``state`` is ``stored`` (nothing to
        send), ``verifying`` (all sent; ask again), ``declined`` (this broker does not keep
        that kind of part: keep shipping it to the master), ``absent`` or ``partial``, with
        the ``offset`` to send from and the chunk size to use. 409 for a hash or size that is
        not what the node reported for this part, 404 for a part with no report, 507 when
        the store would cut into its reserve of free space (the node keeps the part)."""
        want = _expected(case_id, part)
        sha = body.sha256.lower()
        if sha != want["sha256"]:
            raise HTTPException(409, f"{sha} is not the sha256 reported for this part ({want['sha256']})")
        if want["bytes"] is not None and body.bytes != want["bytes"]:
            raise HTTPException(409, f"{body.bytes} bytes is not the size reported for this part ({want['bytes']})")
        return _upload_state(case_id, part, sha, body.bytes, _by(request))

    @app.put("/v1/cases/{case_id}/parts/{part}/upload", dependencies=[WriteAuth])
    async def put_part_chunk(case_id: str, part: str, request: Request,
                             offset: int = Query(ge=0), size: int = Query(alias="bytes", ge=1)) -> dict[str, Any]:
        """One chunk of a part, written at ``offset`` (where the broker said the upload
        stands); ``bytes`` is the size of the whole part. 409 with the broker's ``offset``
        when that is not where it stands -- a retried chunk that had arrived, say -- so
        the node resumes from there. The last chunk starts the verification in the
        background: ``state`` comes back ``verifying``, and POST .../upload says when it is
        ``stored``. A chunk is at most 64 MiB (413), and all or nothing."""
        import anyio
        st = _parts_store()
        want = await anyio.to_thread.run_sync(_expected, case_id, part)
        if want["bytes"] is not None and size != want["bytes"]:
            raise HTTPException(409, f"{size} bytes is not the size reported for this part ({want['bytes']})")
        if _kind(part) not in keep:
            raise HTTPException(409, f"this broker does not keep {_kind(part)} parts")
        _chunk_fits(request)
        async with upload_slots:
            body = bytearray()
            async for piece in request.stream():
                body += piece
                if len(body) > partstore.MAX_CHUNK:
                    raise HTTPException(413, f"a chunk is at most {partstore.MAX_CHUNK} bytes")
            if not body:
                raise HTTPException(422, "the chunk is empty")
            sha = want["sha256"]
            # Off the event loop, like every database call in an async route (see put_field):
            # who is asking is two lookups, each waiting for a PgPool session.
            by = await anyio.to_thread.run_sync(_by, request)
            try:
                await anyio.to_thread.run_sync(st.admit, sha, size)
                new = await anyio.to_thread.run_sync(st.append, sha, size, offset, [body])
            except partstore.PartStoreError as exc:
                raise _refused(exc)
        if new < size:
            return {"state": "partial", "offset": new}
        st.verify_in_background(sha, size, lambda s: _stored(case_id, part, s, size, by))
        return {"state": "verifying", "offset": new}

    @app.get("/v1/cases/{case_id}/parts/{part}/blob", dependencies=[ReadAuth])
    def get_part_blob(case_id: str, part: str, request: Request) -> Response:
        """The part's file, as the node made it (a .tar.gz). Byte ranges are answered, so a
        node fetching a mesh to continue a case resumes a download instead of starting
        over; the ETag is the sha256, which is also what the node checks it against."""
        st = _parts_store()
        row = db.blob_of(conn, case_id, part)
        if row is None:
            raise HTTPException(404, "the broker does not hold this part")
        path = st.object_path(row["sha256"])
        if not path.is_file():
            raise HTTPException(410, "the part's file is gone from the store")
        etag = '"' + row["sha256"] + '"'
        headers = {"ETag": etag, "Cache-Control": "private, no-cache", "X-Sha256": row["sha256"]}
        if _if_none_match(request.headers.get("if-none-match"), etag):
            return Response(status_code=304, headers=headers)
        name = f"{case_id}.tar.gz" if part == db.BLOB_ARCHIVE else f"{case_id}.{part}.tar.gz"
        # Imported here: the dashboard no longer uses FileResponse, so the module-level
        # import may go (perf/dashboard-caching removes it), and this must not go with it.
        from fastapi.responses import FileResponse as _FileResponse
        return _FileResponse(path, media_type="application/gzip", filename=name, headers=headers)

    @app.post("/v1/custody/cases", dependencies=[WriteAuth])
    def custody_of_cases(body: WantedIn) -> dict[str, Any]:
        """Per case (at most 500), whether the broker's own part store holds ALL of it -- the
        archive, every part its nodes shipped, every pedestrian field -- and the hash of each
        part it holds. What a node asks before it deletes a finished case's files to make room
        (Eddy3D's DonePrune): it deletes only a file whose hash is the one held here, of a case
        whose ``complete`` is true. Without a part store nothing is held, so nothing is complete."""
        found = db.case_custody(conn, body.case_ids)
        if store is None:
            for row in found.values():
                row["complete"] = False
                if "archive" not in row["missing"]:
                    row["missing"].append("archive")
        return {"enabled": store is not None, "cases": found}

    @app.post("/v1/parts/wanted", dependencies=[WriteAuth])
    def parts_wanted(body: WantedIn) -> dict[str, Any]:
        """Which parts of these cases the broker would take: those it knows the content of
        (reported, or a done case's archive by its completion's hash), does not hold yet, and
        keeps (CASEBROKER_PARTS_KEEP). A node asks this when it sweeps its done folder -- at
        start, after each case, after an outage -- and uploads what it has of them, so parts
        that reached nobody (shipped before the broker kept parts, or while it was down) go up
        in bulk the next time it can. Each case also lists the directions whose field the
        broker holds (``fields``), for the node to backfill the rest. Without a part store:
        ``enabled`` false and no part wanted, the fields still listed."""
        db.heal_blob_receipts(conn, body.case_ids)
        found = db.parts_wanted(conn, body.case_ids)
        for row in found.values():
            # Without a store no part is wanted -- but the fields it holds still are listed:
            # a node backfills those into the database, store or not.
            row["wanted"] = [w for w in row["wanted"] if store is not None and _kind(w["part"]) in keep]
        return {"enabled": store is not None, "cases": found}

    @app.get("/v1/cases/{case_id}/blobs", dependencies=[ReadAuth])
    def get_case_blobs(case_id: str) -> dict[str, Any]:
        """What of a case the broker itself holds, and whether that is all of it."""
        held = db.case_blobs(conn, case_id)
        receipts = [r for r in db.case_receipts(conn, case_id) if r["location"] == "broker"]
        return {"case_id": case_id, "enabled": store is not None, "parts": held,
                "complete": bool(receipts)}

    @app.delete("/v1/cases/{case_id}/parts/{part}/blob")
    def delete_part_blob(case_id: str, part: str, user=AdminAuth) -> dict[str, Any]:
        """Stop holding one part (and the case's broker receipt with it). Its file is
        deleted when no other case refers to the same content."""
        st = _parts_store()
        dropped = db.drop_blob(conn, case_id, part, by=user["username"])
        if dropped is None:
            raise HTTPException(404, "the broker does not hold this part")
        removed = False if dropped["still_referenced"] else st.remove(dropped["sha256"])
        return {"case_id": case_id, "part": part, "bytes": dropped["bytes"], "file_removed": removed}

    @app.post("/v1/parts/sweep")
    def sweep_parts(dry_run: bool = Query(True), stale_hours: float = Query(72, ge=1),
                    user=AdminAuth) -> dict[str, Any]:
        """Files in the store no case refers to (the parts of a mesh that was replaced, an
        upload whose case moved on) and uploads untouched for ``stale_hours``. Reports by
        default; ``dry_run=false`` deletes them."""
        st = _parts_store()
        cutoff = time.time() - stale_hours * 3600
        # A file verified a moment ago is in objects/ before its row is written: one
        # younger than an hour is never an orphan yet.
        settled = time.time() - 3600
        keep_sha = db.referenced_blobs(conn)
        orphans, stale = [], []
        for p in st.objects.glob("*/*"):
            if p.is_file() and p.name not in keep_sha and p.stat().st_mtime < settled:
                orphans.append((p, p.stat().st_size))
        for p in st.incoming.iterdir():
            if p.is_file() and p.stat().st_mtime < cutoff:
                stale.append((p, p.stat().st_size))
        if not dry_run:
            # Again: a row written during the walk refers to a file listed above.
            keep_sha = db.referenced_blobs(conn)
            orphans = [o for o in orphans if o[0].name not in keep_sha]
            for p, _ in orphans + stale:
                with contextlib.suppress(FileNotFoundError):
                    p.unlink()
        return {"dry_run": dry_run, "orphans": len(orphans), "orphan_bytes": sum(n for _, n in orphans),
                "stale_uploads": len(stale), "stale_bytes": sum(n for _, n in stale)}

    # -- release files: the builds the nodes fetch --------------------------------------
    #
    # The broker used to name a build and its hash and never serve the file: each node
    # took it from a release share somebody filled. Since the Syncthing master was retired
    # (2026-10-06) nobody does, so a node told to move waited at "the release share does
    # not hold X yet" for ever, and the only way to update a SLURM job's E3D was a copy by
    # hand. The files now live in this store, uploaded in chunks by whoever registers the
    # build (an admin, or the node build's CI with an admin login), and the nodes fetch
    # them over the channel they already authenticate on.
    #
    # What a node runs is still decided by the hash the ADMIN registered: an upload that
    # does not hash to it is refused here, and the node checks it again before installing.
    # Uploading is admin-only like registering; fetching takes a credential that may write
    # (a machine's token), not a viewer's or a share link's -- these are executables, and
    # the repository they are built from is private.

    # A build is ~535 MB over three platforms and every push to Eddy3D dev makes one.
    release_keep = max(1, int(os.environ.get("CASEBROKER_RELEASE_KEEP_BUILDS", "5") or 5))

    def _release(build: str, platform: str) -> dict[str, Any]:
        row = db.release_row(conn, build, platform)
        if row is None:
            raise HTTPException(404, f"{build} has no file registered for {platform}")
        return row

    def _release_stored(sha: str) -> None:
        """A release file has landed: let go of the files of builds beyond the newest
        `release_keep` that nothing needs any more (db.release_files_to_drop)."""
        if store is None:
            return
        try:
            for old in db.release_files_to_drop(conn, release_keep):
                if old != sha:
                    store.remove(old)
        except Exception as exc:                             # noqa: BLE001
            print(f"[releases] could not let go of old release files: {exc}", file=sys.stderr)

    @app.post("/v1/releases/files/sweep")
    def sweep_release_files(dry_run: bool = Query(True), keep: int | None = Query(None, ge=0),
                            user=AdminAuth) -> dict[str, Any]:
        """Delete the files of old builds now -- what each upload does on its own
        (`_release_stored`), on an admin's demand: the builds beyond the newest ``keep``
        (default CASEBROKER_RELEASE_KEEP_BUILDS) that nothing needs. Never the target,
        the previous target, a canary's target or what a live worker runs
        (db.release_files_to_drop). The catalog rows stay, so a build can be uploaded
        again. Reports by default; ``dry_run=false`` deletes."""
        st = _parts_store()
        n = release_keep if keep is None else keep
        sizes = {sha: size for sha in db.release_files_to_drop(conn, n)
                 if (size := _held(sha)) is not None}
        builds = sorted({r["build"] for r in db.list_releases(conn)["releases"] if r["sha256"] in sizes})
        removed = 0 if dry_run else sum(bool(st.remove(sha)) for sha in sizes)
        return {"dry_run": dry_run, "keep": n, "builds": builds, "files": len(sizes),
                "bytes": sum(sizes.values()), "removed": removed}

    def _release_upload_state(sha: str, size: int) -> dict[str, Any]:
        st = _parts_store()
        if st.has(sha):
            return {"state": "stored", "offset": size}
        state = st.state(sha)
        if state == "verifying":
            return {"state": "verifying", "offset": size}
        try:
            offset = st.admit(sha, size, enforce_max=False)
        except partstore.PartStoreError as exc:
            raise _refused(exc)
        if offset == size:
            st.verify_in_background(sha, size, _release_stored)
            return {"state": "verifying", "offset": size}
        out = {"state": "partial" if offset else "absent", "offset": offset,
               "chunk_bytes": partstore.SUGGESTED_CHUNK, "max_chunk_bytes": partstore.MAX_CHUNK}
        if state.startswith("failed: "):
            out["last_failure"] = state[len("failed: "):]
        return out

    @app.post("/v1/releases/{build}/{platform}/upload")
    def start_release_upload(build: str, platform: str, body: UploadIn, user=AdminAuth) -> dict[str, Any]:
        """Begin, resume or ask after the upload of a registered build's file:
        ``{sha256, bytes}`` of the file in hand, which must be the hash registered for
        it (409 otherwise -- register the file you mean). Answers like a part's upload:
        ``stored``, ``verifying``, or ``absent``/``partial`` with the ``offset`` to send
        from; 507 when the store would cut into its reserve. Admin only."""
        row = _release(build, platform)
        sha = body.sha256.lower()
        if sha != row["sha256"]:
            raise HTTPException(409, f"{sha} is not the sha256 registered for {build} {platform} "
                                     f"({row['sha256']}); register the file you mean to upload")
        return _release_upload_state(sha, body.bytes)

    @app.put("/v1/releases/{build}/{platform}/upload")
    async def put_release_chunk(build: str, platform: str, request: Request,
                                offset: int = Query(ge=0), size: int = Query(alias="bytes", ge=1),
                                user=AdminAuth) -> dict[str, Any]:
        """One chunk of a build's file at ``offset``, as for a part: 409 with the
        broker's offset when that is not where the upload stands, 413 over 64 MiB, all
        or nothing; the last chunk starts the verification in the background."""
        import anyio
        st = _parts_store()
        row = await anyio.to_thread.run_sync(_release, build, platform)
        _chunk_fits(request)
        async with upload_slots:
            body = bytearray()
            async for piece in request.stream():
                body += piece
                if len(body) > partstore.MAX_CHUNK:
                    raise HTTPException(413, f"a chunk is at most {partstore.MAX_CHUNK} bytes")
            if not body:
                raise HTTPException(422, "the chunk is empty")
            sha = row["sha256"]
            try:
                await anyio.to_thread.run_sync(lambda: st.admit(sha, size, enforce_max=False))
                new = await anyio.to_thread.run_sync(st.append, sha, size, offset, [body])
            except partstore.PartStoreError as exc:
                raise _refused(exc)
        if new < size:
            return {"state": "partial", "offset": new}
        st.verify_in_background(sha, size, _release_stored)
        return {"state": "verifying", "offset": new}

    @app.get("/v1/releases/{build}/{platform}/file", dependencies=[WriteAuth])
    def get_release_file(build: str, platform: str, request: Request) -> Response:
        """A registered build's file, for a node to install. Byte ranges are answered,
        so a node that loses its connection halfway through ~150 MB resumes rather
        than starts over; the ETag is the sha256, which the node checks the file
        against before it runs a byte of it. 410 while the broker does not hold it."""
        st = _parts_store()
        row = _release(build, platform)
        path = st.object_path(row["sha256"])
        if not path.is_file():
            raise HTTPException(410, f"the broker does not hold {row['file']}: upload it "
                                     "(casebroker release register <release.json> --upload <dir>)")
        etag = '"' + row["sha256"] + '"'
        headers = {"ETag": etag, "Cache-Control": "private, no-cache", "X-Sha256": row["sha256"]}
        if _if_none_match(request.headers.get("if-none-match"), etag):
            return Response(status_code=304, headers=headers)
        from fastapi.responses import FileResponse as _FileResponse
        return _FileResponse(path, media_type="application/octet-stream", filename=row["file"], headers=headers)

    # -- the pedestrian wind field: the answer, stored here ----------------------------------
    #
    # The broker used to hold POINTERS only (its database was 500 MB); the fleet's
    # database now has room, and a case's published field -- |U| at 1.75 m above
    # grade on the 2 m grid, per direction -- lands here the moment the node has
    # read it off the solver's surface sample. What a browser or a model wants
    # is then one GET away, with no archive to open and no master to reach.

    @app.put("/v1/cases/{case_id}/fields/{direction}", dependencies=[WriteAuth])
    async def put_field(case_id: str, direction: str, request: Request,
                        lease_id: str = Query(min_length=1, max_length=128)) -> dict[str, Any]:
        """One direction's pedestrian field, from the node solving the case: the body
        is a umag/1 blob ("UMAG" | u32 version | u32 header length | header JSON |
        float32 LE nx*ny, NaN where there is no fluid), gzip-wrapped or not, sent as
        application/octet-stream. Its header names the grid and the height; the
        broker checks the container and stores it UNCOMPRESSED (db.umag_container):
        gzip saved 13% of a float32 field, and the plain form reads in place.

        409 as /v1/parts: not this case's current lease, or not this credential's
        -- the node stops sending fields for this case. 413 for a body past the
        limit, 422 for a blob that is not a field. A second upload for the same
        direction and height replaces the first."""
        _field_fits(request)
        blob = await request.body()
        if len(blob) > db.FIELD_MAX_BYTES:
            raise HTTPException(413, f"the field is {len(blob)} bytes; the limit is {db.FIELD_MAX_BYTES}")
        if not blob:
            raise HTTPException(422, "the body is empty; send the umag/1 blob as application/octet-stream")
        # On a worker thread, never on the event loop. Both the credential lookup and the
        # insert wait for one of the PgPool's sessions (CASEBROKER_PG_POOL, 4), with no
        # timeout; run here, that wait held the ONE event loop, so while the sync routes had
        # every session nothing was accepted or answered -- heartbeats included. A node from
        # before Eddy3D 529fa324 lost its whole heartbeat to one beat that ran past 30 s;
        # 33 v6 cases were quarantined "its lease expired" on 2026-10-10..11, and every stall
        # the nodes logged sat beside a 250-325 MB part upload (a field and ~5 chunks a direction).
        import anyio
        outcome = await anyio.to_thread.run_sync(
            lambda: db.put_field(conn, lease_id, case_id, direction, blob,
                                 worker_ok=_lease_holder_test(request)))
        if outcome == "ok":
            return {"ok": True, "bytes": len(blob)}
        if outcome == "gone":
            raise HTTPException(409, "lease expired or superseded, or not this case's, or not "
                                     "this credential's; stop sending fields for this case")
        raise HTTPException(422, outcome)

    @app.put("/v1/cases/{case_id}/fields/{direction}/backfill", dependencies=[WriteAuth])
    async def backfill_field(case_id: str, direction: str, request: Request) -> dict[str, Any]:
        """The field of a DONE case that has none for this direction, read by a node from the
        archive it still holds: a case finished by a build from before fields went to the
        broker, or whose field did not get through. The same umag/1 body as the field a node
        sends while it solves, and no lease -- the case is finished. A machine may send it for
        a case it completed or a direction it reported (POST /v1/parts): the machines whose
        disk holds the archive. 409 when the case has this field (a solve's own is never
        replaced) or is not done, 403 for another machine's case, 404 for no such case."""
        _field_fits(request)
        blob = await request.body()
        if len(blob) > db.FIELD_MAX_BYTES:
            raise HTTPException(413, f"the field is {len(blob)} bytes; the limit is {db.FIELD_MAX_BYTES}")
        if not blob:
            raise HTTPException(422, "the body is empty; send the umag/1 blob as application/octet-stream")
        # Off the event loop, as put_field (why there).
        import anyio
        outcome = await anyio.to_thread.run_sync(
            lambda: db.backfill_field(conn, case_id, direction, blob,
                                      may_act_as=_lease_holder_test(request)))
        if outcome == "ok":
            return {"ok": True, "bytes": len(blob)}
        if outcome == "exists":
            raise HTTPException(409, "the case has this field already")
        if outcome == "not_done":
            raise HTTPException(409, "the case is not done; its node sends its fields while it solves")
        if outcome == "forbidden":
            raise HTTPException(403, "neither the worker that completed this case nor the one that "
                                     "reported this direction is this credential's")
        if outcome == "no_case":
            raise HTTPException(404, "no such case")
        raise HTTPException(422, outcome)

    @app.put("/v1/cases/{case_id}/fields/{direction}/reprobe")
    async def reprobe_field(case_id: str, direction: str, request: Request,
                            dry_run: bool = False, user=AdminAuth) -> dict[str, Any]:
        """A stored field replaced by the SAME solution sampled again with
        cellPointWallModified: the repair for the fields Eddy3D's v9 nodes sampled with
        cellPoint before 1.21.1, read off the direction parts this broker holds
        (db.reprobe_field). Admin only: it replaces what a solve stored, and the replaced
        bytes are not kept. The event field_reprobed records both hashes.

        The body is a umag/1 blob whose header says ``interpolation:
        cellPointWallModified`` and ``source: eddy3d-reprobe``, on the stored field's
        lattice and with its NaN pattern. ``dry_run`` checks everything and stores
        nothing. The same bytes sent twice answer ``unchanged``, so a retry is safe.

        Errors:

        * 404: no such case, or no field to replace (a missing one is backfilled).
        * 409: the stored field was sampled with cellPointWallModified already, or the
          lattice or NaN pattern differs.
        * 413: the body is past the limit.
        * 422: the body is not a re-probed field."""
        _field_fits(request)
        blob = await request.body()
        if len(blob) > db.FIELD_MAX_BYTES:
            raise HTTPException(413, f"the field is {len(blob)} bytes; the limit is {db.FIELD_MAX_BYTES}")
        if not blob:
            raise HTTPException(422, "the body is empty; send the umag/1 blob as application/octet-stream")
        # Off the event loop, as put_field (why there).
        import anyio
        outcome, info = await anyio.to_thread.run_sync(
            lambda: db.reprobe_field(conn, case_id, direction, blob, by=user["username"], dry_run=dry_run))
        if outcome in ("ok", "unchanged"):
            return {"ok": True, "case_id": case_id, "direction": direction, "dry_run": dry_run,
                    "unchanged": outcome == "unchanged", **info}
        if outcome == "no_case":
            raise HTTPException(404, "no such case")
        if outcome == "no_field":
            raise HTTPException(404, "the case has no field for this direction at this height to "
                                     "replace; a missing field is backfilled (PUT .../backfill)")
        if outcome.startswith(("already:", "differs:")):
            raise HTTPException(409, outcome)
        raise HTTPException(422, outcome)

    @app.get("/v1/cases/{case_id}/fields", dependencies=[ReadAuth])
    def get_fields(case_id: str) -> dict[str, Any]:
        """Which fields a case has (direction, height, grid, coverage, size), without
        the bytes; directions in order. Each carries `lambda_f`, the frontal area
        index of the direction it was solved for, from the site report the node
        sent (None where there is none)."""
        fields = db.case_fields(conn, case_id)
        row = db.get_case(conn, case_id) if fields else None
        if row is not None:
            row = dict(row)
            dataset.attach_lambda_f(fields, dataset.parse_obj(row.get("telemetry")),
                                    dataset.parse_obj(row.get("metrics")))
        return {"case_id": case_id, "fields": fields}

    @app.get("/v1/cases/{case_id}/fields/{direction}", dependencies=[ReadAuth])
    def get_field(case_id: str, direction: str, request: Request,
                  height_m: float | None = None) -> Response:
        """One direction's field: the umag/1 container, uncompressed -- or, for a row
        stored before fields were kept that way, gzip-wrapped, which its first two
        bytes (1f 8b) say. Without height_m, the one nearest 1.75 m. A retried case
        or a re-probe replaces a field, so the browser asks every time and the
        strong ETag answers 304 when nothing changed."""
        row = db.case_field(conn, case_id, direction, height_m)
        if row is None:
            raise HTTPException(404, "no such field")
        etag = '"' + row["sha256"] + '"'
        headers = {"ETag": etag, "Cache-Control": "private, no-cache",
                   "X-Field-Height-M": repr(float(row["height_m"])),
                   "X-Field-Direction": row["direction"]}
        if _if_none_match(request.headers.get("if-none-match"), etag):
            return Response(status_code=304, headers=headers)
        return Response(content=row["blob"], media_type="application/octet-stream", headers=headers)

    # -- asking the wind field questions -------------------------------------------------
    #
    # A case's fields are 32 megabytes and the campaign's 160 GB: nobody should have to
    # download them to ask how windy a street corner is, or which sites have the
    # windiest five percent. These read only what a question needs (db.field_ranges,
    # db.field_band: a few bytes or a band of rows, in place) or nothing at all (the
    # statistics stored with each field). casebroker/umag.py does the arithmetic.

    def _with_ratios(rec: dict[str, Any]) -> dict[str, Any]:
        rec.update(umag.ratios(rec))
        return rec

    def _site(case_id: str) -> tuple[float, float]:
        row = db.get_case(conn, case_id)
        if row is None:
            raise HTTPException(404, "no such case")
        spec = dataset.parse_obj(row.get("spec"))
        try:
            return float(spec["lat"]), float(spec["lon"])
        except (KeyError, TypeError, ValueError):
            raise HTTPException(422, "the case's spec has no coordinates to place a point by") from None

    def _point(case_id: str, x: float | None, y: float | None, lat: float | None,
               lon: float | None) -> tuple[float, float, float, float]:
        """(x, y, lat, lon) of a point given in either frame -- exactly one of them."""
        local, geo = x is not None or y is not None, lat is not None or lon is not None
        if local == geo or (local and (x is None or y is None)) or (geo and (lat is None or lon is None)):
            raise HTTPException(422, "give the point as x and y (metres east and north of the site "
                                     "centre) or as lat and lon, not both and not half of one")
        site_lat, site_lon = _site(case_id)
        if geo:
            x, y = umag.to_local(lat, lon, site_lat, site_lon)
        else:
            lat, lon = umag.to_geographic(x, y, site_lat, site_lon)
        return x, y, lat, lon

    def _chosen(case_id: str, height_m: float | None, directions: list[str] | None,
                rows: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        rows = db.choose_heights(rows if rows is not None else db.field_lattices(conn, case_id), height_m)
        if directions:
            rows = [r for r in rows if r["direction"] in set(directions)]
        if not rows:
            if db.get_case(conn, case_id) is None:
                raise HTTPException(404, "no such case")
            raise HTTPException(404, "the case has no field" + (" at that height" if height_m is not None else "")
                                + (" in those directions" if directions else ""))
        return rows

    @app.get("/v1/fields", dependencies=[ReadAuth])
    def query_fields(recipe: str | None = Query(None, max_length=128),
                     lcz: str | None = Query(None, max_length=32),
                     split: str | None = Query(None, max_length=32),
                     city_cluster: str | None = Query(None, max_length=128),
                     state: str | None = Query(None, max_length=32),
                     label: str | None = Query(None, max_length=200),
                     case_id: list[str] | None = Query(None),
                     direction: list[str] | None = Query(None),
                     height_m: float | None = None,
                     where: list[str] | None = Query(None),
                     sort: str | None = Query(None, max_length=32),
                     limit: int = Query(100, ge=1, le=1000),
                     offset: int = Query(0, ge=0)) -> dict[str, Any]:
        """Pedestrian fields across cases, by what the case is and by what its field
        holds -- without a byte of any field. One record per (case, direction) at the
        published height (or exactly `height_m`): the grid, `u_ref`, `coverage`, the
        statistics the broker computed when it stored the field (`n_valid`, `umag_mean`,
        `umag_min`, `umag_p05` .. `umag_p99`, `umag_max`, and the node's `umag_p999`),
        each also as U/U_ref (`vr_*`), and the case's `recipe`, `lcz`, `split`,
        `city_cluster`, `state`, `lat`, `lon`.

        `where` (repeatable, ANDed) is `<number><op><value>` over those numbers, `deg`,
        `height_m`, `coverage`, `u_ref` and `n_valid`: `where=vr_p95>=1.2&where=deg<90`.
        `sort` is one of them, `-` first for descending; missing values sort last.
        `label` is `key:value` or `key` (`v4_twin`). A field stored before the broker
        computed statistics has none until it does, and matches no `where` on them."""
        try:
            out = db.query_fields(conn, recipe=recipe, lcz=lcz, split=split, city_cluster=city_cluster,
                                  state=state, case_ids=case_id, directions=direction, label=label,
                                  height_m=height_m, where=where or (), sort=sort, limit=limit, offset=offset)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        for rec in out["fields"]:
            spec = dataset.parse_obj(rec.pop("spec", None))
            rec["lat"], rec["lon"] = spec.get("lat"), spec.get("lon")
            _with_ratios(rec)
        return out

    @app.get("/v1/cases/{case_id}/umag", dependencies=[ReadAuth])
    def umag_at(case_id: str, x: float | None = None, y: float | None = None,
                lat: float | None = Query(None, ge=-90, le=90), lon: float | None = Query(None, ge=-180, le=180),
                height_m: float | None = None,
                direction: list[str] | None = Query(None)) -> dict[str, Any]:
        """|U| at one point, in every direction the case has a field for: a speed rose of
        that spot. The point is `x`,`y` (metres east and north of the site centre, the
        fields' own frame) or `lat`,`lon` (placed by the site frame the node built the
        case in); the answer gives it in both. Bilinear between the four lattice nodes
        around it; a node inside a building is left out and the others reweighted
        (`nodes_valid` says how many were used), and `umag` is null where none of the
        four has air. `vr` is U/U_ref. Reads 16 bytes of each field, in place."""
        x, y, lat, lon = _point(case_id, x, y, lat, lon)
        rows = _chosen(case_id, height_m, direction)
        out = []
        groups: dict[tuple, list[dict[str, Any]]] = {}
        for r in rows:
            groups.setdefault((r["nx"], r["ny"], r["x0"], r["y0"], r["spacing_m"], r["data_offset"] is None), []).append(r)
        for (nx, ny, x0, y0, spacing, legacy), group in groups.items():
            grid = umag.Lattice(x0, y0, spacing, nx, ny)
            try:
                i0, i1, j0, j1, fx, fy = umag.corners(grid, x, y)
            except umag.OutsideGrid as exc:
                raise HTTPException(422, str(exc)) from None
            width = i1 - i0 + 1
            if legacy:
                read = {}
                for r in group:
                    got = db.case_field(conn, case_id, r["direction"], r["height_m"])
                    _, field = umag.values(db.umag_container(got["blob"]))
                    read[r["direction"]] = (field[j0, i0:i1 + 1].tobytes(), field[j1, i0:i1 + 1].tobytes())
            else:
                got = db.field_ranges(conn, case_id, [r["direction"] for r in group],
                                      [(4 * (j0 * nx + i0), 4 * width), (4 * (j1 * nx + i0), 4 * width)])
                read = {}
                for r in group:
                    for (d, h), parts in got.items():
                        if d == r["direction"] and abs(h - float(r["height_m"])) < 1e-6:
                            read[d] = tuple(parts)
            for r in group:
                parts = read.get(r["direction"])
                if parts is None:
                    continue
                lo = struct.unpack("<%df" % width, parts[0])
                hi = struct.unpack("<%df" % width, parts[1])
                value, n = umag.bilinear(lo[0], lo[-1], hi[0], hi[-1], fx if width > 1 else 0.0,
                                         fy if j1 > j0 else 0.0)
                u_ref = r.get("u_ref")
                out.append({"direction": r["direction"], "deg": r["deg"], "height_m": r["height_m"],
                            "umag": value, "u_ref": u_ref, "nodes_valid": n,
                            "vr": (value / u_ref) if value is not None and u_ref and u_ref > 0 else None})
        out.sort(key=lambda d: d["direction"])
        return {"case_id": case_id, "x": x, "y": y, "lat": lat, "lon": lon, "directions": out}

    @app.get("/v1/cases/{case_id}/umag/stats", dependencies=[ReadAuth])
    def umag_stats(case_id: str, bbox: str | None = Query(None, max_length=200),
                   x: float | None = None, y: float | None = None,
                   lat: float | None = Query(None, ge=-90, le=90), lon: float | None = Query(None, ge=-180, le=180),
                   radius_m: float | None = Query(None, gt=0),
                   above: list[float] | None = Query(None),
                   above_vr: list[float] | None = Query(None),
                   height_m: float | None = None,
                   direction: list[str] | None = Query(None)) -> dict[str, Any]:
        """|U| over part of a case's fields, per direction: the statistics a stored field
        carries, over a region -- `bbox=xmin,ymin,xmax,ymax` in site metres, a disc
        (`radius_m` around `x`,`y` or `lat`,`lon`), both (their intersection), or neither
        (the whole field). `above` (m/s) and `above_vr` (U/U_ref), repeatable, add the
        share of the region's air strictly above each threshold, under `above` and
        `above_vr` keyed by the threshold. `cells` counts the lattice nodes in the
        region, `n_valid` those with air. Reads the band of rows the region spans."""
        box = None
        if bbox is not None:
            try:
                box = tuple(float(v) for v in bbox.split(","))
            except ValueError:
                box = ()
            if len(box) != 4:
                raise HTTPException(422, "bbox is xmin,ymin,xmax,ymax in metres of the site frame")
        centre = point = None
        if radius_m is not None:
            px, py, plat, plon = _point(case_id, x, y, lat, lon)
            centre, point = (px, py), {"x": px, "y": py, "lat": plat, "lon": plon}
        elif any(v is not None for v in (x, y, lat, lon)):
            raise HTTPException(422, "a point here is the centre of a disc: give radius_m with it")
        rows = _chosen(case_id, height_m, direction)
        out = []
        for r in rows:
            grid = umag.Lattice.of(r)
            try:
                j0, j1, mask = umag.region(grid, bbox=box, centre=centre, radius_m=radius_m)
            except umag.OutsideGrid as exc:
                raise HTTPException(422, str(exc)) from None
            got = db.field_band(conn, case_id, r["direction"], r["height_m"], j0, j1)
            if got is None:
                continue
            band, container = got
            if band is not None:
                rows_ = np.frombuffer(band, dtype="<f4").reshape(j1 - j0 + 1, grid.nx)
            else:
                rows_ = umag.values(container)[1][j0:j1 + 1]
            sel = rows_[mask]
            rec = {"direction": r["direction"], "deg": r["deg"], "height_m": r["height_m"],
                   "u_ref": r["u_ref"], "cells": int(mask.sum())}
            rec.update(umag.stats(sel))
            _with_ratios(rec)
            if above:
                rec["above"] = umag.exceedance(sel, above)
            if above_vr:
                u_ref = r["u_ref"]
                rec["above_vr"] = (umag.exceedance(sel / u_ref, above_vr) if u_ref and u_ref > 0
                                   else {umag.threshold_key(t): None for t in above_vr})
            out.append(rec)
        spacing = float(rows[0]["spacing_m"])
        cells = out[0]["cells"] if out else 0
        return {"case_id": case_id,
                "region": {"bbox": list(box) if box else None, "centre": point, "radius_m": radius_m,
                           "cells": cells, "area_m2": cells * spacing * spacing},
                "directions": out}

    # -- custody: what has arrived where results are kept -----------------------------
    #
    # `done` is the node's word (POST /v1/complete names an archive on its own disk). A
    # receipt is the other half: the holder of an artifact -- the broker's own part store,
    # or an operator's scan of a copy (scripts/report_receipts.py) -- says it has it, and the
    # broker checks the hash against the one the node reported. Kept per artifact and
    # outside `state`, which leasing and every count read.

    @app.post("/v1/cases/{case_id}/receipts", dependencies=[WriteAuth])
    def post_receipt(case_id: str, body: ReceiptIn, request: Request) -> dict[str, Any]:
        """Record that an artifact of a done case has arrived (kind `archive`, location
        `master`), with the sha256 the holder computed. 409 when the case is not done or the
        hash is not the one the node reported at completion -- a corrupted or different
        archive, which stays on /v1/custody until a good copy is reported. Reporting the same
        artifact again replaces the receipt; no lease is involved."""
        user = _session_principal(request)
        machine = None if user else _machine_principal(request)
        by = user["username"] if user else (machine["name"] if machine else None)
        try:
            return db.record_receipt(conn, case_id, body.kind, body.location, body.sha256,
                                     size=body.size, path=body.path, by=by)
        except db.ReceiptRefused as exc:
            raise HTTPException(exc.status, str(exc))

    @app.get("/v1/cases/{case_id}/receipts", dependencies=[ReadAuth])
    def get_receipts(case_id: str) -> dict[str, Any]:
        """The receipts a case has. Its pedestrian fields are their own receipts: GET .../fields."""
        return {"case_id": case_id, "receipts": db.case_receipts(conn, case_id)}

    @app.get("/v1/custody", dependencies=[ReadAuth])
    def get_custody(recipe: str | None = Query(None, max_length=128),
                    older_than_hours: float = Query(0, ge=0, le=24 * 365),
                    limit: int = Query(200, ge=1, le=5000)) -> dict[str, Any]:
        """The done cases whose result has not all arrived: no archive receipt from the master,
        or fewer pedestrian fields in the database than the case had directions. Oldest first;
        `older_than_hours` leaves out what may still be syncing. `stored` counts the done cases
        with nothing missing."""
        out = db.custody(conn, recipe=recipe, older_than=int(older_than_hours * 3600), limit=limit)
        # What can arrive at all: without a store nothing does, and a kind this broker declines
        # (CASEBROKER_PARTS_KEEP) stays on the node's disk however often it is offered.
        out["part_store"] = {"enabled": store is not None,
                             "keeps": sorted(keep) if store is not None else []}
        return out

    @app.get("/v1/dataset", dependencies=[ReadAuth])
    def dataset_stats(recipe: str | None = Query(None, max_length=128)) -> dict[str, Any]:
        """The campaign as a dataset: counts by state, split, LCZ, recipe and
        country, and per metric of casebroker.dataset.METRICS its distribution
        over every case and per LCZ -- all on one set of histogram edges per
        metric, so the reference sets can be drawn on one axis. Computed from
        every case and cached for 60 s (casebroker/dataset.py).

        `recipe` answers for that recipe's cases alone, from the same cached pass:
        a recipe is a training set, and pooling CFD wind with Radiance surface
        temperatures describes neither."""
        try:
            return dataset_cache.get().for_recipe(recipe or None).public
        except dataset.Unavailable as exc:
            # The last computation failed and there is no earlier one to serve.
            # Remembered for the TTL, so this is one campaign read per minute,
            # not one per request, until whatever broke it is fixed.
            raise HTTPException(503, str(exc),
                                headers={"Retry-After": str(int(dataset.TTL_SECONDS))}) from exc


    @app.post("/v1/fleet", dependencies=[WriteAuth])
    def report_fleet(body: FleetIn) -> dict[str, str]:
        """Tell the broker what a scheduler is holding that has not arrived yet.

        The broker cannot see SLURM: a queued worker has never called it, so it
        does not exist here until its first lease. That makes "5,000 pending, 0
        leased" true and unhelpful -- it cannot distinguish "nothing is coming"
        from "twenty workers are third in the queue". Whoever can run squeue
        pushes that in here.

        Write-scoped because it is an assertion about the campaign that the
        dashboard will show as fact, not a read.
        """
        db.report_fleet(conn, body.cluster, body.queued, body.running, body.detail,
                        jobs=[j.model_dump() for j in body.jobs] if body.jobs is not None else None)
        return {"cluster": body.cluster}

    @app.delete("/v1/fleet/{cluster}")
    def delete_fleet(cluster: str, user=AdminAuth) -> dict[str, Any]:
        """Clear a stale scheduler snapshot for a cluster.

        The fleet table keeps each cluster's last POST /v1/fleet row until a
        newer report overwrites it, so after the last SLURM job exits, its last
        snapshot remains until cleared or replaced.
        """
        deleted = db.delete_fleet(conn, cluster)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"no fleet report for {cluster}")
        return {"cluster": cluster, "deleted": deleted}

    @app.get("/v1/storage", dependencies=[ReadAuth])
    def storage() -> dict[str, Any]:
        """How much space the database uses, per table, against the plan's limit
        when one is known -- what the dashboard's Storage page shows.

        The limit is not something the database can report about itself.
        ``CASEBROKER_DB_QUOTA_MB`` sets it; unset, a Supabase DSN is assumed to be
        on the free plan's 500 MB and the answer SAYS it is an assumption, and
        anything else reports no limit rather than invent one."""
        out = db.storage(conn)
        raw = os.environ.get("CASEBROKER_DB_QUOTA_MB", "").strip()
        if raw:
            try:
                out["quota_bytes"] = int(float(raw) * 1024 * 1024)
                out["quota_source"] = "CASEBROKER_DB_QUOTA_MB"
            except ValueError:
                out["quota_bytes"], out["quota_source"] = None, f"CASEBROKER_DB_QUOTA_MB is not a number: {raw!r}"
        elif _is_postgres_dsn(db_path) and "supabase" in db_path:
            out["quota_bytes"] = 500 * 1024 * 1024
            out["quota_source"] = "assumed: Supabase free plan (set CASEBROKER_DB_QUOTA_MB to override)"
        else:
            out["quota_bytes"], out["quota_source"] = None, None
        # The part store is not in the database, and is most of what the broker keeps.
        if store is None:
            out["parts_store"] = {"enabled": False}
        else:
            # The 60 s cached walk: usage() stats every stored object, per click.
            u = store._usage_cached()
            out["parts_store"] = {"enabled": True, "objects": u.objects, "bytes": u.bytes,
                                  "incoming_bytes": u.incoming_bytes, "free_bytes": u.free_bytes,
                                  "reserve_bytes": u.reserve_bytes, "max_bytes": u.max_bytes,
                                  "keep": sorted(keep),
                                  "held": db.blob_totals(conn)}
        return out

    @app.get("/v1/status", dependencies=[ReadAuth])
    def status(recipe: str | None = Query(None, max_length=128)) -> dict[str, Any]:
        # `recipe` scopes the counts, splits and ETA to one recipe; `by_recipe`
        # always lists every recipe's states, and the workers stay fleet-wide.
        # `version` and `db` are carried here as well as on /healthz so a client
        # that can read status never needs a SECOND request to identify what it
        # is talking to. The dashboard previously took them from /healthz, which
        # meant that if that one path failed -- and it did, reproducibly, for a
        # browser behind a filter that objected to a response containing what
        # looks like a connection string -- the page connected successfully and
        # then could not say which broker or database it had connected TO.
        #
        # Costs nothing: both values are already in this process's memory, and
        # this endpoint is read-authenticated, so it discloses strictly less
        # widely than /healthz already does unauthenticated.
        return {**db.status(conn, recipe=recipe or None), "version": __version__, "commit": _commit(),
                "db": _redact_db_target(db_path)}


    # One building query per case at a time. The dashboard rebuilds its geometry
    # panel on every refresh and a second viewer can open the same case, and each
    # used to start its own read of the same remote bytes while the first was
    # still under way. Now the rest wait for it, then answer from the cache it
    # wrote. Weak values: a case's lock lives only while a request holds it.
    footprints_locks: weakref.WeakValueDictionary = weakref.WeakValueDictionary()
    footprints_locks_guard = threading.Lock()
    # The background reads `?background=1` started, by case, source and canopy
    # model. A job leaves when its answer is cached; one the cache may not keep
    # waits here for the poll that collects it. Guarded by footprints_locks_guard.
    footprints_jobs: dict[tuple[str, str, str], dict[str, Any]] = {}
    FOOTPRINTS_STAGES = ("buildings", "terrain", "canopy")
    FOOTPRINTS_JOB_KEEP_SECONDS = 300.0

    def _drawn_from(mesh: str) -> str:
        """The source a case whose mesh is ``mesh`` is actually drawn from.

        The mesh's own source, except that Overture is an optional extra: it
        costs a second interpreter loading pyarrow inside a memory-capped web
        process, so it runs only where CASEBROKER_OVERTURE_FALLBACK says it may.
        A case meshed from Overture on an instance that will not read Overture is
        drawn from GBA and labelled -- a substitution that says so, rather than a
        silent one.

        One function because the cache compares against it and the query follows
        it. If those two ever disagreed, a case would miss its own cache and
        re-query the atlas on every inspector open.
        """
        if mesh == footprints.OVERTURE and not footprints.OVERTURE_FALLBACK:
            return footprints.GBA
        return mesh

    def _building_query(lat: float, lon: float, source: str,
                        recipe: str | None = None,
                        stage=lambda name: None) -> tuple[dict[str, Any], bool]:
        """The three layers for one site, the buildings from the source this
        case's mesh was built from.

        Returns the payload and whether any of it is a fact about TODAY rather
        than about the site, which is what decides whether it may be cached.

        The layers are fetched INDEPENDENTLY. They used to share one try/except
        that raised 502 on any failure, so a site the building atlas simply does
        not cover took the terrain and the canopy down with it and the panel
        showed an error instead of the answer -- when "no buildings, no land, no
        trees" was itself the answer, and the most useful one this endpoint can
        give: that case is in the ocean.

        The layers run in sequence, not side by side. Together they are the
        slower arm plus the other two rather than the slowest alone, which is
        real -- GBA measured 2.1-8.7 s and GEDTM30 0.05-10.6 s on 2026-09-15 --
        but the ceilings around them are per call and not per process, so two
        layers in flight are two budgets live at once inside one capped web
        process. That is the pressure the preview slot exists to hold down.
        """
        transient = False
        empty = {"type": "FeatureCollection", "features": [], "n": 0,
                 "release": "GBA.LoD1", "source": footprints.GBA,
                 "height_kind": "predicted", "centre": [lat, lon],
                 "half_m": footprints.HALF_M}

        # Looked up on each call rather than bound once, so a test can replace
        # them.
        def gba() -> dict[str, Any]:
            return {**footprints.fetch_gba(lat, lon), "source": footprints.GBA}

        def overture() -> dict[str, Any]:
            return {**footprints.fetch(lat, lon), "source": footprints.OVERTURE}

        def attempt(fn):
            """``(payload, error)``, where a missing tile is a payload.

            GBA publishes 922 tiles of a possible 2,592 and the rest are ocean
            and ice, so an empty answer there is a fact about the site, not a
            failure, and is cached like any other.
            """
            try:
                return fn(), None
            except footprints.TileNotPublished as gap:
                return {**empty, "tile_published": False, "tile": str(gap)}, None
            except Exception as err:                     # noqa: BLE001
                return None, err

        # The mesh's own source first, because that is what this must draw. The
        # other stays as a fallback rather than nothing: it is one HTTP
        # dependency against another, and an inspector that 502s is useless
        # exactly when someone is trying to find out why a case looks wrong.
        # `fallback_from` then says the picture is not the mesh's, and why.
        drawn = _drawn_from(source)
        first, other = ((overture, gba) if drawn == footprints.OVERTURE
                        else (gba, overture if footprints.OVERTURE_FALLBACK
                              else None))
        stage("buildings")
        fc, err = attempt(first)
        if fc is not None and drawn != source:
            fc["fallback_from"] = (
                "overture not enabled here: install casebroker[overture] and "
                "set CASEBROKER_OVERTURE_FALLBACK to draw this case from the "
                "source it was meshed from")
        elif fc is None and other is not None:
            fc, later = attempt(other)
            if fc is None:
                err = later
            else:
                fc["fallback_from"] = f"{drawn} unavailable: {str(err)[:120]}"
                # A fact about today, which `cached()` refuses anyway. Written
                # as cacheable, a background read handed it to a cache that
                # would not serve it, and every poll started the read again.
                transient = True
        if fc is None:
            # A reachability failure, unlike a missing tile, says nothing about
            # the site -- so it is reported and NOT cached, and the other two
            # layers still get drawn.
            transient = True
            fc = {**empty, "buildings_error": str(err)[:200]}

        # What the site is made of BESIDES buildings. Cached with the footprints
        # because they answer the same question -- "what will this case actually
        # be" -- and because finding out after 66 core-hours is worse than
        # finding out now. Neither raises: a dead raster host is a fact about
        # today, not about the site.
        stage("terrain")
        fc["terrain"] = footprints.terrain(lat, lon)
        stage("canopy")
        fc["canopy"] = footprints.canopy(lat, lon, recipe=recipe)
        # v7 on: the runner drops a crown where one of THESE buildings stands.
        if footprints.drops_crowns_under_buildings(recipe):
            fc["canopy"] = footprints.drop_columns_under_buildings(fc["canopy"], fc, lat, lon)
        # "unavailable" and "unknown" are facts about TODAY -- a raster host that
        # did not answer, a library that is not there -- and caching them freezes
        # one bad moment into "this site has no terrain and no trees" for the
        # life of the case. Only the buildings failure used to set `transient`,
        # so a canopy read that timed out once was served as a treeless site
        # forever. "flat" and "none" are facts about the SITE and stay cacheable.
        for layer in (fc["terrain"], fc["canopy"]):
            if layer.get("source") in ("unavailable", "unknown"):
                transient = True
        return fc, transient

    @app.get("/v1/cases/{case_id}/footprints", dependencies=[ReadAuth])
    def case_footprints(case_id: str, response: Response, refresh: bool = False,
                        background: bool = False) -> dict[str, Any]:
        """Everything this case will be meshed from: buildings, terrain, trees.

        GeoJSON footprints with predicted heights, plus a GEDTM30 relief grid
        and a Meta/WRI canopy-height grid over the mesh domain. The dashboard
        cannot fetch any of it itself -- all three are GeoParquet or
        Cloud-Optimized GeoTIFF on object storage, with no REST API and no tile
        endpoint a browser could call -- so the broker runs the queries.

        The buildings come from the source THIS case's mesh was built from,
        which :func:`footprints.mesh_source` decides: what the case's run
        reported, Overture for a case that finished before the builder could
        mesh GBA, and GBA otherwise. The response carries it as `mesh_source`,
        with `mesh_source_basis` saying how it is known; `source` is what
        actually answered, and `fallback_from` says why the two differ when
        they do.

        It is deliberately the SAME sources and the same bbox derivation the
        runner uses, so the picture is the geometry that gets meshed. Drawing
        OSM footprints, a basemap tile, or the OTHER building source would be
        worse than drawing nothing: it would look like a check while disagreeing
        with the mesh, and it would disagree most exactly where checking matters.

        Cached after the first fetch; `refresh=true` forces a re-query, and so
        does a cached row written by an older build or drawn from a source this
        case would not be drawn from now.

        `background=true` answers a cache miss at once: 202 with `pending`,
        `stage`, `done` and `of`, while a thread does the reads; asking again
        gets the progress and finally the payload. A first look can outlast the
        proxy in front of the broker, and no request is open across it this way.
        It ignores `refresh`, which would restart the read on every poll.
        """
        row = db.get_case(conn, case_id)
        if row is None:
            raise HTTPException(404, "no such case")
        row = dict(row)
        metrics = row.get("metrics") or {}
        if isinstance(metrics, str):
            metrics = json.loads(metrics)
        source, basis = footprints.mesh_source(row["state"], metrics,
                                               row.get("updated_at"))
        meshed = {"mesh_source": source, "mesh_source_basis": basis}
        spec = row.get("spec") or {}
        if isinstance(spec, str):
            spec = json.loads(spec)
        recipe = row.get("recipe") or spec.get("recipe")
        canopy_model = footprints.chm_model_for(recipe)[0]

        def cached() -> dict[str, Any] | None:
            if refresh and not background:
                return None
            hit = db.get_footprints(conn, case_id)
            if not hit:
                return None
            fc = json.loads(hit["geojson"])
            # A payload written by an older build is a miss, not a hit. The
            # cache is keyed on case_id alone, so without this check the first
            # version of this endpoint answers forever -- which is how adding
            # terrain and canopy produced a fleet of cases that reported no
            # trees anywhere rather than re-querying once.
            if fc.get("payload_v") != footprints.PAYLOAD_VERSION:
                return None
            # Nor is a row drawn from a source this case would not be drawn from
            # now a hit: the pre-switch Overture row of a case GBA will mesh, or
            # a fallback taken while the real source was down. Served from the
            # cache it would stay the wrong picture for good. Rows cached before
            # the switch carry no `source` at all: Overture.
            if (fc.get("source") or footprints.OVERTURE) != _drawn_from(source):
                return None
            # Nor a canopy from the other model: a case respecced onto (or off)
            # a v2 recipe keeps its case_id, and its trees would stay v1's.
            # "none" is a fact about the site under either model.
            can = (fc.get("canopy") or {}).get("source")
            if can not in ("none", canopy_model):
                return None
            return {**fc, **meshed, "cached": True,
                    "fetched_at": hit["fetched_at"]}

        if (hit := cached()) is not None:
            return hit
        lat, lon = spec.get("lat"), spec.get("lon")
        if lat is None or lon is None:
            raise HTTPException(422, "case spec carries no lat/lon")
        lat, lon = float(lat), float(lon)

        def build(stage=lambda name: None) -> tuple[dict[str, Any], bool]:
            """The payload, and whether it is a fact about today (so not cached)."""
            with footprints_locks_guard:
                lock = footprints_locks.setdefault(case_id, threading.Lock())
            with lock:
                # Whoever held the lock before us may have just answered this case.
                if (hit := cached()) is not None:
                    return hit, False
                # ONE preview at a time across the process, because the memory
                # ceilings are per call and not per process: every layer builds its
                # own DuckDB with its own budget and its own GDAL cache, and this
                # endpoint is sync, so it holds a threadpool slot for the 8-15
                # seconds the remote reads take while the next caller starts its own
                # everything. Two at once already asks for more than the instance
                # has. 503 with Retry-After is the honest answer when the queue is
                # full; the alternative is the platform killing the process, which is
                # how this branch started.
                try:
                    with footprints.exclusive():
                        fc, transient = _building_query(lat, lon, source, recipe, stage)
                except footprints.GeoBusy as busy:
                    raise HTTPException(503, str(busy),
                                        headers={"Retry-After": "30"}) from busy
                fc["payload_v"] = footprints.PAYLOAD_VERSION
                if not transient:
                    db.put_footprints(conn, case_id, json.dumps(fc), fc["n"])
            return {**fc, **meshed, "cached": False}, transient

        if not background:
            return build()[0]

        key = (case_id, _drawn_from(source), canopy_model)

        def run(job: dict[str, Any]) -> None:
            def stage(name: str) -> None:
                job["stage"] = name
            try:
                payload, transient = build(stage)
            except Exception as err:                     # noqa: BLE001
                job["error"] = err
            else:
                if transient:
                    job["result"] = payload
                else:
                    with footprints_locks_guard:
                        footprints_jobs.pop(key, None)
                    return
            job["finished_at"] = time.monotonic()

        with footprints_locks_guard:
            job = footprints_jobs.get(key)
            if job is None:
                now = time.monotonic()
                for old, j in list(footprints_jobs.items()):
                    if now - j.get("finished_at", now) > FOOTPRINTS_JOB_KEEP_SECONDS:
                        del footprints_jobs[old]
                job = footprints_jobs[key] = {"stage": "queued"}
                threading.Thread(target=run, args=(job,), daemon=True,
                                 name=f"footprints-{case_id}").start()
            elif "finished_at" in job:
                del footprints_jobs[key]
        if "finished_at" in job:
            if "error" in job:
                err = job["error"]
                if isinstance(err, HTTPException):
                    raise err
                raise HTTPException(500, f"site preview failed: {str(err)[:160]}")
            return job["result"]
        response.status_code = 202
        name = job["stage"]
        return {"pending": True, "stage": name, "of": len(FOOTPRINTS_STAGES),
                "done": FOOTPRINTS_STAGES.index(name) if name in FOOTPRINTS_STAGES else 0}

    @app.post("/v1/cases/{case_id}/cancel")
    def cancel_case(case_id: str, body: CancelIn, user=AdminAuth) -> dict[str, Any]:
        """Pull a leased case off its node. The node stops at its next
        heartbeat; the attempt is refunded; the case is requeued, or parked in
        quarantine with the reason. Admin only: it ends a solve on purpose."""
        try:
            return db.cancel_case(conn, case_id, by=user["username"], reason=body.reason,
                                  park=body.park)
        except KeyError:
            raise HTTPException(404, "no such case")
        except ValueError as e:
            raise HTTPException(409, str(e))

    @app.get("/v1/cases/{case_id}", dependencies=[ReadAuth])
    def get_case(case_id: str) -> dict[str, Any]:
        row = db.get_case(conn, case_id)
        if row is None:
            raise HTTPException(404, "no such case")
        # Never served: the lease id is what a holder presents on every call
        # after the lease, and this record goes to any reader (see _CASE_COLS).
        row.pop("lease_id", None)
        # Where it is -- country, nearest town and how far -- answered offline
        # (casebroker/places.py). Computed on read, so every case has it,
        # including the ones posted before this existed. Never fatal: a case
        # whose spec has no usable coordinates simply has no place.
        try:
            spec = json.loads(row.get("spec") or "{}") if isinstance(row.get("spec"), str) else (row.get("spec") or {})
            row["place"] = places.locate(float(spec["lat"]), float(spec["lon"]))
        except (KeyError, TypeError, ValueError):
            row["place"] = None
        # Parsed, unlike `metrics` and `spec` (which this endpoint has always
        # returned as the TEXT they are stored as, and the dashboard parses):
        # telemetry is new, so there is no reader to keep compatible, and {} is
        # "nothing reported" without a null check.
        # The pedestrian fields this case holds (no bytes): what tells the page it
        # can draw the wind without a field source of its own.
        row["fields"] = db.case_fields(conn, case_id)
        # And what has arrived where results are kept (custody): the master's receipts.
        row["receipts"] = db.case_receipts(conn, case_id)
        row["telemetry"] = dataset.parse_obj(row.get("telemetry"))
        if db.nests_deeper(row["telemetry"], db.TELEMETRY_MAX_DEPTH + 1):
            # Deeper than post_telemetry now accepts (+1 for the kind level):
            # a row written before that bound. pydantic-core cannot render it,
            # and a record that answers 500 is worse than one without telemetry.
            print(f"[telemetry] {case_id}: stored telemetry nests too deep to serve",
                  file=sys.stderr)
            row["telemetry"] = {}
        # The one urban column that depends on the wind direction, hung on the field
        # solved for that direction (the viewer shows it beside U_ref).
        dataset.attach_lambda_f(row["fields"], row["telemetry"], dataset.parse_obj(row.get("metrics")))
        # Where this case sits in the campaign, from the same cached aggregate
        # /v1/dataset serves -- but never WAITING for it: the record does not
        # depend on the aggregate, and a cold one is seconds of work at campaign
        # scale. peek() serves what there is, even a minute stale, and refreshes
        # it in the background; {} until the first one after a start is ready.
        # Never fatal, like `place`: a ranking that cannot be had is absent.
        # Ranked among cases of its OWN recipe: a Radiance case's run time against
        # CFD solves would place every one of them at the bottom.
        try:
            agg = dataset_cache.peek()
            row["percentiles"] = agg.for_recipe(row.get("recipe")).percentiles(row) if agg is not None else {}
        except Exception as exc:                     # noqa: BLE001
            print(f"[dataset] percentiles for {case_id} failed: {exc!r}", file=sys.stderr)
            row["percentiles"] = {}
        return row


    @app.get("/v1/errors", dependencies=[ReadAuth])
    def list_errors(limit: int = Query(2000, ge=1)) -> dict[str, Any]:
        """Every case carrying an error, in full, with each failed attempt and the
        machine it failed on -- what the dashboard's "Copy all errors" pastes into
        a bug report. Read scope: an error message is a solver log tail, and
        nothing here is more than the case list already shows."""
        return db.list_errors(conn, limit=limit)

    @app.get("/v1/cases", dependencies=[ReadAuth])
    def list_cases(state: str | None = None, split: str | None = None,
                   city_cluster: str | None = None, limit: int = 50,
                   offset: int = 0, sort: str | None = None,
                   direction: str = "desc", include_spec: bool = True,
                   label: str | None = None,
                   recipe: str | None = Query(None, max_length=128),
                   after: str | None = Query(None, max_length=128)) -> dict[str, Any]:
        """A page of cases for the dashboard's case browser -- most recently
        touched first, optionally filtered by state/split/city/label/recipe.
        Distinct from ``GET /v1/cases/{case_id}`` (one case by id, used for a
        direct lookup).

        ``include_spec=false`` leaves out the largest column, which more than
        halves the page; a caller that wants one case's spec asks for that case.
        ``after=<case_id>`` pages by key, in case_id order, and a case_id-ordered
        answer carries ``next_after`` (see db.list_cases)."""
        return db.list_cases(conn, state=state, split=split, city_cluster=city_cluster,
                             limit=limit, offset=offset, sort=sort, direction=direction,
                             include_spec=include_spec, label=label, recipe=recipe or None,
                             after=after)

    # -- browser push: told with the tab closed (casebroker/push.py) ----------------
    #
    # Any READER may subscribe a browser -- an account of any role, a share link, a
    # read token -- since a notice says no more than the dashboard already shows
    # them, and the admin-only kinds are dropped for everyone else. A subscription
    # belongs to the credential that made it: only that credential can read, change,
    # test or delete it, and the notifier re-checks it at every send.

    def _token_tag(token: str) -> str:
        """Which env token made a subscription, without keeping the token: 64 bits of
        its SHA-256, enough to tell the configured tokens apart and useless to log in."""
        return hashlib.sha256(token.encode("utf-8", "surrogatepass")).hexdigest()[:16]

    def _push_principal(request: Request) -> tuple[str, str, str]:
        """(kind, who, role) of the caller, most specific credential first, as whoami."""
        user = _session_principal(request)
        if user:
            return "user", user["username"], user["role"]
        machine = _machine_principal(request)
        if machine:
            return "machine", machine["name"], "operator"
        supplied = _supplied_token(request)
        if supplied and _env_token_ok(supplied, tokens):
            return "token", "write:" + _token_tag(supplied), "operator"
        if supplied and _env_token_ok(supplied, readonly_tokens):
            return "token", "read:" + _token_tag(supplied), "viewer"
        share = _share_principal(request)
        if share:
            return "share", str(share["id"]), "viewer"
        if _auth_is_open():
            return "open", "open", "admin"
        raise HTTPException(401, "log in, or send a valid bearer token")

    def _push_role_of(sub: dict[str, Any]) -> str | None:
        """For the notifier: the role a subscription's credential has now, or None.
        An env token removed from the environment ends its subscriptions too."""
        kind, who = sub["subscriber_kind"], sub["subscriber"]
        if kind == "token":
            scope, _, tag = who.partition(":")
            bucket = tokens if scope == "write" else readonly_tokens
            return sub.get("role") if any(_ct_eq(_token_tag(t), tag) for t in bucket) else None
        if kind == "open":
            return "admin" if _auth_is_open() else None
        return push.default_role_of(conn, sub)

    app.state.push_role_of = _push_role_of        # what the notifier is handed; a test can too

    def _own_subscription(request: Request, endpoint: str) -> tuple[dict[str, Any], str]:
        """The caller's own subscription and their role. Somebody else's is a 404,
        the same answer as none at all, so an endpoint cannot be probed for."""
        kind, who, role = _push_principal(request)
        row = db.push_subscription(conn, endpoint)
        if row is None or (row["subscriber_kind"], row["subscriber"]) != (kind, who):
            raise HTTPException(404, "this browser has no push subscription here")
        return row, role

    def _push_on() -> None:
        if not push.enabled():
            raise HTTPException(409, "push notifications are switched off on this broker (CASEBROKER_PUSH=0)")

    sw_source: list[bytes] = []

    @app.get("/sw.js", include_in_schema=False)
    def service_worker() -> Response:
        """The service worker that shows a push (static/sw.js). At the root so its
        scope is the whole dashboard. `no-cache` because a browser keeps running the
        worker it has until it sees a different one, and Cloudflare caches .js by
        extension: a stale copy at the edge would pin every browser to it."""
        if not sw_source:
            sw_source.append((_STATIC_DIR / "sw.js").read_bytes())
        return Response(content=sw_source[0], media_type="application/javascript",
                        headers={"Cache-Control": "no-cache"})

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def web_manifest() -> Response:
        """What lets iOS put the dashboard on the Home Screen, where alone Safari on an
        iPhone or iPad offers push (push.MANIFEST)."""
        return Response(content=json.dumps(push.MANIFEST), media_type="application/manifest+json",
                        headers={"Cache-Control": "no-cache"})

    @app.get("/v1/push/key", dependencies=[ReadAuth])
    def push_key() -> dict[str, Any]:
        """The VAPID public key a browser subscribes with, and whether push is on."""
        return push.key_state(conn)

    @app.get("/v1/push/events", dependencies=[ReadAuth])
    def push_events(request: Request) -> dict[str, Any]:
        """The catalog: each kind, its broker-wide switch, and whether the caller may
        receive it."""
        _, _, role = _push_principal(request)
        state = push.key_state(conn)
        return {"enabled": state["enabled"], "reason": state["reason"], "role": role,
                "admin": role == "admin", "events": push.catalog(conn, role)}

    @app.post("/v1/push/subscriptions", dependencies=[ReadAuth])
    def push_subscribe(body: push.SubscribeIn, request: Request) -> dict[str, Any]:
        """Subscribe this browser: ``{subscription: PushSubscription.toJSON(), events}``.
        Posting the same endpoint again replaces it (new keys, new kinds)."""
        _push_on()
        kind, who, role = _push_principal(request)
        sub = body.subscription
        why = push.check_endpoint(sub.endpoint) or push.check_keys(sub.keys.p256dh, sub.keys.auth)
        if why:
            raise HTTPException(422, why)
        requested = body.events
        old = db.push_subscription(conn, body.replaces) if body.replaces else None
        if old is not None and (old["subscriber_kind"], old["subscriber"]) != (kind, who):
            old = None
        if requested is None and old is not None:
            requested = old["events"]
        events = push.events_for(requested, role)
        try:
            made = db.save_push_subscription(
                conn, sub.endpoint, sub.keys.p256dh, sub.keys.auth, events, kind, who, role,
                (request.headers.get("user-agent") or "")[:300] or None)
        except ValueError:
            raise HTTPException(429, "this broker holds as many push subscriptions as it will; "
                                     "ask an admin to clear out old ones") from None
        if old is not None and old["endpoint"] != sub.endpoint:
            db.delete_push_subscription(conn, old["endpoint"])
        # The address the page was opened on, which a browser names in Origin: the
        # VAPID subject a push service (Apple's, strictly) is happy with. Only when it
        # is the host this request reached, so it is how people reach the broker.
        origin = push.origin_subject(request.headers.get("origin"))
        if origin and urlsplit(origin).hostname == (request.headers.get("host") or "").split(":")[0].lower():
            db.remember_push_origin(conn, origin)
        return {"endpoint": sub.endpoint, "events": events, "status": made}

    @app.get("/v1/push/subscriptions", dependencies=[ReadAuth])
    def push_subscription(request: Request,
                          endpoint: str = Query(..., min_length=12, max_length=push.ENDPOINT_MAX)) -> dict[str, Any]:
        """This browser's subscription as the broker holds it (never its keys).
        The endpoint in a query string reaches the proxy's log; that is not a way
        in, since the push service carries a message to it only when it is signed
        with this broker's VAPID key."""
        row, role = _own_subscription(request, endpoint)
        return {"endpoint": row["endpoint"], "events": row["events"], "role": role,
                "created_at": row["created_at"], "last_sent_at": row["last_sent_at"],
                "last_error": row["last_error"], "failures": row["failures"]}

    @app.put("/v1/push/subscriptions", dependencies=[ReadAuth])
    def push_set_events(body: push.EventsIn, request: Request) -> dict[str, Any]:
        row, role = _own_subscription(request, body.endpoint)
        events = push.events_for(body.events, role)
        db.set_push_subscription_events(conn, row["endpoint"], events)
        return {"endpoint": row["endpoint"], "events": events}

    @app.delete("/v1/push/subscriptions", dependencies=[ReadAuth])
    def push_unsubscribe(body: push.EndpointIn, request: Request) -> dict[str, Any]:
        row, _ = _own_subscription(request, body.endpoint)
        return {"deleted": db.delete_push_subscription(conn, row["endpoint"])}

    @app.post("/v1/push/test", dependencies=[ReadAuth])
    def push_test(body: push.EndpointIn, request: Request) -> dict[str, Any]:
        """One push to this browser now, and what the push service said."""
        _push_on()
        row, _ = _own_subscription(request, body.endpoint)
        return push.send_test(conn, row)

    @app.put("/v1/push/policy")
    def push_policy(body: push.PolicyIn, request: Request, user=AdminAuth) -> dict[str, Any]:
        """The broker-wide switch per kind: off here, nobody is sent it, whatever
        their browser asked for. Merged into what is set; audited as a setting."""
        unknown = sorted(set(body.events) - set(push.CATALOG))
        if unknown:
            raise HTTPException(422, "no such notice kind: " + ", ".join(unknown))
        merged = {**push.policy(conn), **body.events}
        db.set_setting(conn, db.PUSH_POLICY_KEY, json.dumps(merged, sort_keys=True), by=user["username"])
        return push_events(request)

    return app


# Lazy default instance for "uvicorn casebroker.app:app", configured from the
# environment. Built on first attribute access rather than at import, so merely
# importing this module (as the tests do) never creates a stray database file in
# the working directory.
def __getattr__(name: str):
    if name == "app":
        global _default_app
        try:
            return _default_app
        except NameError:
            _default_app = create_app()
            return _default_app
    raise AttributeError(name)

#!/bin/bash
#SBATCH -J e3d-node-ice
#SBATCH -N 1 -n 24
#SBATCH -t 08:00:00
#SBATCH -p ice-cpu
#SBATCH -q coe-ice
#SBATCH -A coa
#SBATCH --signal=B:TERM@180
#SBATCH -o logs/e3d_node_%j.out
#
# One E3D simulation node on ICE: the only thing installed here is the E3D binary, paired with the
# broker as "ice" (E3D setup-sim-node). Submit with slurm/submit_workers.sh, not by hand.
# docs/pace-hpc.md section 8 has the setup and what to watch.
#
# 24 ranks is the most one PACE job gets. A direction takes ~22 min on it, so a 32-direction case is
# ~12 h and outlives this 8 h shift. That is fine: every finished direction is sent to the broker as
# it finishes, and after CHUNK_HOURS (default 7) of one lease the node hands the case on at the next
# direction boundary, and the next worker continues it from the broker's copy of the mesh and the
# directions. Should a direction still be running at the wall, SIGTERM (180 s before it) releases the
# case with its attempt refunded and only that direction is lost.
#
# Not preemptible (coe-ice has no embers), so no --requeue.
#
#   CHUNK_HOURS=6.5   hand off after 6.5 h instead; CHUNK_HOURS=0 never hands off (a case then runs
#                     until the wall's SIGTERM takes the direction in flight)

set -uo pipefail

# Chain guard. submit_workers.sh passes CHAIN_PREV, the job this one follows. If that job ended
# within CHAIN_MIN_SECONDS something is wrong -- a broken shim, a node that lost its pairing, an
# empty queue, a scancel -- so end quietly instead of leasing cases only to fail them. This job
# then ends in seconds too, and the next in the chain sees exactly that: the rest of the chain
# falls through without ever leasing. (scancel one pending job of a chain to stop the rest.)
min=${CHAIN_MIN_SECONDS:-900}
if [ -n "${CHAIN_PREV:-}" ]; then
    prev=$(sacct -j "$CHAIN_PREV" -X -n -P -o State,ElapsedRaw 2>/dev/null | head -1)
    secs=${prev##*|}
    if [[ "$secs" =~ ^[0-9]+$ ]] && [ "$secs" -lt "$min" ]; then
        echo "chain stopped: job $CHAIN_PREV (${prev%%|*}) ran ${secs}s, under ${min}s -- not starting a worker"
        exit 0
    fi
fi

B=$HOME/windcomfort/bin

# Hand the case on at a direction boundary before the wall. Passed as E3D_CHUNK_HOURS, not as
# --chunk-hours: an E3D from before the option refuses the whole command line, and this job would
# end in seconds; one from before the variable ignores it and runs as it always did.
chunk=${CHUNK_HOURS:-7}
if ! [[ "$chunk" =~ ^[0-9]+([.][0-9]+)?$ ]]; then
    echo "CHUNK_HOURS=$chunk is not a number of hours (0 turns handing off off) -- not starting a worker"
    exit 2
fi
if [[ "$chunk" =~ ^0+([.]0+)?$ ]]; then unset E3D_CHUNK_HOURS; else export E3D_CHUNK_HOURS=$chunk; fi

# Take the fleet's target build from the broker first: a job runs E3D unsupervised, so nothing
# else ever moves it to a new build. sync verifies the file against the hash the broker's admin
# registered and replaces E3D by a rename, which leaves a job already running the old one
# undisturbed. An E3D from before sync, a broker that cannot be reached or holds no file for the
# target: this job runs the E3D that is installed, as before.
timeout 900 "$B/E3D" node-release sync --exe "$B/E3D" \
    || echo "E3D was not updated (the line above says why); this job runs the build installed"

# When TMPDIR is /tmp (or shared across jobs on one node), SLURM does not wipe it at job end.
# Sweep this user's scratch dirs from jobs squeue says are over (and earlier restarts of this
# job); only when squeue names THIS job is its list believed.
JOB_TAG="${SLURM_JOB_ID:-local}_${SLURM_RESTART_COUNT:-0}"
live=$(squeue -h -u "$(id -un)" -o %A 2>/dev/null || true)
if [ -n "${SLURM_JOB_ID:-}" ] && grep -qx "$SLURM_JOB_ID" <<< "$live"; then
    for old in "${TMPDIR:-/tmp}"/e3d-{bin,xdg,pstore,work}.*.*; do
        [ -e "$old" ] && [ -O "$old" ] && [ ! -L "$old" ] || continue
        rest=${old##*/e3d-}; rest=${rest#*.}; tag=${rest%%.*}; jid=${tag%%_*}
        [[ "$jid" =~ ^[0-9]+$ ]] || continue
        if ! grep -qx "$jid" <<< "$live" || { [ "$jid" = "$SLURM_JOB_ID" ] && [ "$tag" != "$JOB_TAG" ]; }; then
            chmod -R u+rwX "$old" 2>/dev/null || true
            rm -rf "$old"
        fi
    done
fi

# Run the node from this job's own copy of E3D, on node-local scratch: run-sim-node starts every
# step of a case (build, solve, ...) by its own path again, so a job running $B/E3D itself would
# switch builds in the middle of a case the moment another job's sync swapped a new one in. Same
# file name, so a single-file build reuses what it unpacked under ~/.net instead of unpacking again.
E3D=$B/E3D
if bin=$(mktemp -d "${TMPDIR:-/tmp}/e3d-bin.$JOB_TAG.XXXXXX") && cp "$B/E3D" "$bin/E3D"; then
    E3D=$bin/E3D
else
    echo "could not copy E3D to node-local scratch; running $B/E3D itself, which another job's sync can replace mid-case"
fi

# What SLURM holds for these jobs, to the broker's Worker Fleet -- now, and every
# FLEET_REPORT_SECONDS (300; 0: never) while this job runs: a job that has not started has
# never called the broker, so the dashboard knows of it only through this (fleet_report.py).
fleet_report() { python3 "$B/fleet_report.py" --cluster ICE --name "${SLURM_JOB_NAME:-e3d-node-ice}" >/dev/null 2>&1; }
if command -v python3 >/dev/null && [ -f "$B/fleet_report.py" ]; then
    fleet_report &
    every=${FLEET_REPORT_SECONDS:-300}
    if [[ "$every" =~ ^[0-9]+$ ]] && [ "$every" -gt 0 ]; then
        ( while sleep "$every"; do fleet_report; done ) >/dev/null 2>&1 &
    fi
fi

# Rootless podman needs a private runtime dir and graph root per job: when TMPDIR is /tmp, fixed
# names (/tmp/xdg, /tmp/pstore, /tmp/e3d-work) collide with other users and with sibling jobs on
# the same node (7 Phoenix podman-info failures + mid-solve exit-127 overlay loss, 2026-12-25).
scratch_root=${TMPDIR:-/tmp}
mkdir -p "$scratch_root" 2>/dev/null || scratch_root=/tmp
export XDG_RUNTIME_DIR=$(mktemp -d "$scratch_root/e3d-xdg.$JOB_TAG.XXXXXX"); chmod 700 "$XDG_RUNTIME_DIR"
export PACE_PSTORE=$(mktemp -d "$scratch_root/e3d-pstore.$JOB_TAG.XXXXXX")
export EDDY3D_CONTAINER_CLI=$B/podman-pace.sh

# Warm podman before E3D probes it. At start E3D asks the engine `info` with a 5 s budget and
# pulls the Radiance image only when that answers; a cold rootless store on node-local scratch
# can take longer, and the node then runs the whole shift WITHOUT the thermal recipe
# (surf-1008/..., casebroker docs/thermal.md) and says so: "does not declare the thermal recipe".
# A shim that does not answer at all means no containers, so no cases of any recipe.
timeout 300 "$B/podman-pace.sh" info >/dev/null 2>&1 \
    || echo "podman did not answer within 300 s; E3D will find no container engine (docs/pace-hpc.md section 3)"

# --done is on the persistent scratch so a part that did not finish uploading before the wall is
# still there for the next job's sweep. --work is node-local: a case in flight is not resumed here,
# the next worker continues it from the broker.
DONE=${E3D_DONE:-/storage/ice1/0/3/pkastner3/windcomfort/done}; mkdir -p "$DONE"
# ICE scratch is a 300 GB quota on a filesystem with petabytes free, so the disk never LOOKS low to
# the node. Past this many GB of archives in --done, the node deletes the files of finished cases the
# broker holds in full, oldest first, each only when its hash is the one the broker holds (Eddy3D
# DonePrune, builds from 2026-10-12; an older build ignores the variable). 2026-10-11: 263 of 300 GB,
# 79 GB of it done archives.
export E3D_MAX_DONE_GB=${E3D_MAX_DONE_GB:-100}
WORK=$(mktemp -d "$scratch_root/e3d-work.$JOB_TAG.XXXXXX")

echo "node ice-${SLURM_JOB_ID} on $(hostname), $(nproc) cores, work=$WORK, chain prev=${CHAIN_PREV:-none}," \
     "${E3D_CHUNK_HOURS:+hands a case on after $E3D_CHUNK_HOURS h}${E3D_CHUNK_HOURS:-never hands a case on}"
exec "$E3D" run-sim-node --engine docker --cpus "${SLURM_NTASKS:-24}" --cluster ICE \
    --work "$WORK" --done "$DONE" ${MAX_CASES:+--max-cases "$MAX_CASES"} --drain --max-idle-polls 10

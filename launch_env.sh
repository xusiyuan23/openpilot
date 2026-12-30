#!/usr/bin/env bash

export OMP_NUM_THREADS=1
export MKL_NUM_THREADS=1
export NUMEXPR_NUM_THREADS=1
export OPENBLAS_NUM_THREADS=1
export VECLIB_MAXIMUM_THREADS=1
export SPINNER_DETAILED=1

if [ -z "$AGNOS_VERSION" ]; then
  export AGNOS_VERSION="12.4"
fi

export STAGING_ROOT="/data/safe_staging"

# BluePilot: background helper resource policy (system/manager/bp_resources.py)
# BLOCK still decides whether a helper runs at all; this only limits CPU/IO/memory.
# Rollback switch: set BP_BG_LIMIT=0 (or BP_BG_CGROUP=0 to keep affinity/nice only).
export BP_BG_LIMIT="${BP_BG_LIMIT:-1}"
export BP_BG_CGROUP="${BP_BG_CGROUP:-auto}"
export BP_BG_CPUS="${BP_BG_CPUS:-0,2}"
export BP_BG_NICE="${BP_BG_NICE:-10}"
export BP_BG_IONICE="${BP_BG_IONICE:-2:7}"
export BP_BG_OOM_SCORE_ADJ="${BP_BG_OOM_SCORE_ADJ:-500}"
export BP_BG_CPU_QUOTA_PCT="${BP_BG_CPU_QUOTA_PCT:-200}"
export BP_BG_CPU_WEIGHT="${BP_BG_CPU_WEIGHT:-10}"
export BP_BG_IO_WEIGHT="${BP_BG_IO_WEIGHT:-10}"
export BP_BG_MEM_HIGH_MB="${BP_BG_MEM_HIGH_MB:-384}"
export BP_BG_MEM_MAX_MB="${BP_BG_MEM_MAX_MB:-0}"

export BP_RAYLIB_UI=1

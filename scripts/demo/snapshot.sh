#!/usr/bin/env bash
# =============================================================================
# scripts/demo/snapshot.sh — restic snapshot of demo DB + content store + env
#
# Two kinds:
#   predeploy <to-sha>  Run by deploy-demo.yml before every roll. Tags:
#                       predeploy, from=<running sha>, to=<new sha>.
#                       Keeps the last 20 predeploy snapshots.
#   gold <label>        Manual baseline. Tags: gold, label=<label>.
#                       Never removed by any automatic forget.
#
# Runs as the deploy user; the script is piped over SSH so the server copy
# does not need to be current. restic runs in a pinned container, so the
# root-only password file is mounted by dockerd and never read by deploy.
#
# Manual gold snapshot (from a checkout of main):
#   ssh deploy@<demo-host> "bash -s -- gold <label>" < scripts/demo/snapshot.sh
#
# Exit codes:
#   0 — snapshot (and forget, for predeploy) succeeded
#   1 — bad usage or invalid argument
#   2 — pg_dump failed
#   3 — restic backup failed
#   4 — restic forget failed
#
# Restore: restic restore <snapshot-id> --target <dir>, then
#   gunzip -c <dir>/dump/db.dump.gz | pg_restore -d <db> --clean
# =============================================================================

set -euo pipefail

INSTALL_DIR="${INSTALL_DIR:-/opt/studybuddy}"
RESTIC_IMAGE="restic/restic:0.18.1"
RESTIC_REPO="${RESTIC_REPO:-$INSTALL_DIR/backups/restic}"
RESTIC_PASSWORD_FILE="${RESTIC_PASSWORD_FILE:-/etc/restic/studybuddy.password}"
PREDEPLOY_KEEP=20

KIND="${1:-}"
case "$KIND" in
  predeploy)
    [[ $# -eq 2 && "$2" =~ ^[0-9a-f]{7,40}$ ]] || { echo "usage: $0 predeploy <to-sha>" >&2; exit 1; }
    FROM_SHA="$(sed -n 's/^DEPLOY_SHA=//p' /home/deploy/.env.deploy 2>/dev/null || true)"
    FROM_SHA="${FROM_SHA:-unknown}"
    TAGS=(--tag predeploy --tag "from=$FROM_SHA" --tag "to=$2")
    ;;
  gold)
    [[ $# -eq 2 && "$2" =~ ^[A-Za-z0-9._-]+$ ]] || { echo "usage: $0 gold <label: [A-Za-z0-9._-]+>" >&2; exit 1; }
    TAGS=(--tag gold --tag "label=$2")
    ;;
  *)
    echo "usage: $0 {predeploy <to-sha> | gold <label>}" >&2
    exit 1
    ;;
esac

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

log() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*"; }

restic_run() {
  docker run --rm --hostname "$(hostname -s)" \
    -e RESTIC_REPOSITORY=/repo \
    -e RESTIC_PASSWORD_FILE=/secrets/restic.pw \
    -v "$RESTIC_REPO:/repo" \
    -v "$RESTIC_PASSWORD_FILE:/secrets/restic.pw:ro" \
    -v "$STAGE:/dump:ro" \
    -v "$INSTALL_DIR/.env.demo:/env/.env.demo:ro" \
    -v /data/content:/data/content:ro \
    "$RESTIC_IMAGE" "$@" </dev/null
}

log "step 1/3  pg_dump → staging ($KIND)"
if ! sudo /usr/bin/docker compose \
      -f "$INSTALL_DIR/docker-compose.yml" \
      -f "$INSTALL_DIR/docker-compose.demo.yml" \
      --env-file "$INSTALL_DIR/.env.demo" \
      exec -T db pg_dump -U studybuddy -Fc studybuddy </dev/null \
    | gzip -9 > "$STAGE/db.dump.gz"; then
  log "  pg_dump FAILED"
  exit 2
fi
log "  pg_dump OK ($(du -h "$STAGE/db.dump.gz" | cut -f1))"

log "step 2/3  restic backup"
if ! restic_run backup "${TAGS[@]}" \
    /dump/db.dump.gz /data/content /env/.env.demo; then
  log "  restic backup FAILED"
  exit 3
fi

if [[ "$KIND" == predeploy ]]; then
  log "step 3/3  restic forget — keep last $PREDEPLOY_KEEP predeploy"
  if ! restic_run forget --tag predeploy --keep-last "$PREDEPLOY_KEEP"; then
    log "  restic forget FAILED"
    exit 4
  fi
fi

log "snapshot complete"

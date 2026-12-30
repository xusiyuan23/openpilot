#!/usr/bin/env bash
# BluePilot bp-4.0 new HUD text rendering fix (+30% fonts / no overlap)
# Usage:
#   bash apply_newhud_fix_update.sh [target_dir]
# target_dir defaults to /data/openpilot (device) or ./bluepilot (cloud PC).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET="${1:-}"
if [ -z "$TARGET" ]; then
  if [ -d /data/openpilot/selfdrive/ui ]; then TARGET=/data/openpilot
  elif [ -d "$HERE/repo/bluepilot/selfdrive/ui" ]; then TARGET="$HERE/repo/bluepilot"
  elif [ -d "$HERE/bluepilot/selfdrive/ui" ]; then TARGET="$HERE/bluepilot"
  else echo "ERROR: pass target repo dir, e.g. bash apply_newhud_fix_update.sh /data/openpilot" >&2; exit 1
  fi
fi
TARGET="$(cd "$TARGET" && pwd)"
FILES=(
  "selfdrive/ui/onroad/hud_renderer_new.py"
)
STAMP="$(date +%Y%m%d%H%M%S)"
BACKUP="$TARGET/.bp_newhud_fix_backup_$STAMP"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP" 2>/dev/null || true' EXIT
tar -xzf "$HERE/bp_newhud_fix_update.tgz" -C "$TMP"
echo "==> target: $TARGET"
mkdir -p "$BACKUP"
for REL in "${FILES[@]}"; do
  mkdir -p "$TARGET/$(dirname "$REL")"
  if [ -f "$TARGET/$REL" ]; then
    mkdir -p "$BACKUP/$(dirname "$REL")"
    cp -a "$TARGET/$REL" "$BACKUP/$REL"
  fi
  cp "$TMP/$REL" "$TARGET/$REL"
  # Keep /data/openpilot/openpilot/... in sync if it is a separate copy.
  if [ -f "$TARGET/openpilot/$REL" ] && [ ! "$TARGET/openpilot/$REL" -ef "$TARGET/$REL" ]; then
    mkdir -p "$BACKUP/openpilot/$(dirname "$REL")"
    cp -a "$TARGET/openpilot/$REL" "$BACKUP/openpilot/$REL"
    cp "$TMP/$REL" "$TARGET/openpilot/$REL"
  fi
done
echo "==> backup: $BACKUP"
if command -v python3 >/dev/null 2>&1; then
  (cd "$TARGET" && python3 -m py_compile selfdrive/ui/onroad/hud_renderer_new.py) && echo "==> py_compile OK"
  (cd "$TARGET" && python3 -m compileall -q selfdrive/ui/onroad 2>/dev/null) || true
  echo "==> compileall done (best effort)"
fi
echo "==> Done. Reboot the comma 3 (sudo reboot) so the UI reloads the new HUD skin."
echo "    Rollback: cp -a \"$BACKUP/.\" \"$TARGET/\" && sudo reboot"
exit 0

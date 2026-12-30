#!/usr/bin/env bash
# BluePilot bp-4.0 update: classic HUD navigation card + AMap online navigation
#   * selfdrive/ui/onroad/hud_renderer.py  : classic HUD right-column nav card / ETA card
#   * selfdrive/navigation/navd.py         : AMap v5 driving route -> navInstruction/navRoute
#   * selfdrive/ui/onroad/hud_renderer_new.py: new HUD nav card
#   * selfdrive/ui/layouts/settings/osm.py : Map settings page (online nav toggle / key / destination)
#   * bluepilot/ui/lib/i18n.py             : Chinese labels for the settings page
#   * system/manager/process_config.py     : conditional navd process
# Usage:
#   bash apply_classic_nav_update.sh [target_dir]
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET="${1:-}"
if [ -z "$TARGET" ]; then
  if [ -d /data/openpilot/selfdrive/ui ]; then TARGET=/data/openpilot
  elif [ -d "$HERE/repo/bluepilot/selfdrive/ui" ]; then TARGET="$HERE/repo/bluepilot"
  elif [ -d "$HERE/bluepilot/selfdrive/ui" ]; then TARGET="$HERE/bluepilot"
  else echo "ERROR: pass target repo dir, e.g. bash apply_classic_nav_update.sh /data/openpilot" >&2; exit 1
  fi
fi
TARGET="$(cd "$TARGET" && pwd)"
FILES=(
  "selfdrive/ui/onroad/hud_renderer.py"
  "selfdrive/navigation/navd.py"
  "selfdrive/ui/onroad/hud_renderer_new.py"
  "selfdrive/ui/layouts/settings/osm.py"
  "bluepilot/ui/lib/i18n.py"
  "system/manager/process_config.py"
)
STAMP="$(date +%Y%m%d%H%M%S)"
BACKUP="$TARGET/.bp_classic_nav_backup_$STAMP"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP" 2>/dev/null || true' EXIT
tar -xzf "$HERE/bp_classic_nav_update.tgz" -C "$TMP"
echo "==> target: $TARGET"
mkdir -p "$BACKUP"
for REL in "${FILES[@]}"; do
  mkdir -p "$TARGET/$(dirname "$REL")"
  if [ -f "$TARGET/$REL" ]; then
    mkdir -p "$BACKUP/$(dirname "$REL")"
    cp -a "$TARGET/$REL" "$BACKUP/$REL"
  fi
  cp "$TMP/$REL" "$TARGET/$REL"
  if [ -d "$TARGET/openpilot" ] && [ ! "$TARGET/openpilot/$REL" -ef "$TARGET/$REL" ]; then
    if [ -f "$TARGET/openpilot/$REL" ]; then
      mkdir -p "$BACKUP/openpilot/$(dirname "$REL")"
      cp -a "$TARGET/openpilot/$REL" "$BACKUP/openpilot/$REL"
    fi
    mkdir -p "$TARGET/openpilot/$(dirname "$REL")"
    cp "$TMP/$REL" "$TARGET/openpilot/$REL"
  fi
done
echo "==> backup: $BACKUP"
if command -v python3 >/dev/null 2>&1; then
  (cd "$TARGET" && python3 -m py_compile "${FILES[@]}") && echo "==> py_compile OK"
fi
if [ -d /data/openpilot/selfdrive/ui ] && [ "$TARGET" = "/data/openpilot" ]; then
  pkill -f 'selfdrive.navigation.navd' 2>/dev/null || true
  pkill -x selfdrive.ui.ui 2>/dev/null || true
  echo "==> restarted navd + UI (manager respawns navd only when enabled with key)"
fi
echo "==> Done. Rollback: cp -a \"$BACKUP/.\" \"$TARGET/\""
exit 0

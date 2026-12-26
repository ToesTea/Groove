#!/usr/bin/env bash
# Called in the private staging directory created by deploy-device.ps1.
set -euo pipefail
umask 077
app="$HOME/.local/share/groove"
conf="$HOME/.config/groove"
stage="$PWD"
[[ "$stage" == "$HOME"/groove-deploy-* && -d "$stage" && ! -L "$stage" ]]
test -L "$app/current"
previous=$(readlink -f "$app/current")
[[ "$previous" == "$app"/release-* && -d "$previous" ]]
test -f "$app/db/groove.sqlite3"
for file in web.env listener.env publisher.env; do test -s "$conf/$file"; done
# Preserve the site from the installed unit, without printing its environment.
site=$(systemctl --user cat groove-web.service | sed -n 's/^Environment=GROOVE_SITE=//p')
[[ "$site" =~ ^https://[a-zA-Z0-9.-]+$ ]]
case "${1:-}" in
  backup)
    test ! -e "$stage/backup.sqlite3"
    printf '%s\n' "$previous" > "$stage/previous-release.txt"
    python3 - <<'PY'
import sqlite3
from pathlib import Path
source = Path.home() / ".local/share/groove/db/groove.sqlite3"
with sqlite3.connect(source.as_uri() + "?mode=ro", uri=True) as src, sqlite3.connect("backup.sqlite3") as dst:
    src.backup(dst)
    assert dst.execute("PRAGMA quick_check").fetchall() == [("ok",)]
PY
    sha256sum backup.sqlite3 > backup.sha256
    echo "Verified SQLite backup prepared."
    ;;
  install)
    test -s backup.sqlite3
    test "$(cat previous-release.txt)" = "$previous"
    sha256sum -c backup.sha256
    GROOVE_SITE="$site" bash ops/install-device.sh
    systemctl --user is-active groove-{web,listener,publish}.service
    curl -fsS http://127.0.0.1:8125/api/live | python3 -c 'import json,sys; assert json.load(sys.stdin).get("demo") is False'
    echo "GROVVE services verified. Previous release and backup remain in the staging directory."
    ;;
  *) echo "Usage: update-device.sh backup|install" >&2; exit 2 ;;
esac

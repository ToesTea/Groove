#!/usr/bin/env bash
# Run as the normal Pi login user from a release containing the local dashboard build.
set -euo pipefail
umask 077
app="$HOME/.local/share/groove"
conf="$HOME/.config/groove"
units="$HOME/.config/systemd/user"
site="${GROOVE_SITE:-https://grovve.netlify.app}"
zone=$(timedatectl show -p Timezone --value)
test "$(id -u)" -ne 0
test -f frontend/dist/index.html
test -f agent/publish.py
[[ "$site" =~ ^https://[a-zA-Z0-9.-]+$ ]]
[[ "$zone" =~ ^[a-zA-Z0-9_/+-]+$ ]]
loginctl enable-linger "$(whoami)" --no-ask-password
mkdir -p "$app/state" "$app/db" "$conf" "$units"
chmod 700 "$app" "$conf"
python3 ops/pair.py
py="$app/venv/bin/python"
test -x "$py" || python3 -m venv "$app/venv"
"$py" -m pip install -q --only-binary=:all: --index-url https://pypi.org/simple \
    -r agent/fingerprint-requirements.txt -r backend/requirements.txt
bash ops/pi-audio.sh
if test -f "$app/db/groove.sqlite3"; then
    (cd "$app/current" && GROOVE_DATA="$app/db" "$py" -m backend.db)
fi
release=$(mktemp -d "$app/release-XXXXXXXX")
mkdir -p "$release/frontend"
cp -R backend agent migrations alembic.ini "$release/"
cp -R frontend/dist "$release/frontend/"
cd "$release"
GROOVE_DATA="$app/db" "$py" - <<'PY'
from pathlib import Path
import secrets
from argon2 import PasswordHasher
from backend.db import migrate, Session, get, put
from backend.schema import Config

conf = Path.home() / ".config/groove"
owner = conf / "admin-password"
web, listener = conf / "web.env", conf / "listener.env"
if not web.exists() and not listener.exists():
    device = secrets.token_urlsafe(48)
    if not owner.exists():
        owner.write_text(secrets.token_urlsafe(24)+"\n")
    hashed = PasswordHasher().hash(owner.read_text().strip())
    web.write_text("DEVICE_TOKEN="+device+"\nADMIN_HASH="+hashed+"\n")
    listener.write_text("DEVICE_TOKEN="+device+"\nGROOVE_PROVIDER=shazamio\n")
assert web.exists() and listener.exists()
migrate()
with Session.begin() as db:
    if get(db, "config", None) is None:
        put(db, "config", Config(mic=True,recognize=True,budget=4000,unit_cost=0,
                                  interval=65,threshold=-48).model_dump())
PY
ln -s "$release" "$app/next-$$"
mv -Tf "$app/next-$$" "$app/current"
unit() {
    local service="$1" env="$2" command="$3"
    cat > "$units/groove-$service.service" <<EOF
[Unit]
Description=GROOVE $service
After=network.target

[Service]
Type=simple
WorkingDirectory=$app/current
EnvironmentFile=$conf/$env.env
Environment=GROOVE_SITE=$site
Environment=GROOVE_DATA=$app/db
Environment=GROOVE_STATE=$app/state
Environment=GROOVE_TZ=$zone
Environment=GROOVE_ORIGIN=http://127.0.0.1:8125
Environment=GROOVE_URL=http://127.0.0.1:8125
Environment=GROOVE_DEMO=0
Environment=MUSICBRAINZ_CONTACT=https://github.com/ToesTea/Groove
Environment=LD_LIBRARY_PATH=$app/lib/usr/lib/aarch64-linux-gnu
Environment=OPENBLAS_NUM_THREADS=1
Environment=PYTHONUNBUFFERED=1
ExecStart=$py -m $command
Restart=always
RestartSec=8
NoNewPrivileges=true
UMask=0077

[Install]
WantedBy=default.target
EOF
}
unit web web 'uvicorn backend.main:app --host 127.0.0.1 --port 8125 --no-access-log'
unit listener listener agent.main
unit publish publisher agent.publish
systemctl --user daemon-reload
systemctl --user enable groove-{web,listener,publish}.service
systemctl --user restart groove-web
for i in {1..20}; do
    if curl -sf http://127.0.0.1:8125/api/live >/dev/null; then break; fi
    sleep 1
done
curl -fsS http://127.0.0.1:8125/api/live >/dev/null
systemctl --user restart groove-listener groove-publish
systemctl --user is-active groove-{web,listener,publish}
echo "GROOVE installed"

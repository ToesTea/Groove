#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if (( EUID != 0 )); then echo 'Use sudo bash ops/install-pi.sh'; exit 1; fi
bash ops/inspect-pi.sh
python3 -c 'import sys; assert sys.version_info >= (3,11), "Python 3.11+ required"'
if [[ ! -s /etc/groove/agent.env && ! -s .env.pi ]]; then echo 'Missing .env.pi'; exit 1; fi
config=/etc/groove/agent.env
if [[ ! -s $config ]]; then config=.env.pi; fi
case ${1:-} in
 --pc)
  grep -Fxq 'GROOVE_URL=http://127.0.0.1:8000' "$config" || { echo 'PC mode needs the loopback configuration.'; exit 1; }
  ;;
 '')
  grep -Eq '^GROOVE_URL=https://[^/]+$' "$config" || { echo 'Set an HTTPS backend in .env.pi or use --pc for a local SSH connection.'; exit 1; }
  ;;
 *) echo 'Usage: sudo bash ops/install-pi.sh [--pc]'; exit 1 ;;
esac
grep -Eq '^DEVICE_TOKEN=[[:alnum:]_-]{32,}$' "$config" || { echo 'Missing device credential.'; exit 1; }
if [[ -e /opt/groove || -e /etc/systemd/system/groove.service ]]; then echo 'Installation already exists. Follow the upgrade guide.'; exit 1; fi
echo 'This will install packages and enable GROOVE alongside existing network services.'
read -rp 'After preflight, Teleporter and off-device backup, type INSTALL to continue: ' choice
[[ $choice == INSTALL ]] || exit 1
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends python3-venv python3-numpy python3-psutil libportaudio2 alsa-utils libffi-dev
if ! id groove >/dev/null 2>&1; then useradd --system --home-dir /var/lib/groove --shell /usr/sbin/nologin groove; fi
install -d -m 0755 /opt/groove/agent
install -m 0644 agent/*.py agent/requirements.txt /opt/groove/agent/
install -d -m 0700 /etc/groove
if [[ ! -s /etc/groove/agent.env ]]; then install -m 0600 .env.pi /etc/groove/agent.env; fi
python3 -m venv --system-site-packages /opt/groove/venv
/opt/groove/venv/bin/python -m pip install -r /opt/groove/agent/requirements.txt
install -m 0644 ops/groove.service /etc/systemd/system/groove.service
systemctl daemon-reload
systemctl enable --now groove.service
systemctl --no-pager status groove.service

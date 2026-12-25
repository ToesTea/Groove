# GROOVE on Netlify and Raspberry Pi OS

Netlify serves the public React build, a small Function at `/api/*` and a site-wide Blobs store. The Pi runs SQLite, FastAPI, the local admin build, the microphone agent and an outbound publisher. No router forwarding is needed. The public site polls every eight seconds while visible. A stale playing state expires after 95 seconds. The private dashboard uses WebSockets.

## Deployment

1. Use 64-bit Raspberry Pi OS with Python 3.11+, venv, ALSA and a working user systemd session. The account needs microphone access and permission to enable lingering. Only install when you want the mic, Shazam fingerprint recognition and publication enabled.
2. On the build machine run `npm --prefix frontend ci` and `npm --prefix frontend run build` without VITE_NETLIFY. Copy agent, backend, migrations, alembic.ini, frontend/dist and ops to a clean directory on the Pi. Exclude all credentials, databases, recordings and development environments.
3. On the Pi run `GROOVE_SITE=https://your-site.netlify.app bash ops/install-device.sh` from that directory as the normal login user. The live installation uses the script's default origin. This generates separate credentials in `~/.config/groove`. It prints only the random publisher token's SHA-256 verifier. Installations use Europe/Vienna or the system timezone set on the Pi.
4. Set `GROOVE_VERIFIER` for Netlify Functions to your verifier if deploying a new device. The included fallback verifier pairs this installation. Never enter the actual publish token on Netlify or in Git. Attach the repository's main branch to the Netlify site with the root netlify.toml. The frontend build base, command, publish path and Functions directory are in that file. New sites should replace the fallback verifier before publishing.
5. Check `/api/live` for a fresh idle or playing response. The Pi automatically retries failed updates. Public records, cover uploads and up to 5,000 recent visible plays sync when the library revision changes and once a minute while playing. Public statistics use this history window. The Pi keeps the full history. The visualizer is local only. Disabling publication hides new plays and live status, while previously published history stays accessible.

## Owner access

From the PC, keep an SSH session open with `ssh -N -L 127.0.0.1:8125:127.0.0.1:8125 USER@PI`. Open http://127.0.0.1:8125/#/admin and get the generated password privately with `cat ~/.config/groove/admin-password` in a Pi shell. Save it in your password manager. The server uses an Argon2id hash. No admin login is exposed by the Netlify function.

On the Pi use `systemctl --user status groove-{listener,web,publish}` to check services. To stop listening immediately run `systemctl --user stop groove-listener` or mute the mic. Use the dashboard to persistently switch capture off. Logs are available via `journalctl --user -u groove-listener -u groove-publish`. Database and backups live under `~/.local/share/groove/db`.

ShazamIO 0.9.0 computes fingerprints in RAM and sends signatures to Shazam. This unofficial service can change or stop working. It has no AudD fallback. The installer uses a 65-second recheck and a 4,000 request monthly local cap. A matched pressing supplies track duration and side data. For missing durations the publisher asks MusicBrainz for the public title, artist and album. It uses an unambiguous match as an estimate. Without a match only elapsed time is shown. Netlify deployments, traffic and compute consume plan credits. Monitor the team's usage.

## Verification

Run `node --test frontend/netlify/test.mjs`, `python -m pytest` and `npm --prefix frontend test` with the dependencies installed. The fingerprint test uses generated noise with the network method mocked. It requires agent/fingerprint-requirements.txt. Public deployment does not seed any plays.

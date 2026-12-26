# GROOVE on Netlify and Raspberry Pi OS

Netlify serves the public React build, a small Function at `/api/*` and a site-wide Blobs store. The Pi runs SQLite, FastAPI, the local admin build, the microphone agent and an outbound publisher. No router forwarding is needed. The public site polls every six seconds while visible. A stale playing state expires after 95 seconds. The private dashboard uses WebSockets.

## Deployment

1. Use 64-bit Raspberry Pi OS with Python 3.11+, venv, ALSA and a working user systemd session. The account needs microphone access and permission to enable lingering. Only install when you want the mic, Shazam fingerprint recognition and publication enabled.
2. On the build machine run `npm --prefix frontend ci` and `npm --prefix frontend run build` without VITE_NETLIFY. Copy agent, backend, migrations, alembic.ini, frontend/dist and ops to a clean directory on the Pi. Exclude all credentials, databases, recordings and development environments.
3. On the Pi run `GROOVE_SITE=https://your-site.netlify.app bash ops/install-device.sh` from that directory as the normal login user. The live installation uses the script's default origin. This generates separate credentials in `~/.config/groove`. It prints only the random publisher token's SHA-256 verifier. Installations use Europe/Vienna or the system timezone set on the Pi.
4. Set `GROOVE_VERIFIER` for Netlify Functions to your verifier if deploying a new device. The included fallback verifier pairs this installation. Never enter the actual publish token on Netlify or in Git. Attach the repository's main branch to the Netlify site with the root netlify.toml. The frontend build base, command, publish path and Functions directory are in that file. New sites should replace the fallback verifier before publishing.
5. Check `/api/live` for a fresh idle or playing response. The Pi automatically retries failed updates. Public records, cover uploads and up to 5,000 recent visible plays sync when the library revision changes and once a minute while playing. Public statistics use this history window. The Pi keeps the full history. The visualizer is local only. Disabling publication hides new plays and live status, while previously published history stays accessible.

## Owner access

From the PC, keep an SSH session open with `ssh -N -L 127.0.0.1:8125:127.0.0.1:8125 USER@PI`. Open http://127.0.0.1:8125/#/admin and get the generated password privately with `cat ~/.config/groove/admin-password` in a Pi shell. Save it in your password manager. The server uses an Argon2id hash. No admin login is exposed by the Netlify function.

On the Pi use `systemctl --user status groove-{listener,web,publish}` to check services. To stop listening immediately run `systemctl --user stop groove-listener` or mute the mic. Use the dashboard to persistently switch capture off. Logs are available via `journalctl --user -u groove-listener -u groove-publish`. Database and backups live under `~/.local/share/groove/db`.

ShazamIO 0.9.0 computes fingerprints in RAM and sends signatures to Shazam. This unofficial service can change or stop working. It has no AudD fallback. The installer uses a 65-second recheck and a 4,000 request monthly local cap. The backend caches digital album tracks and durations. Without a verified pressing, track number and Up Next refer to digital album order. Side, RPM, flip and physical predictions require a matching owner record. See the Phase 04.5 checks below. Netlify deployments, traffic and compute consume plan credits. Monitor the team's usage.

## Verification

Run `node --test frontend/netlify/test.mjs`, `python -m pytest` and `npm --prefix frontend test` with the dependencies installed. The fingerprint test uses generated noise with the network method mocked. It requires agent/fingerprint-requirements.txt. Public deployment does not seed any plays.

## Phase 04.5 checks and update

### Verify before installing

From the repository root in PowerShell, print line-ending independent fingerprints.

```powershell
$files = 'backend/main.py','backend/albums.py','backend/metadata_cache.py','backend/playback.py','backend/providers.py','backend/schema.py','agent/recognize.py','agent/shazam.py','agent/main.py','agent/publish.py','migrations/versions/0003.py'
foreach ($file in $files) {
  $bytes = [Text.Encoding]::UTF8.GetBytes(([IO.File]::ReadAllText((Resolve-Path $file).Path)).Replace("`r`n","`n"))
  [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($bytes)).Replace('-','').ToLower() + "  $file"
}
```

Run the following on the Pi as the service user. Compare the process working directories with the current symlink and compare the hashes with the PC. A missing file indicates an older or incomplete copy. A matching file alone cannot prove that a process reloaded it. Check the start times too. These checks do not print environment values or open SQLite.

```bash
readlink -f ~/.local/share/groove/current
for service in groove-web groove-listener groove-publish; do
  systemctl --user show "$service" -p Id -p ActiveState -p ExecMainStartTimestamp -p MainPID
  pid=$(systemctl --user show "$service" -p MainPID --value)
  [ "$pid" -gt 0 ] || continue
  readlink -f "/proc/$pid/cwd"
  (cd "/proc/$pid/cwd" || exit
   case "$service" in
     groove-web) files="backend/main.py backend/albums.py backend/metadata_cache.py backend/playback.py backend/providers.py backend/schema.py migrations/versions/0003.py";;
     groove-listener) files="agent/recognize.py agent/shazam.py agent/main.py";;
     groove-publish) files="agent/publish.py";;
   esac
   for f in $files; do
     if [ -f "$f" ]; then printf '%s  %s\n' "$(sed 's/\r$//' "$f" | sha256sum | cut -d' ' -f1)" "$f"; else echo "missing $f"; fi
   done)
done
```

During normal public playback compare the two API responses with the browser's Network panel. Change the site if using a different deployment. Allow a publishing and polling interval. The local dashboard uses /api/ws and the hosted frontend polls /api/live.

```bash
for origin in http://127.0.0.1:8125 https://grovve.netlify.app; do
  echo "$origin"
  curl -fsS --max-time 10 "$origin/api/live" | python3 -c 'import json,sys; d=json.load(sys.stdin); print({k:d.get(k) for k in "state revision artist album title duration position position_known index count next record_id side rpm flip".split()})'
done
```

Missing locally means the backend, source or cache needs investigation. A newer local revision only points to publication or transport. Matching populated responses with blank labels point to the deployed frontend or browser cache.

### Upgrade

Use deployment steps 2 and 3 above with a verified off-device backup and the existing paired site. Include untracked source files, especially backend/albums.py, backend/metadata_cache.py and both migrations 0002 and 0003. A checkout of the last commit alone omits local work. The installer builds a separate release, runs migrations and restarts the user services. Use a single web worker. Rerun the checks above. No public layout change is required. Deploy the existing public frontend normally if it is behind Phase 04.

Under Records, import or enter the pressing and verify the sleeve, speed, size and side breaks. Save it, then use Preferred pressing in owner settings if more than one matches. This preference persists until changed. A digital next title is a catalogue suggestion and can differ from the physical sequence.

### Private diagnostics

The web process accepts GROOVE_METADATA_DEBUG=1 for title-level journal entries. Enable only while diagnosing. A service restart interrupts live playback. On the Pi run the following after deployment when convenient.

```bash
systemctl --user set-environment GROOVE_METADATA_DEBUG=1
systemctl --user restart groove-web
journalctl --user -u groove-web --since "10 minutes ago" --no-pager | grep metadata | tail -40
```

Repeat the journal command after recognition. Disable afterwards.

```bash
systemctl --user unset-environment GROOVE_METADATA_DEBUG
systemctl --user restart groove-web
```

Recognition entries show supplied fields, provider, match and cache status. Attempt, provider_error, ambiguous_release, no_unique_track_or_release, missing_lengths, database_error and snapshot distinguish catalogue, storage and delivery issues. Keep listening history private. Never share credentials, raw environment dumps or audio. The metadata worker uses public confirmed plays only. Set GROOVE_ITUNES=0 in the web service environment to disable external Apple catalogue lookups. MusicBrainz requires MUSICBRAINZ_CONTACT. No new paid service is needed.

## Optional Spotify links

See [Spotify setup](spotify.md) for catalog lookup and opt-in playback on your own Spotify account.

## First-track recognition diagnostics

After deploying the listener and web changes, inspect the listener while starting a side during normal listening:

```bash
journalctl --user -u groove-listener.service --since "10 minutes ago" --no-pager | grep -E 'recognition_(rearmed|attempt|result)|provider_error'
```

A rearmed event means a known side boundary or a sustained gap in musical evidence shortened the next-check schedule; an attempt means the music gate opened, consent and budget checks passed, and the provider was invoked. Match/miss events distinguish provider results from a gate that never opens, and provider errors distinguish network failure. The listener does not log audio, signatures, track names or tokens in these events. Fresh ShazamIO windows require 12 seconds of acquired samples (AudD 8 seconds); the minimum request interval, throttle and retry limits still apply. Quiet or spectrally unusual music may still fail the existing detector, so check the owner dashboard's input level and recognition configuration if there is no attempt. Do not copy raw audio, secrets or unrelated journal entries.

## Optional speaker-side recognition

When the ShazamIO microphone is next to the speakers, the owner can enable **Speaker-side recognition** in the local admin Device panel. The default is off. Enable microphone capture first, use the approximate private dBFS input level to observe ordinary conversation in the room and then the record at the usual volume, and choose a louder threshold between those readings (for example, speech at −35 dBFS and music at −19 dBFS could start with −25 dBFS). The meter is quantized and caps at −70 and −10 dBFS; dBFS is relative to the mic's recording gain, not an absolute sound-pressure measurement. If the readings overlap, a volume-only rule cannot reliably distinguish music from speech.

The `loud_threshold` setting is nullable (disabled by default) and accepts integer values from −60 to −3 dBFS. The normal input threshold also applies. For ShazamIO only, a complete 12-second window with at least 75% of its quarter-second blocks above the effective threshold, including the latest block, qualifies for a recognition attempt even when the tonal detector would reject it. Ordinary tonal-qualified music is unchanged. The setting does not enable capture or recognition consent by itself, and changes discard the buffered sample and cancel pending recognition. Loud speech, machinery and some runout sounds can qualify, but all normal recheck, retry, request-gap, cooldown, budget and no-overlap limits still apply. The actual provider may return no match. The AudD raw-sample path never uses this override. The setting is private and is sent only to the authenticated listener. The new journal `recognition_attempt` event includes `trigger: level` or `trigger: music` for diagnostics, with no audio or signature data.

**Strict speaker recognition** is a separate optional gate in Device settings for both providers. Play phone audio at the usual volume with the record stopped, observe the highest approximate input levels, then play vinyl at normal listening volume. Choose a speaker threshold between them, above the phone and below the quieter vinyl passages. If the measured ranges overlap, volume cannot reliably separate them. Switch on **Ignore music below the speaker level**, set the threshold and save. The default is off; enabling proposes the existing loud-input threshold or -25 dBFS, not a measured calibration. A full window must have at least 75% of its blocks above the higher of the normal and strict thresholds, including the latest block, before any provider request. The tonal gate still applies unless the separate ShazamIO loud-input override also qualifies. Brief dips preserve the current match without accepting results while the window is ineligible; about four seconds of predominantly below-threshold input ends it, cancels/discards pending recognition and clears buffered audio. New recognition requires fresh evidence and remains subject to existing request limits. Changing the effective strict threshold invalidates previous matches in flight; a listener that has not acknowledged the current gate cannot create new listening history. Journal attempts show `trigger: strict`. No settings enable capture or recognition consent, and no existing history is removed. Very quiet vinyl passages may be missed; a loud phone or other loud source can still qualify.

## Repeatable Windows deployment

For the existing paired Raspberry Pi installation, from the project root run:

```powershell
.\ops\deploy-device.ps1
```

The default SSH target is `groove@toastpi` on port 22. The script builds the local dashboard, writes an allowlisted archive under ignored `dist/`, asks for deployment confirmation, uses the existing verified SSH host key, creates a private Pi staging directory, copies a consistent SQLite backup back to ignored `backups/` and verifies its SHA-256, preserves the existing Netlify site and credentials, runs the normal installer, and checks all three services and the real local API. The staging directory and off-device backup are retained for recovery; keep that backup private. No automatic rollback is attempted after a migration or install failure.

Use `-Push` to additionally review tracked/new source changes and explicitly confirm staging, committing, and pushing `origin/main` after the Pi passes verification. Netlify builds automatically only if connected to that branch; check its deploy dashboard. New source outside the known deploy scripts and collection test can be explicitly listed via `-Include @('path/to/source.py')`. Local archives, backups and secrets must never be committed. Use `-BuildOnly` to build/package without SSH, Git changes or deployment. Use `-InstallDependencies` when you need to run `npm ci`; a missing dependency directory also triggers installation. For a different existing Pi use `-Target user@host -Port 22`.

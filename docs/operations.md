# Operations and recovery

## Health checks

On the VM use `docker compose ps`, `docker compose logs --tail 80 app edge` and `docker compose exec app python -m backend.db` for service state, logs and an on-demand snapshot. Avoid posting logs or environment files publicly. On the Pi use `sudo systemctl status groove`, `sudo journalctl -u groove --since '15 minutes ago'` and `arecord -l`. No sound needs to be played back for diagnostics.

| Symptom | Check |
| --- | --- |
| Demo will not load | Use the exact loopback address and port in the README. Check that the frontend build finished. A static file server alone cannot serve the API. |
| Invalid host or denied origin | Match the hostname, protocol and port exactly. Use a fresh terminal after demo mode. Production requires HTTPS and the same configured domain in Caddy and GROOVE_ORIGIN. |
| Public site offline | Verify DNS, VM firewall, certificates, container health, disk space and the private library volume. The Pi can be powered off without taking the server down. |
| Pi offline | Check the service, outbound HTTPS, system clock and matching device tokens. A failed check-in closes the microphone. A 401 usually indicates mismatched tokens. |
| No microphone | Check USB power, ALSA devices and the service user's audio group. PortAudio may require a service restart after hot plugging. Recheck the device selector after device reordering. |
| Input meter moves but no match | Check microphone and upload permissions separately. Verify key presence and remaining budget. Try eight seconds of uninterrupted music. Move the mic closer or lower the threshold slightly. A USB speakerphone's noise cancellation may suppress music. |
| Too many calls | Increase the recheck interval, tighten the threshold and lower the monthly cap. Set the cap to zero to stop new paid requests. Counters survive restarts under /var/lib/groove. |
| Unknown or wrong side | Match artist and title spelling, choose the correct edition and enter complete side timings. A missing duration prevents a dependable flip estimate. Different masters may have different offsets. |
| Timing drift | Compare provider timecodes with the physical pressing. Recognition latency is added to the reported offset. Sample alignment and platter speed can still introduce several seconds of error. |
| Provider unavailable | Check remaining allowance, network, token and the owner log. Misses back off. The failed request may still count. Check MusicBrainz contact settings separately. |
| No runout alert | This is experimental. It checks for repeating 20 ms RMS patterns over several turns near a known side end. Silent locked grooves, auto-return and background noise can defeat it. The page must remain open with alerts enabled. |
| Camera or alerts blocked | Use HTTPS, enable permission only on the correct host, and keep the tab open. Enter a barcode manually if the camera cannot decode it. In-page alerts remain available without system notification permission. |
| 429 | Wait for the rate-limit window. Confirm that Caddy is passing the correct client address. Never expose port 8000 to work around this. |
| Slow Pi | Turn off visual telemetry, review temperature and memory, check the power supply and verify the service's single numerical worker thread. Monitor Pi-hole responsiveness. |

## Backups

On live startup and then daily the server creates an integrity-checked SQLite backup in `/data/backups/YYYYMMDD.sqlite3`. It retains 14 daily files. Manually timestamped snapshots are separate. Check disk space, especially with custom artwork. This protects against database mistakes on a functioning disk. For loss of the VM, copy backups to an independent encrypted location regularly. Owner → Download backup produces a single consistent file containing the library, play history, uploaded artwork, settings, private notes and device sequence counters. Save production secrets separately in a password manager.

To validate an exported backup offline place it in a new private directory. Use Python to open it read-only.

```bash
python3 -c "import sqlite3 as s; c=s.connect('file:restore.sqlite3?mode=ro',uri=True); print(c.execute('pragma integrity_check').fetchall(), c.execute('select count(*) from plays').fetchone(), c.execute('select version_num from alembic_version').fetchone())"
```

Expect one integrity result of ok, plausible play counts and the migration revision. Test restoration in a separate directory or isolated VM first. A restored settings row may re-enable recognition when a paired agent connects. Keep the Pi service stopped and omit Last.fm credentials until you have checked the restored data and settings.

## Restore to a new volume

1. Preserve the existing VM and database. Do not copy a live SQLite main file by itself. Use the backup API or online backup command. Never use `docker compose down -v` for an upgrade.
2. On a replacement host unpack the cloud bundle. Restore the secured server environment file and temporarily omit Last.fm credentials. Use the same Compose directory name and a **fresh** volume. Put the checked export beside Compose as `restore.sqlite3`. Temporarily allow only your own management address to connect to the host.
3. Build the image, then use an isolated one-off container to populate the new volume. The exclusive create mode refuses to overwrite an existing database.

```bash
docker compose build app
docker compose run --rm --no-deps -T app python -c "import shutil,sys; f=open('/data/groove.sqlite3','xb'); shutil.copyfileobj(sys.stdin.buffer,f); f.close()" < restore.sqlite3
docker compose up -d --wait
```

4. Verify the app health, login, private data, artwork and settings before switching public DNS. Check HTTPS after the domain points to the VM. Point traffic back to the original host if validation fails. Re-enable the Pi and optional integrations only after approval. Keep the previous backup for rollback.
5. For a local restore create a fresh directory, copy the checked export there as `groove.sqlite3` and set `GROOVE_DATA` to that directory before starting the normal local server. Never mix old WAL or SHM files into a restored directory.

## Updates and credentials

- Keep server code and migration files together. Make a backup, verify a staging restore and run `bash ops/deploy.sh` with the updated cloud bundle. Alembic upgrades run on app startup. Roll back using the saved code and a fresh restored volume. The initial downgrade drops tables.
- Before a Pi upgrade preserve `/etc/groove/agent.env`, the existing unit and `/opt/groove`. Stage new files in a separate directory, test the Python environment, then stop only GROOVE, switch code and restart it. Reload systemd if the unit changes. Keep `/var/lib/groove` to retain the request limit. Pi-hole needs no changes.
- Rotate credentials by generating fresh files in an empty private working directory with the project available on the Python path. Preserve the chosen domain, time zone and optional provider settings. Replace server and Pi credentials as a pair, recreate the app container, then restart the Pi service. All old browser sessions disappear on app restart.
- Do not use the cloud app as a management tunnel. The Pi accepts only a fixed set of recognition settings from authenticated HTTPS responses. Future GPIO, NFC or optical sensing should be local adapters with explicit metadata fields and tests. No port forwarding is needed.

## Automatically recognized collection entries

The public Collection includes only albums whose complete tracklist has been recognized in the persisted public listening history. This applies to registered pressings and automatically recognized albums; historic public recognition counts across sessions. A recognized album requires no manual registration. They have stable negative collection IDs, separate from registered positive pressing IDs. The artwork, year, genre, play sessions and listening times come from public plays; when compatible cached digital album tracks exist, they are displayed as an album tracklist, otherwise only recognized tracks are listed. No speed, side, size or other physical pressing details are invented. The owner-only Records editor remains a physical pressing inventory.

Case and equivalent title spellings are normalized; albums by different artists remain separate. A later saved pressing replaces the automatic entry for the same album. Public history retains the original physical `record_id` (if any), and the separate `collection_id` is used for collection and coverage statistics. When more than one saved pressing of an album exists, unmatched plays are not assigned to a specific one. Private or predicted playback never creates a public collection entry. Automatic entries are derived from history rather than a second inventory; all distinct catalogue tracks must be recognized: hiding or deleting all corresponding public plays removes the entry. No schema migration is required. After a backend and public frontend update, the publisher includes the new entries on its next library sync.

Owner → Collection lists both registered and automatically recognized albums. Remove hides the selected entry from the public collection and its coverage statistics, without touching saved play history or the pressing inventory. The exclusion persists through restarts and subsequent plays; Restore reverses it. Hidden entries are still visible to the owner in this tab. The public history still records public listening. Collection detail song titles link directly to Spotify when a verified track ID is currently cached; otherwise they open a Spotify search for the song and artist. Spotify IDs are not saved to the physical pressing or listening history.

The owner Collection tab displays recognized-track progress and pending/unknown tracklists. A registered pressing supplies its verified tracklist; otherwise GROVVE uses a complete digital catalogue or agreeing physical catalogue sequences. A fully matched transient Spotify tracklist can establish completion using a digest of local public recognized titles (not stored Spotify tracks). An unknown or ambiguous complete tracklist never qualifies based on a single song or a partial list. The completion rule means each song must be recognized at least once; it is not proof of end-to-end playback of every recording. Private or predicted recognitions never count.

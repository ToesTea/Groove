# Public service and costs

## Hosting choice

GROOVE runs the Vite build, FastAPI, SQLite and WebSocket endpoint on one persistent Linux VM behind Caddy. Only the VM accepts public traffic. The Pi initiates outbound HTTPS sessions. When the Pi loses power the cloud serves the library, play log and offline status.

| Approach | Operational tradeoff |
| --- | --- |
| [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/) to the Pi | Outbound tunnel avoids home port forwarding. A home outage also takes down a Pi-hosted origin. |
| Separate static frontend | Static files can sit on a CDN. A live API, persistent storage, cross-origin policy and WebSocket host are still needed. |
| Single public VM with outbound Pi agent | Chosen for same-origin cookies, persistent history and a single service to back up. Avoid sleeping free tiers and ephemeral disks. |

## Budget before publication

- Local demo has no provider calls, subscription or cloud cost. Power and internet are separate.
- A [DigitalOcean Basic example](https://www.digitalocean.com/pricing/droplets) lists 1 GiB at USD 6/month and 2 GiB at USD 12/month. The latter gives more space for the Node build. Check the region, tax, bandwidth, disk and snapshot charges. DNS registration and encrypted off-site backup storage vary by provider. Caddy uses [automatic HTTPS](https://caddyserver.com/docs/automatic-https).
- [AudD](https://audd.io/) advertises the first 300 requests free, then plans starting at USD 5 per month for 1,000 requests. Its [standard API](https://docs.audd.io/) accepts short samples and returns a track offset. Check your account before enabling it. The initial free allowance is not a monthly reset. The local cap defaults to **250 attempts per UTC month** per agent. A four-minute track with one verification can cost two calls. Thirty such tracks daily would exceed this cap after about four days. The dashboard multiplies attempts by a configurable unit cost. It does not read invoices or account for tiers or free credits.
- [ACRCloud](https://docs.acrcloud.com/reference/identification-api) is an alternative with a different signature and match model. GROOVE implements AudD only. [MusicBrainz](https://musicbrainz.org/doc/MusicBrainz_API) provides pressing lookup and barcodes with [rate limits](https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting). Set a valid contact, use the service within its terms and verify each physical edition. Some releases have no sleeve, durations or side markers. [Cover Art Archive](https://musicbrainz.org/doc/Cover_Art_Archive/API) image requests may contact archive.org from the browser. Only publish art you can use. Upload a permitted local copy to avoid remote image requests. [Discogs terms](https://support.discogs.com/hc/en-us/articles/360009334593-API-Terms-of-Use) add data-use constraints. No Discogs token is necessary.
- [Last.fm scrobbling](https://www.last.fm/api/show/track.scrobble) is optional. Obtain an authorized session using [the desktop flow](https://www.last.fm/api/desktopauth). Set the API key, application secret and session key only in the server file. Turning it on can send eligible public plays from the preceding 24 hours. Never share passwords with the app.

## Prepare private credentials and source bundles

Use a fresh trusted local copy of the project for production secrets. An existing local-only environment should remain separate. Use Python in the project virtual environment. On Windows substitute `.venv\\Scripts\\python.exe` for `.venv/bin/python`.

```bash
.venv/bin/python -m ops.configure
.venv/bin/python -m ops.bundle
```

Enter a bare public domain such as `records.example.org`, an IANA time zone such as `Europe/Paris`, your MusicBrainz contact and a unique password. The generator refuses to replace existing files. It writes the Argon2id hash and device token to `.env` and only the origin, device token and an empty AudD field to `.env.pi`. Store both files with restricted access. Never paste them into chat or put them in the bundles. The packer explicitly lists source files. The Pi needs only the Pi bundle and Pi file.

## Publish only after choosing the host and budget

1. Use a patched Linux VM with Docker Engine and Compose v2 or newer. Point the domain A record, and AAAA only for working IPv6, to the VM. Permit TCP 80 and 443 on the **VM**. Restrict its SSH access to your management network or VPN. Keep port 8000 private. No home router rule is required.
2. Transfer the named files to a private VM directory. Substitute your SSH alias for `your-cloud`. SSH commands below assume a POSIX remote shell.

```bash
ssh your-cloud 'umask 077 && mkdir -p ~/groove'
scp dist/groove-cloud.tar.gz .env your-cloud:groove/
ssh your-cloud
cd ~/groove
chmod 600 .env
tar -xzf groove-cloud.tar.gz
bash ops/deploy.sh
docker compose logs --tail 50 app edge
```

The deploy script builds the app, backs up an already running database before upgrade and starts both services. The secret file is excluded from Docker builds. The app runs as an unprivileged user on a read-only root filesystem with SQLite on the `library` volume. Keep the Compose project name and working directory stable. Caddy is the only published service. Forwarded client addresses are trusted inside this isolated Compose network. Do not expose the app container directly or attach untrusted peers. Do not scale beyond one app worker without moving live state, throttling and sessions into shared storage.

3. Visit the domain on cellular data. Confirm a valid certificate, an offline status, and that `/api/admin/status` returns 401 before login. Confirm the login accepts your password at `/#/admin`. Open the site in another browser to confirm that a private note added to a test pressing stays private.
4. Follow [Pi commissioning](pi.md). Test the entire path with your physical record before advertising the URL. No sample data is seeded on the production server.

## Privacy and trust boundaries

The visitor has read-only REST and WebSocket access. There is no microphone or playback control route for visitors. The browser camera is used only when the owner opens the scanner. Decoded barcode text goes to MusicBrainz. Password checks use Argon2id. Owner sessions are random, HttpOnly, SameSite Strict and Secure over HTTPS. Origin checks and a custom mutation header protect state changes. See [OWASP session guidance](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html) and [CSRF guidance](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html).

Only the Pi holds the recognition token. When allowed, AudD receives eight seconds of room sound after a sustained music gate. A conversation may be included. Review the provider's data practices, get consent and physically mute when necessary. GROOVE stores no clips. The cloud sees listening metadata, device diagnostics and optional coarse levels. Private mode stops public live data, visualization and publication of new sessions. It does not stop recognition, erase previous public information or retract previously sent scrobbles. Turn off the microphone for that separate purpose. For backups, troubleshooting and upgrades see [operations](operations.md).

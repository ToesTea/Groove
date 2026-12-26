# Source map
Pi: agent/main.py selects audd by default or shazamio via GROOVE_PROVIDER. Detector windows are 8 and 12 seconds respectively; these are not request intervals. Inspect signal.py for detection and publish.py for outbound publishing.
Backend: backend/main.py handles API integration. playback.py handles identity, state, timing and snapshots. identify uses record metadata on a match; unmatched provider data gets rpm=0 and side="". Treat these as unknown. providers.py includes MusicBrainz and Last.fm functions. db.py handles migration and backup; library.py exposes records and stats.
UI: main.tsx, library.tsx, admin.tsx under frontend/src or the archive's "frontend no node modules/src". Verify the actual checkout before editing. See docs/operations.md and docs/netlify.md.

## Metadata flow after Phase 04.5

- The local Pi installer defaults new listeners to ShazamIO. agent/shazam.py provides offset, album tags, cover and optional IDs, with unknown duration. agent/recognize.py uses AudD and optional Apple Music values. agent/main.py sends the match with the provider in status to /api/pi/update.
- backend/playback.py resolves owner Record pressings independently, then consults backend/metadata_cache.py for recording facts and backend/albums.py for digital album facts. SQLite stores provider recording fields in recording_metadata and album JSON plus shared retry state in album_metadata (migration 0003). The album key is normalized artist and release title. The JSON contains source release IDs, display metadata and ordered tracks with IDs, position and seconds. Owner pressings and the saved preferred record ID remain separate.
- backend/main.py starts metadata_worker at lifespan startup. Public confirmed tracks can trigger a release search and lookup via MusicBrainz, factual iTunes catalogue fallback, then a recording lookup for outstanding gaps. No network request holds a DB transaction. Late responses may populate the relevant cache. Only the same active play and key can receive a direct update. The next worker pass checks for newly available cached data before retrying.
- Playback.snapshot emits side-relative index/count/next for a known pressing and digital album order otherwise. Digital order never triggers prediction or flip timing. Unknown duration is 0, unknown side is empty, unknown RPM is 0 and unknown flip is null. The owner can resolve ambiguities through Records and Preferred pressing.
- GET /api/live and /api/ws use the same snapshot. agent/publish.py forwards the live revision to Netlify. frontend/netlify/public-api.mjs advances time and frontend/src/api.ts delivers polling or socket updates to Player and Progress in frontend/src/main.tsx. See docs/netlify.md for process, version, API and journal checks.

## Phase 04.6 automatic vinyl enrichment

- backend/main.py runs enrich_vinyl independently of the digital worker. It only searches public, recognized plays with a known artist and album, including albums supplied later by digital enrichment. Owner Record matches win. The workers share the existing MusicBrainz throttle. Network waits occur outside transactions. Only the original active play/key can trigger an immediate broadcast.
- backend/vinyl.py checks up to six release IDs per provider per pass, prioritizing the recognized year. MusicBrainz uses the existing contact setting. Discogs uses a server-only personal token, a 1.2 second request interval and rate-limit cooldown. Each provider retries partial results from one minute up to one hour. Completed MusicBrainz results refresh after a day. AlbumMetadata.fields.vinyl_mb stores normalized catalogue evidence and retry state in the existing SQLite JSON column. Discogs candidates stay in process memory for at most five hours. Only the live snapshot carries derived display fields and Discogs attribution links to the publisher. No Discogs data is written to Record, Play history or the digital catalogue.
- Playback.identify and the worker resolve cached evidence by normalized titles, tracklist overlap, recording IDs and ISRC where present. Only explicit sequential side positions on complete A/B or A–D etc. sets qualify. Discogs explicit RPM descriptions take precedence. Its documented bare LP tag denotes 33 1/3 RPM. Physical size or genre alone never implies a speed. Matching candidates vote by agreement per field, without identifying a specific owned pressing. Conflicting layouts retain digital order, labelled separately. The live overlay provides vinyl_confidence, track_position, side_duration, discs, conflicts and order_source when applicable. Owner matches are confirmed, automatic matches estimated, absent fields unknown. Side time uses current remaining seconds plus all later tracks on that side. A compatible unique digital duration can fill an absent physical length. No offset or missing required length means no countdown. Only owner records enable track prediction.
- frontend/src/main.tsx and api.ts use the existing REST, socket and Netlify snapshot path. Deploy the updated public frontend before enabling Discogs so its release links and confidence labels are visible.

### Provider setup and verification

**This application uses Discogs’ API but is not affiliated with, sponsored or endorsed by Discogs. ‘Discogs’ is a trademark of Zink Media, LLC.**

The Pi installer supplies MUSICBRAINZ_CONTACT. For Discogs search generate a personal token at https://www.discogs.com/settings/developers and edit the existing file with nano ~/.config/groove/web.env on the Pi. Preserve other lines. Add DISCOGS_TOKEN= followed by the token on the same line. Add GROOVE_METADATA_DEBUG=1 temporarily for private logs. Keep both out of frontend builds. See https://support.discogs.com/hc/en-us/articles/360009334593-API-Terms-of-Use.

~~~bash
chmod 600 ~/.config/groove/web.env
systemctl --user restart groove-web
systemctl --user is-active groove-{web,listener,publish}
sudo journalctl _SYSTEMD_USER_UNIT=groove-web.service --since "10 minutes ago" --no-pager | grep vinyl_
curl -fsS http://127.0.0.1:8125/api/live | python3 -m json.tool
curl -fsS https://grovve.netlify.app/api/live | python3 -m json.tool
~~~

During normal playback compare the two snapshots after publication. Check vinyl_confidence, side, index, count, rpm, next and flip against the sleeve. A cache hit for another track should reuse candidates. Remove the debug setting and restart groove-web after diagnosis.

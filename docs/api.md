# GROOVE API

The SPA and API share an origin. JSON is the default content type. Open `/api/admin/openapi.json` while signed in for the generated request and response schemas. Mutation requests must include Content-Length. Invalid inputs return 422. Authentication failures return 401, disallowed origins or missing mutation headers return 403, and throttled requests return 429.

## Public reads

| Method and path | Result |
| --- | --- |
| GET /api/live | Snapshot with demo flag, publication state and available controls. Fields for elapsed position, flip estimate, track, session and pressing are present while playing. |
| WS /api/ws | Origin-checked read-only stream. Receives an immediate snapshot, changes, periodic clock anchors and optionally meter frames. Reconnect and request a fresh snapshot after disconnect. |
| GET /api/records | Public pressing list, tracks, counts, time, first and last plays and acquisition order. No prices, dates of purchase, condition, cleaning logs or notes. |
| GET /api/records/{id} | Single pressing. Durations in seconds, epoch timestamps in seconds, RPM 33 represents 33⅓. |
| GET /api/art/{key} | Resized JPEG with image metadata stripped. Public once uploaded. |
| GET /api/history?limit=100&offset=0 | Latest confirmed public plays. Limit 1–5000 per call. |
| GET /api/stats?period=Last%207%20days | Aggregates. Periods are Today, Last 7 days, Last 30 days, This month, This year and All time. For custom dates supply start and end as YYYY-MM-DD inclusive. |

The browser extrapolates position using a monotonic timer. A dash means unavailable. A tilde marks estimated side time. A predicted title shows **Estimated track**. The silent demo uses an illustrative waveform. The real progress display uses timing marks. The optional live visualizer receives 24 coarse FFT bins and an RMS envelope, never waveform samples.

When Spotify catalog lookup is configured, a public playing snapshot can include `spotify_client_id` (public OAuth app ID) and `spotify` (optional unique 22-character `track`, `artist`, `album` and `next` IDs). Fields may be absent until verified or if unavailable or ambiguous. Private/offline/demo snapshots do not expose the new IDs; no Spotify secret or OAuth token is part of the API. See [Spotify setup](spotify.md).

## Pi protocol

Send `Authorization: Bearer <DEVICE_TOKEN>` only to your backend over HTTPS. Never log request bodies or authentication headers. The token grants no owner access.

`POST /api/pi/update` approximately every five seconds and on transitions. A minimal example is

```json
{
  "boot": "2e9c412901964d98b823680c8de80005",
  "seq": 7,
  "state": "playing",
  "status": {"cpu": 8, "level": 0.3, "mic": true, "calls": 1},
  "result": "match",
  "match": {"artist": "Kaito Mori", "album": "Solar Drift", "title": "Afterglow", "position": 111.2, "duration": 312}
}
```

Use a fresh random boot ID per agent start and strictly increasing sequence numbers. Repeats of a known sequence are ignored. Send a match only when recognized. Additional input states include idle, recognizing, unknown, muted, no_input, unavailable and runout. The response includes microphone selection, threshold, recognition permission and cap, verification interval, visual permission and timing hints. The agent closes the stream on backend failure. A stale heartbeat for over 32 seconds yields offline status. No remote shell or arbitrary command channel is present.

`POST /api/pi/frame` takes exactly 24 normalized numbers in `bands` and a normalized `level`. A frame is forwarded only when the owner enables telemetry and public playback is active. Frames are ephemeral. Rate limits are applied per client address in one process, with separate allowances of 600 Pi and 240 other API requests per minute, 45 socket opens per minute and six owner login attempts per five minutes.

## Owner

Every path below is relative to `/api/admin/`. Send `X-Groove: 1` on all mutations. The login request accepts a JSON password. Successful login sets a 12-hour same-origin cookie. Restarting the process invalidates sessions.

| Method and path | Purpose |
| --- | --- |
| POST login, POST logout | Start or end an owner session. Login is disabled in demo. |
| GET status, PUT config | Inspect the last device report, request counts, recognition log and settings. PUT replaces settings. Start from the full config returned by status. |
| GET records, POST records, PUT records/{id} | Private list, register or update a pressing. Tracks are grouped by side in order. |
| GET search?q=…, GET release/{mbid} | Find and import a MusicBrainz edition. Verify imported side labels, size and RPM before saving. |
| POST art | Multipart field named file. JPEG, PNG or WebP up to 6 MB and 20 megapixels. Returns a public artwork path. |
| GET history?offset=0, PUT history/{id} | Review 50 plays per page including private and predicted entries. Correct completed plays or change visibility. |
| GET maintenance, PUT maintenance | Stylus installations, hour corrections, cleaning interval and estimated usage. |
| GET backup | Consistent SQLite download including private data. |

## Interpretation

A record play is one pressing per listening session. A session closes logically after a gap longer than 12 minutes. Track time starts when detection reaches the server. An already elapsed position is used for synchronization and does not add assumed listening time. A repeating provider match corrects the position. A jump back near the start after sustained play can count as a replay. No numeric confidence score is invented. Evidence is labeled provider, pressing, predicted or manual. Unconfirmed predictions are excluded from public history. End-of-side is calculated only with a matched pressing and known remaining durations.

Graphs assign each play to its start day and hour in the server's configured time zone. The calendar shows up to 364 trailing days and the line chart up to 12 months. The recap covers the year containing the range end. Never-played records use all public history. Platter rotations assume 33⅓ RPM for unmatched material. Stylus estimates include private play time and manual corrections. A turntable sensor could later replace these estimates without changing the public data contract.

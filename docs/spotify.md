# Spotify links and optional playback

GROOVE can resolve the current track, artist, album and next track to Spotify catalog IDs. The Pi performs exact title/artist/album matching, caches matches in memory, and publishes only the IDs and public OAuth client ID. When a track search cannot resolve the album, an independent album search verifies the same album title and artist. Albums are cached across tracks, and matched editions prefer a known release year and full album before Spotify search order. Different same-name artist IDs remain ambiguous unless the track establishes the artist. Uncertain or unavailable matches use ordinary Spotify search links instead. This does not read Spotify audio, alter the waveform, or synchronize the turntable with Spotify.

## One-time setup

1. Sign in at https://developer.spotify.com/dashboard and create a personal Web API app with a Spotify Premium owner account. Copy the client ID and keep the client secret private. For development/personal access, authorize the account(s) that will use click-to-play in the app's user management, if required.
2. In the app settings, register the exact redirect URI `https://grovve.netlify.app/` (or your own site's HTTPS origin with the trailing slash). For the Pi-local web app, also register `http://127.0.0.1:8125/` if you use it; for the PC preview register its actual loopback IP and port. Spotify requires HTTPS except for explicit loopback IPs. The app always returns to the origin root.
3. On the Pi, use a private editor to add these lines to `~/.config/groove/web.env`, preserving existing entries and restrictive permissions:

   ```ini
   SPOTIFY_CLIENT_ID=your_client_id
   SPOTIFY_CLIENT_SECRET=your_client_secret
   SPOTIFY_MARKET=AT
   ```

   Never paste the secret into chat, Git, the frontend, or Netlify. Market is optional (defaults to Austria). No Spotify credentials are needed to browse unconfigured GROOVE or use Spotify search links.
4. After the updated backend and frontend have been deployed using the existing release process, restart only the Pi web service: `systemctl --user restart groove-web.service`. Check local `/api/live` and, after publication, public `/api/live` during a public playing session for a `spotify` object. Never print the environment file. If IDs are absent, matching may be ambiguous, the Spotify application may lack API access, or the provider may be unavailable.

## Usage

- Artist and album names open their direct Spotify pages when matched. Current and next titles open their direct Spotify track pages by default.
- To start a track on your own Spotify device, click the music-note button in the header, consent to the playback permission, and leave Spotify open on an active device. Then click a verified current or next song. Spotify Premium is required for playback control. Other visitors continue to have direct links without signing in; Spotify personal/development access may limit which accounts can authorize playback.
- Ctrl/Cmd-click opens the original direct link even when connected. On touch devices, use the browser's link context menu or disconnect before tapping to open it. Click the music-note button again to disconnect GROOVE from this tab. To revoke the app's authorization at Spotify itself, remove it in your Spotify account's app access settings.
- Personal OAuth access/refresh tokens remain in the browser tab's session storage and are not sent to GROOVE or its publisher. The only permission requested is `user-modify-playback-state`. There is no background play, audio retrieval, device discovery, or automatic account connection.

If Spotify is offline, returns no unique match, or the app is not configured, GROOVE falls back to search links. Its listening log, layout and waveform work independently of Spotify.

## Troubleshooting album links

While a public track is playing, run this on the Pi (prints no secret or token):

```bash
curl -fsS http://127.0.0.1:8125/api/live | python3 -c 'import json,sys; d=json.load(sys.stdin); print({"state":d.get("state"),"album":d.get("album"),"spotify_configured":bool(d.get("spotify_client_id")),"spotify":d.get("spotify")})'
```

If `spotify_configured` is false during public playback, verify the deployed web release and private environment file configuration. If it is true but `spotify.album` is absent, wait for the lookup and check `journalctl --user -u groove-web.service --since "10 minutes ago" --no-pager | grep spotify_catalog_error` for provider status errors. A valid album ID in the local snapshot but not in the public snapshot indicates publication delay or an older deployment; a valid album ID on both with a search link indicates the deployed frontend is stale. Never print the credentials or token.

## Automatic metadata fallback

When song length, album order or a timed side estimate is missing, GROOVE can request the complete tracklist from the already matched Spotify album. This is automatic and requires no hand-entered album data. Track names, artist identity, order, and duration are checked before filling missing display fields. Album-track information and IDs are cached in memory; no audio, preview URL or Spotify token is published. This fallback does not overwrite confirmed owned-record metadata or persist Spotify tracklists in the database.

Physical speed, layout and flip timing still require actual vinyl catalogue evidence (MusicBrainz and/or Discogs). If matching editions disagree, a complete album order and known album year may identify an agreed catalogue reference layout. The UI labels its side, track, next and flip fields as reference values, not the exact physical pressing. If equally supported layouts disagree, the physical fields remain unavailable while known duration and digital album order are preserved. No album-specific rules or manual entries are required. Provider access, network errors, catalog coverage and ambiguous editions can still prevent a complete result.

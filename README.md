# GROOVE

A listening log and live display for a physical record player. Visit [GROOVE](https://grovve.netlify.app/) or see the [Netlify and Pi setup](docs/netlify.md) for deployment, owner access, microphone controls and backups. Visitors can browse the last synced library when the Pi is offline.

```mermaid
flowchart TD
    A[Turntable] --> B[Edifier speakers]
    B -->|Room sound| C[Conference microphone]
    C --> D[Raspberry Pi]
    D -->|Music fingerprints| E[Shazam via ShazamIO]
    E -->|Metadata and offset| D
    D --> G[(SQLite and backups)]
    D -->|Authenticated public metadata| F[Netlify Function]
    F --> K[(Netlify Blobs)]
    F --> H[Public website]
    H --> I[Visitors worldwide]
    D -->|SSH tunnel| J[Private owner dashboard]
```

## Try the interactive demo

![Desktop preview of the silent demonstration](docs/preview.png)

Use Python 3.11 or newer and Node 22.12+ or 24. From PowerShell in this folder run

```powershell
.\ops\local.ps1
```

Visit [the demo](http://127.0.0.1:8118). Use the exact IP in the link. The server checks its hostname and browser origin. If a preview is already running, open the link directly. Stop a foreground server with Ctrl+C.

The demo plays a silent, simulated timeline with original covers, fictional pressings, generated history and illustrative meters. Click the sleeve for side details, the audio-lines icon for the visualizer and the bell for alerts while the page is open. Demo uses a separate database, rejects device updates and disables owner sign-in. No microphone or recognition account is needed. If the local preview was launched in the background by Codex, run `./ops/stop-preview.ps1` before restarting it.

For repeated starts after installation, in PowerShell use

```powershell
$env:GROOVE_DEMO='1'
$env:GROOVE_ORIGIN='http://127.0.0.1:8118'
.\.venv\Scripts\python -m uvicorn backend.main:app --host 127.0.0.1 --port 8118 --no-access-log
```

On Linux or macOS with a recent Python and npm

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm --prefix frontend ci
npm --prefix frontend run build
GROOVE_DEMO=1 GROOVE_ORIGIN=http://127.0.0.1:8118 .venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8118 --no-access-log
```

## Start a real local library

Use a fresh terminal. Run `./ops/local.ps1 -Live` on Windows. Leave the domain blank when prompted. On Linux, run `.venv/bin/python -m ops.configure` once and then `.venv/bin/python -m uvicorn backend.main:app --env-file .env --host 127.0.0.1 --port 8000 --no-access-log`. The real database starts empty. Open [Owner](http://127.0.0.1:8000/#/admin) to add records or [Now Playing](http://127.0.0.1:8000) to see standby. The loopback URL is for this computer only.

The optional local device process runs on the same host as the local backend. Put an AudD token in the local `.env.pi` and use `.venv\Scripts\python -m dotenv -f .env.pi run -- python -m agent.main` from an activated virtual environment on Windows. On Linux install PortAudio first. Leave capture off until you are ready. See [the Pi guide](docs/pi.md) for a separate Pi and cloud server.

For a Pi connected to this PC over the home network, follow [the local SSH setup](docs/pi.md#option-1--use-this-windows-pc-without-public-hosting). This mode keeps the backend on the PC and needs no public host.

## Alternative deployment with a standalone cloud server and AudD

1. Read [hardware preflight, Pi-hole and recovery](docs/pi.md) first. No component needs to remove Pi-hole or change your router.
2. Review [hosting, costs, privacy and deployment](docs/deploy.md). Generate server and Pi secrets on a trusted machine. Do not copy the whole local workspace to the internet.
3. Deploy the server and verify it from a phone on cellular data. Then install the outbound agent.
4. Sign in at `/#/admin`. Register the exact pressing by hand or search MusicBrainz. Check the physical sleeve for side breaks, times, speed and size. Select the preferred pressing when you own duplicates.
5. Turn on the microphone alone to check the meter. When ready, enable AudD separately. Mute or unplug the microphone when you need immediate privacy.

## Implementation and limits

- **frontend** contains the React, TypeScript and Canvas UI, locally bundled Geist fonts, CSS, barcode scanning and browser tests. Vite builds static files into `frontend/dist`. FastAPI serves those files on the same origin. History and statistics are calculated from plays, with time grouping set by `GROOVE_TZ`.
- **backend** handles owner cookies, scoped Pi authentication, release lookup, listening sessions, alerts, private maintenance records, playback prediction and daily backups. SQLite uses WAL and Alembic. One application worker owns the playback clock and WebSocket subscribers. Run one instance per library.
- **agent** owns the audio stream, a rolling buffer of 12 seconds for ShazamIO or eight seconds for AudD, music gate, FFT, recognition budget, provider adapter and HTTPS check-ins. There is no inbound management port on the Pi.
- **ops** includes preflight, systemd, local setup, secret generation, Caddy and Docker Compose. See [API and data definitions](docs/api.md), [operations, troubleshooting and recovery](docs/operations.md) and [demo asset credits](docs/artwork.md).

Timing, end-of-side, stylus wear, interruptions and runout are estimates. No physical needle or speed sensor is assumed. The music gate reduces false triggers but speech can pass it. AudD receives short clips only with recognition enabled. Raw audio is never sent to GROOVE's cloud API, the browser or a database. New private plays stay private when publication resumes. An owner can explicitly change visibility in the history editor. Existing public history remains available.

The Netlify installation uses ShazamIO with local fingerprinting. An AudD token is needed only for the separate AudD adapter. The local demo runs independently of both installations.

## Verify

```powershell
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\ruff check agent backend migrations ops tests
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend test
docker compose --env-file .env.example config --no-env-resolution --quiet
```

The browser tests launch two temporary loopback servers with isolated databases on ports 8119 and 8120. Windows uses installed Edge. On Linux use `cd frontend` and `npx playwright install --with-deps chromium` first. The Python suite uses synthetic numerical inputs, test clients and mocked provider responses. It never opens a microphone or spends recognition credits.

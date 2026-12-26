import {
  Component,
  lazy,
  Suspense,
  useState,
  useEffect,
  useLayoutEffect,
  useRef,
  type ReactNode,
} from "react";
import { createRoot } from "react-dom/client";
import {
  AudioLines,
  Maximize,
  Minimize,
  Bell,
  BellOff,
  Disc3,
  ListMusic,
  Music2,
  Music,
  Gauge,
  RefreshCw,
  Timer,
  CornerDownRight,
  X,
} from "lucide-react";
import { clock, pad, speed, useLive, useTime, signal, type Live } from "./api";
import { Collection, Details, History, Statistics, Cover } from "./library";
import "@fontsource-variable/geist";
import "@fontsource-variable/geist-mono";
import { LiveWave } from "./waveform";
import {
  playerLayout,
  initialPlayerLayout,
  LEGACY_PLAYER_LAYOUT_KEY,
  layoutFields,
  infoFit,
  PLAYER_LAYOUT_KEY,
  type PlayerLayout,
} from "./player-layout";
import { spotifyHref, spotifyId } from "./spotify";
import { useSpotifyPlayback } from "./spotify-playback";
import "./style.css";
const Admin = lazy(() => import("./admin"));
const states: Record<string, string> = {
  offline: "Pi offline",
  idle: "No music detected",
  muted: "Microphone off",
  recognizing: "Recognizing music",
  flip: "Time to flip",
  finished: "Record finished",
  unknown: "Unknown track",
  unavailable: "Recognition unavailable",
  private: "Private session",
};
const links = ["Now Playing", "Collection", "History", "Statistics"];
const paths = ["", "collection", "history", "statistics"];
const path = () => location.hash.replace(/^#\/?/, "");
class Boundary extends Component<{ children: ReactNode }, { error?: Error }> {
  state: { error?: Error } = {};
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  render() {
    return this.state.error ? (
      <section>
        <h2>{this.state.error.message}</h2>
        <button
          className="btn"
          onClick={() => this.setState({ error: undefined })}
        >
          Try again
        </button>
      </section>
    ) : (
      this.props.children
    );
  }
}
function App() {
  const { live, lost } = useLive();
  const [page, set] = useState(path),
    [full, fs] = useState(false),
    [alerts, toggle] = useState(false),
    [message, notify] = useState("");
  const spotify = useSpotifyPlayback(live?.spotify_client_id, notify);
  const group = page.startsWith("record/") ? "collection" : page;
  const [layout, setLayout] = useState<PlayerLayout>(() => {
    try {
      return initialPlayerLayout(
        localStorage.getItem(PLAYER_LAYOUT_KEY),
        localStorage.getItem(LEGACY_PLAYER_LAYOUT_KEY),
      );
    } catch {
      return "standard";
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(PLAYER_LAYOUT_KEY, layout);
    } catch {
      /* The selected layout still works in this session. */
    }
  }, [layout]);
  const playerScreen = group === "" && !lost && !!live;
  useEffect(() => {
    const go = () => {
        set(path());
        window.scrollTo(0, 0);
      },
      change = () => fs(!!document.fullscreenElement);
    window.addEventListener("hashchange", go);
    document.addEventListener("fullscreenchange", change);
    return () => {
      window.removeEventListener("hashchange", go);
      document.removeEventListener("fullscreenchange", change);
    };
  }, []);
  useEffect(() => {
    document.title = "GROVVE — " + (links[paths.indexOf(group)] || group);
  }, [group]);
  useEffect(() => {
    if (message) {
      const t = setTimeout(() => notify(""), 6000);
      return () => clearTimeout(t);
    }
  }, [message]);
  const previous = useRef<Live | undefined>(undefined);
  useEffect(() => {
    const p = previous.current;
    previous.current = live;
    if (!live || !alerts || !p) return;
    let key = "",
      msg = "";
    if (live.runout && !p.runout) {
      key = "runout";
      msg = "Possible runout groove";
    } else if (
      ["flip", "finished"].includes(live.state) &&
      live.state !== p.state
    ) {
      key = "end";
      msg = states[live.state];
    } else if (live.flip != null && p.flip != null) {
      for (const m of [5, 1])
        if (p.flip > m * 60 && live.flip <= m * 60) {
          key = String(m);
          msg = "Side ends in about " + m + (m === 1 ? " minute" : " minutes");
        }
    }
    if (msg && live.alerts.includes(key)) {
      notify(msg);
      if ("Notification" in window && Notification.permission === "granted") {
        try {
          new Notification("GROVVE", { body: msg });
        } catch {
          /* in-page message remains */
        }
      }
    }
  }, [live, alerts]);
  const screen = () => {
    (document.fullscreenElement
      ? document.exitFullscreen()
      : document.documentElement.requestFullscreen?.()
    )?.catch(() => notify("Fullscreen unavailable"));
  };
  const rev = live?.revision || 0;
  return (
    <div
      className={
        "shell " +
        (live?.mono ? "monoart " : "") +
        (playerScreen ? "player-screen" : "")
      }
    >
      <header>
        <a className="brand" href="#/">
          <img src="/mark.svg" alt="" />
          GROVVE
        </a>
        <nav>
          {links.map((name, i) => (
            <a
              key={i}
              href={"#/" + paths[i]}
              aria-current={group === paths[i] ? "page" : undefined}
            >
              {name}
            </a>
          ))}
        </nav>
        <div className="tools">
          {live?.demo && <span className="demo">Demo</span>}
          {group === "" && (
            <select
              className="player-layout-select"
              aria-label="Player layout"
              title="Player layout"
              value={layout}
              onChange={(e) => setLayout(playerLayout(e.target.value))}
            >
              <option value="full">Full</option>
              <option value="standard">Standard</option>
              <option value="minimal">Minimal</option>
            </select>
          )}
          {group === "" && spotify.available && (
            <button
              type="button"
              aria-label={
                spotify.hasSession
                  ? "Disconnect Spotify playback"
                  : "Connect Spotify playback"
              }
              title={
                spotify.hasSession
                  ? "Disconnect Spotify playback"
                  : "Connect Spotify playback"
              }
              aria-pressed={spotify.hasSession}
              disabled={spotify.busy}
              onClick={() => void spotify.connect()}
            >
              {spotify.hasSession ? <Music /> : <Music2 />}
            </button>
          )}
          {live?.alerts.length ? (
            <button
              aria-label={alerts ? "Disable alerts" : "Enable alerts"}
              title={alerts ? "Disable alerts" : "Enable side alerts"}
              onClick={() => {
                toggle(!alerts);
                notify(
                  alerts
                    ? "Alerts disabled"
                    : "Side alerts enabled while this page is open",
                );
                if (
                  !alerts &&
                  "Notification" in window &&
                  Notification.permission === "default"
                )
                  void Notification.requestPermission();
              }}
            >
              {alerts ? <Bell /> : <BellOff />}
            </button>
          ) : null}
          <button aria-label="Toggle fullscreen" onClick={screen}>
            {full ? <Minimize /> : <Maximize />}
          </button>
        </div>
      </header>
      {message && <output>{message}</output>}
      <Boundary key={page}>
        <Suspense fallback={<p>Loading…</p>}>
          {page === "admin" && import.meta.env.VITE_NETLIFY !== "true" ? (
            <Admin />
          ) : page === "collection" ? (
            <Collection rev={rev} />
          ) : page.startsWith("record/") ? (
            <Details id={Number(page.split("/")[1])} rev={rev} />
          ) : page === "history" ? (
            <History rev={rev} />
          ) : page === "statistics" ? (
            <Statistics rev={rev} />
          ) : lost ? (
            <section>
              <h1>Reconnecting…</h1>
            </section>
          ) : !live ? (
            <p>Connecting…</p>
          ) : page === "visualizer" && live.visual ? (
            <Visualizer d={live} />
          ) : live.state === "playing" ? (
            <Player
              d={live}
              layout={layout}
              playSpotify={spotify.connected ? spotify.play : undefined}
            />
          ) : (
            <Standby d={live} />
          )}
        </Suspense>
      </Boundary>
    </div>
  );
}
function Standby({ d }: { d: Live }) {
  const elapsed = Math.max(0, (useTime(1000) - d.received) / 1000);
  const description: Record<string, string> = {
    idle: "Playback will appear here when the next record is detected.",
    offline: "Waiting for the turntable to reconnect.",
    muted: "Music detection is paused while the microphone is off.",
    recognizing: "Listening for a match to the current track.",
    flip: "Turn the record over to continue listening.",
    finished: "Ready for the next record.",
    unknown: "The current track has not been identified yet.",
    unavailable: "Music identification is currently unavailable.",
    private: "Playback details are hidden during this session.",
  };
  return (
    <main className="standby">
      <div className="standby-record" aria-hidden="true">
        <img src="/vinyl.png" alt="" />
      </div>
      <div className="standby-info">
        <div className="standby-clock">
          <small>Local time</small>
          <time>
            {new Date().toLocaleTimeString([], {
              hour: "2-digit",
              minute: "2-digit",
            })}
          </time>
        </div>
        <div className="standby-message" role="status">
          <h1>{states[d.state] || "Standby"}</h1>
          <p>{description[d.state] || "Waiting for a playback update."}</p>
          {d.runout && <p className="standby-runout">Possible runout groove</p>}
        </div>
        {d.last && d.state !== "private" && (
          <div className="standby-last">
            <div className="standby-thumb" aria-hidden="true">
              <Disc3 />
              {d.last.art && (
                <img
                  key={d.last.art}
                  src={d.last.art}
                  alt=""
                  onError={(e) => {
                    e.currentTarget.hidden = true;
                  }}
                />
              )}
            </div>
            <div className="standby-last-info">
              <small>Last played</small>
              <h2>{d.last.album}</h2>
              <p>
                {clock(d.last.session, true)} session ·{" "}
                {clock(d.last.ago + elapsed, true)} ago
              </p>
            </div>
          </div>
        )}
      </div>
    </main>
  );
}
function Progress({
  d,
  elapsed,
  showRemaining,
}: {
  d: Live;
  elapsed: number;
  showRemaining: boolean;
}) {
  const pos = Math.min(d.duration || Infinity, d.position + elapsed);
  const known = d.position_known !== false;
  return (
    <div
      className="progress"
      role="progressbar"
      aria-label="Estimated playback"
      aria-valuenow={known ? Math.floor(pos) : undefined}
      aria-valuemax={d.duration || undefined}
    >
      <div
        className="wave"
        title={d.demo ? "Demo" : "Recent microphone levels · buffered playback"}
      >
        {d.demo ? (
          <svg
            preserveAspectRatio="none"
            viewBox="0 0 600 60"
            aria-hidden="true"
          >
            {Array.from({ length: 150 }, (_, i) => {
              const h =
                4 +
                Math.pow(
                  Math.abs(
                    Math.sin(i * 0.154) * 0.52 +
                      Math.sin(0.039 * i + 0.75) * 0.45,
                  ),
                  0.8,
                ) *
                  (7 + 20 * Math.abs(Math.sin(i * 63.68)));
              return (
                <path
                  key={i}
                  d={"M" + (2 + i * 4) + " " + (30 - h) + "v" + 2 * h}
                  stroke="white"
                  strokeWidth="2"
                  opacity={!d.demo || i / 150 < pos / d.duration ? 1 : 0.32}
                />
              );
            })}
          </svg>
        ) : (
          <LiveWave wave={d.wave} end={d.wave_end} />
        )}
        <div className="timeRail">
          <span
            style={{
              width:
                known && d.duration ? (100 * pos) / d.duration + "%" : "0%",
            }}
          />
        </div>
      </div>
      <div
        className="times"
        title={
          known
            ? "Estimated playback from recognition offset"
            : "The provider did not return a playback offset"
        }
      >
        <span>
          {known ? `${d.demo ? "" : "≈ "}${clock(pos)}` : "—"}{" "}
          <span className="dim">/ {d.duration ? clock(d.duration) : "—"}</span>
        </span>
        {showRemaining && (
          <span>
            {!known
              ? "Position unknown"
              : d.duration
                ? "−" + clock(Math.ceil(d.duration - pos))
                : "Length unknown"}
          </span>
        )}
      </div>
    </div>
  );
}
function SpotifyLink({
  href,
  children,
  onPlay,
}: {
  href?: string;
  children: ReactNode;
  onPlay?: () => void;
}) {
  return href ? (
    <a
      className="spotify-link"
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      title={
        onPlay
          ? "Play on Spotify (Ctrl/Cmd-click to open link)"
          : "Open on Spotify"
      }
      onClick={
        onPlay
          ? (e) => {
              if (
                e.button === 0 &&
                !e.ctrlKey &&
                !e.metaKey &&
                !e.shiftKey &&
                !e.altKey
              ) {
                e.preventDefault();
                onPlay();
              }
            }
          : undefined
      }
    >
      {children}
    </a>
  ) : (
    <>{children}</>
  );
}
function Player({
  d,
  layout,
  playSpotify,
}: {
  d: Live;
  layout: PlayerLayout;
  playSpotify?: (id: string) => void;
}) {
  const elapsed = Math.max(0, (useTime(250) - d.received) / 1000);
  const href =
    d.record_id && !d.collection_removed
      ? "#/record/" + d.record_id
      : undefined;
  if (d.discogs_expires && Date.now() >= d.discogs_expires * 1000) {
    d = {
      ...d,
      side: "",
      rpm: 0,
      index: d.order_source === "digital" ? d.index : 0,
      count: d.order_source === "digital" ? d.count : 0,
      next: d.order_source === "digital" ? d.next : "",
      order_source: d.order_source === "digital" ? "digital" : "unknown",
      layout_reference: false,
      flip: null,
      discogs_ids: [],
      duration: d.discogs_duration ? 0 : d.duration,
      conflicts: [],
      vinyl_confidence: "unknown",
    };
  }
  const fields = layoutFields(layout);
  const playLink = (id: unknown) =>
    spotifyId(id) && playSpotify ? () => playSpotify(id) : undefined;
  const stage = useRef<HTMLDivElement>(null);
  const info = useRef<HTMLDivElement>(null);
  // Fit long metadata and small/short screens without clipping any selected
  // field. CSS normally fits the viewport without reducing the type further.
  useLayoutEffect(() => {
    const area = stage.current!,
      content = info.current!;
    let active = true;
    let frame = 0;
    const fit = () => {
      if (!active) return;
      content.style.setProperty("--fit", "1");
      const css = getComputedStyle(area);
      let available =
        area.clientHeight -
        parseFloat(css.paddingTop) -
        parseFloat(css.paddingBottom);
      if (
        css.getPropertyValue("--stacked-player").trim() === "1" &&
        fields.artwork
      ) {
        // Reserve room for the cover even if an album or track title is long.
        available -=
          Math.min(available * 0.32, Math.max(48, available * 0.18)) +
          parseFloat(css.rowGap);
      }
      let factor = 1;
      for (let i = 0; i < 3; i++) {
        const measured = content.getBoundingClientRect().height;
        if (measured <= available + 0.5 || available <= 0) break;
        factor *= infoFit(available, measured) * 0.98;
        content.style.setProperty("--fit", String(factor));
      }
    };
    const schedule = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(fit);
    };
    fit();
    const observer = new ResizeObserver(schedule);
    observer.observe(area);
    void document.fonts.ready.then(() => {
      if (active) schedule();
    });
    return () => {
      active = false;
      observer.disconnect();
      cancelAnimationFrame(frame);
    };
  }, [
    layout,
    fields.artwork,
    d.title,
    d.artist,
    d.album,
    d.year,
    d.genre,
    d.next,
    d.estimated,
    d.visual,
    d.duration,
    d.position_known,
  ]);
  const automatic = d.vinyl_confidence === "estimated";
  const metrics = [
    [Disc3, "Side", d.side ? (d.layout_reference ? "~" : "") + d.side : "-"],
    [
      ListMusic,
      d.order_source === "digital" ? "Album track" : "Track",
      d.index ? (
        <>
          {d.layout_reference ? "~" : ""}
          {pad(d.index)} <span className="dim">/ {pad(d.count)}</span>
        </>
      ) : (
        "—"
      ),
    ],
    [
      Gauge,
      "Speed",
      d.rpm ? (
        <>
          {automatic ? "~" : ""}
          {speed(d.rpm)} <em>RPM</em>
        </>
      ) : (
        "—"
      ),
    ],
    [
      RefreshCw,
      d.side && d.flip != null && !d.next && d.side === "B"
        ? "Side ends"
        : "Flip in",
      d.flip != null ? "~" + clock(d.flip - elapsed) : "—",
    ],
    [Timer, "Session", clock(d.session + elapsed, true)],
  ] as const;
  return (
    <main className={"playing layout-" + layout}>
      <div className="stage" ref={stage}>
        {fields.artwork && (
          <a className="sleeve" href={href} aria-label={"Album · " + d.album}>
            <img src="/vinyl.png" className="disc" alt="" />
            <Cover key={d.art} a={d} />
          </a>
        )}
        <div className="info" ref={info} key={d.title + d.artist}>
          {fields.extra && (
            <div className="status">
              <small>
                <span className="eq">
                  {[0, 1, 2, 3, 4].map((n) => (
                    <i key={n} />
                  ))}
                </span>
                {d.estimated ? "Estimated track" : "Now playing"}
              </small>
              {d.visual && (
                <a
                  href="#/visualizer"
                  aria-label="Open visualizer"
                  title="Visualizer"
                >
                  <AudioLines />
                </a>
              )}
            </div>
          )}
          <div>
            <h1
              className={
                d.title.length > 22
                  ? "long"
                  : d.title.length > 12
                    ? "medium"
                    : ""
              }
            >
              <SpotifyLink
                href={spotifyHref(
                  "tracks",
                  d.spotify?.track,
                  d.title,
                  d.artist,
                )}
                onPlay={playLink(d.spotify?.track)}
              >
                {d.title}
              </SpotifyLink>
            </h1>
            <h2>
              <SpotifyLink
                href={spotifyHref("artists", d.spotify?.artist, d.artist)}
              >
                {d.artist}
              </SpotifyLink>
            </h2>
            <div className="metadata">
              <SpotifyLink
                href={spotifyHref(
                  "albums",
                  d.spotify?.album,
                  d.album,
                  d.artist,
                )}
              >
                {d.album || "Unknown album"}
              </SpotifyLink>
              {fields.extra && !!d.year && <span>{d.year}</span>}
              {fields.extra && d.genre && <span>{d.genre}</span>}
            </div>
          </div>
          <Progress d={d} elapsed={elapsed} showRemaining={fields.extra} />
          <div className="next">
            <CornerDownRight />
            <small
              title={
                d.layout_reference
                  ? "Estimated next track; pressing unconfirmed"
                  : undefined
              }
            >
              {d.order_source === "digital" ? "Next on album" : "Up next"}
            </small>
            <span>
              <SpotifyLink
                href={spotifyHref("tracks", d.spotify?.next, d.next, d.artist)}
                onPlay={playLink(d.spotify?.next)}
              >
                {d.next || "—"}
              </SpotifyLink>
            </span>
          </div>
        </div>
      </div>
      {d.discogs_ids?.length ? (
        <a
          className="vinyl-source"
          href={`https://www.discogs.com/release/${d.discogs_ids[0]}`}
          title="Matching release · pressing unconfirmed"
        >
          Data provided by Discogs.
        </a>
      ) : null}
      {fields.footer && (
        <footer>
          {metrics.map(([Icon, label, value]) => (
            <div key={label}>
              <Icon />
              <div>
                <small>{label}</small>
                <strong
                  title={
                    label === "Speed" && d.conflicts?.includes("rpm")
                      ? "Matching releases disagree on playback speed"
                      : d.layout_reference &&
                          ["Side", "Track", "Flip in", "Side ends"].includes(
                            label,
                          )
                        ? "Estimated from matching vinyl releases; pressing unconfirmed"
                        : automatic &&
                            (label === "Side" ||
                              label === "Track" ||
                              label === "Speed")
                          ? "Estimated from matching vinyl releases"
                          : undefined
                  }
                >
                  {value}
                </strong>
              </div>
            </div>
          ))}
        </footer>
      )}
    </main>
  );
}
function Visualizer({ d }: { d: Live }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [mode, set] = useState("Spectrum"),
    [gain, g] = useState(1),
    [smooth, s] = useState(0.8);
  useEffect(() => {
    const c = canvas.current!,
      ctx = c.getContext("2d")!;
    let frame = 0,
      values: number[] = [],
      peaks: number[] = [],
      history: number[] = [];
    function draw() {
      const density = Math.min(2, devicePixelRatio);
      const w = Math.round(c.clientWidth * density),
        h = Math.round(c.clientHeight * density);
      if (c.width !== w || c.height !== h) {
        c.width = w;
        c.height = h;
      } else ctx.clearRect(0, 0, w, h);
      const data = signal.current;
      const input = mode === "VU" ? [data.level] : data.bands;
      ctx.fillStyle = ctx.strokeStyle = "white";
      ctx.lineWidth = 2;
      ctx.beginPath();
      if (mode === "Envelope") {
        history.push(
          smooth * (history.at(-1) || 0) +
            (1 - smooth) * Math.min(1, data.level * gain),
        );
        if (history.length > 300) history.shift();
        history.forEach((v, i) => {
          ctx.fillRect(
            (i * w) / 300,
            (h * (1 - v)) / 2,
            (w / 300) * 0.75,
            v * h,
          );
        });
      } else
        input.forEach((n, i) => {
          const v = (values[i] =
            smooth * (values[i] || 0) +
            (1 - smooth) * Math.min(0.98, n * gain));
          peaks[i] = Math.max(v, (peaks[i] || 0) - 0.004);
          const width = w / input.length;
          if (mode === "VU") {
            for (let j = 0; j < v * 90; j++)
              ctx.fillRect((j * w) / 90, h * 0.3, w / 120, h * 0.4);
            ctx.fillRect(peaks[i] * w, h * 0.25, 2, h * 0.5);
          } else {
            ctx.fillRect(i * width, h * (1 - v), width * 0.77, h * v);
            ctx.fillRect(i * width, h * (1 - peaks[i]), width * 0.77, 3);
          }
        });
      frame = requestAnimationFrame(draw);
    }
    draw();
    return () => cancelAnimationFrame(frame);
  }, [mode, gain, smooth]);
  return (
    <div className="visual">
      <div className="row">
        <small>
          {d.title || states[d.state]} · {mode}
        </small>
        <a href="#/" aria-label="Exit visualizer">
          <X />
        </a>
      </div>
      <canvas ref={canvas} />
      <div className="row">
        <select
          aria-label="Layout"
          value={mode}
          onChange={(e) => set(e.target.value)}
        >
          {["Spectrum", "Envelope", "VU"].map((x) => (
            <option key={x}>{x}</option>
          ))}
        </select>
        <label>
          Smoothing
          <input
            type="range"
            min="0"
            max=".98"
            value={smooth}
            step=".01"
            onChange={(e) => s(+e.target.value)}
          />
        </label>
        <label>
          Sensitivity
          <input
            type="range"
            min=".25"
            max="4"
            step=".05"
            value={gain}
            onChange={(e) => g(+e.target.value)}
          />
        </label>
      </div>
    </div>
  );
}
createRoot(document.getElementById("root")!).render(<App />);

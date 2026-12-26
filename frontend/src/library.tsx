import { useState } from "react";
import { spotifyHref } from "./spotify";
import { ArrowLeft, LayoutGrid, List, Search } from "lucide-react";
import {
  clock,
  day,
  hours,
  pad,
  speed,
  useData,
  type Album,
  type Play,
} from "./api";
export function Cover({
  a,
}: {
  a: { album: string; artist: string; art: string };
}) {
  const [failed, set] = useState(false);
  if (a.art && !failed)
    return (
      <img
        className="art"
        src={a.art}
        alt={a.album}
        onError={() => set(true)}
      />
    );
  return (
    <div className="art fallback">
      <small>{a.artist}</small>
      <img src="/mark.svg" alt="" />
      <b>{a.album || "Untitled"}</b>
    </div>
  );
}
const url = (a: Album) => "#/record/" + a.id;
export function Collection({ rev }: { rev: number }) {
  const data = useData<Album[]>("records", rev);
  const [q, query] = useState(""),
    [sort, order] = useState("Artist"),
    [list, view] = useState(false),
    [filters, set] = useState<Record<string, string>>({});
  if (!data) return <p>Loading collection…</p>;
  const items = data.filter(
    (a) =>
      [a.album, a.artist, a.catalog, a.genre, ...a.tracks.map((t) => t.title)]
        .join(" ")
        .toLowerCase()
        .includes(q.toLowerCase()) &&
      Object.entries(filters).every(
        ([k, v]) => !v || String(a[k as keyof Album]) === v,
      ),
  );
  items.sort((a, b) =>
    sort === "Most played"
      ? b.plays - a.plays
      : sort === "Recently played"
        ? b.last - a.last
        : sort === "Recently added"
          ? a.acquired_rank - b.acquired_rank
          : sort === "Year"
            ? b.year - a.year
            : sort === "Album"
              ? a.album.localeCompare(b.album)
              : a.artist.localeCompare(b.artist),
  );
  return (
    <section>
      <div className="row">
        <h1>Collection</h1>
        <small>{items.length} records</small>
      </div>
      <div className="row controls">
        <label className="search">
          <Search />
          <input
            placeholder="Find records or tracks"
            type="search"
            value={q}
            onChange={(e) => query(e.target.value)}
          />
        </label>
        <select
          aria-label="Sort"
          value={sort}
          onChange={(e) => order(e.target.value)}
        >
          {[
            "Artist",
            "Album",
            "Year",
            "Most played",
            "Recently played",
            "Recently added",
          ].map((x) => (
            <option key={x}>{x}</option>
          ))}
        </select>
        <button
          aria-label="Grid view"
          aria-pressed={!list}
          onClick={() => view(false)}
        >
          <LayoutGrid />
        </button>
        <button
          aria-label="List view"
          aria-pressed={list}
          onClick={() => view(true)}
        >
          <List />
        </button>
      </div>
      <div className="filters">
        {(["artist", "album", "genre", "year", "size", "rpm"] as const).map(
          (f) => (
            <select
              key={f}
              aria-label={f}
              value={filters[f] || ""}
              onChange={(e) => set({ ...filters, [f]: e.target.value })}
            >
              <option value="">
                {f === "rpm" ? "RPM" : f[0].toUpperCase() + f.slice(1)}
              </option>
              {[
                ...new Set(
                  data
                    .map((a) => a[f])
                    .filter(Boolean)
                    .map(String),
                ),
              ]
                .sort()
                .map((v) => (
                  <option key={v} value={v}>
                    {f === "rpm" ? speed(+v) : f === "size" ? v + "″" : v}
                  </option>
                ))}
            </select>
          ),
        )}
        <button
          onClick={() => {
            set({});
            query("");
          }}
        >
          Reset
        </button>
      </div>
      {!items.length && (
        <p>
          {data.length
            ? "No matching records."
            : "No records in the collection yet."}
        </p>
      )}
      <div className={list ? "list" : "grid"}>
        {items.map((a) => (
          <a href={url(a)} key={a.id}>
            <Cover a={a} />
            <div>
              <h3>{a.album}</h3>
              <span className="dim">{a.artist}</span>
            </div>
            {list && <small>{a.plays} plays</small>}
          </a>
        ))}
      </div>
    </section>
  );
}
export function Details({ id, rev }: { id: number; rev: number }) {
  const a = useData<Album>("records/" + id, rev);
  if (!a) return <p>Loading pressing…</p>;
  return (
    <section>
      <a className="inline" href="#/collection">
        <ArrowLeft />
        Collection
      </a>
      <div className="details">
        <Cover a={a} />
        <div>
          <small>
            {a.genre} · {a.date || a.year || "Undated"}
          </small>
          <h1>{a.album}</h1>
          <h2>{a.artist}</h2>
          {a.automatic && (
            <small className="dim">
              Recognized album · pressing not registered
            </small>
          )}
          <dl>
            {Object.entries({
              ...(!a.automatic
                ? {
                    Format: a.size + "″ · " + speed(a.rpm) + " RPM",
                    Label: a.label,
                    Catalog: a.catalog,
                    Pressing: a.country,
                    Color: a.color,
                  }
                : {}),
              Runtime:
                a.tracklist_source !== "heard" &&
                a.tracks.length > 0 &&
                a.tracks.every((t) => t.duration)
                  ? clock(a.tracks.reduce((r, t) => r + t.duration, 0))
                  : "—",
              Plays: a.plays,
              "Time played": clock(a.seconds, true),
              "First played": day(a.first),
              "Last played": day(a.last),
            }).map(([k, v]) => (
              <div key={k}>
                <dt>{k}</dt>
                <dd>{v || "—"}</dd>
              </div>
            ))}
          </dl>
          {[...new Set(a.tracks.map((t) => t.side))].map((s) => (
            <div key={s}>
              <h3>
                {s
                  ? `Side ${s}`
                  : a.tracklist_source === "catalogue"
                    ? "Album tracklist"
                    : "Recognized tracks"}
              </h3>
              {a.tracks
                .filter((t) => t.side === s)
                .map((t, i) => (
                  <div className="track" key={i}>
                    <small>{pad(i + 1)}</small>
                    <span>
                      <a
                        className="spotify-link"
                        href={spotifyHref(
                          "tracks",
                          t.spotify_id,
                          t.title,
                          a.artist,
                        )}
                        target="_blank"
                        rel="noopener noreferrer"
                        title="Open on Spotify"
                      >
                        {t.title}
                      </a>
                    </span>
                    <code>{t.duration ? clock(t.duration) : "—"}</code>
                  </div>
                ))}
            </div>
          ))}
          {a.mbid && (
            <a href={"https://musicbrainz.org/release/" + a.mbid}>
              MusicBrainz ↗
            </a>
          )}
        </div>
      </div>
    </section>
  );
}
export function History({ rev }: { rev: number }) {
  const [limit, more] = useState(100);
  const rows = useData<Play[]>("history?limit=" + limit, rev);
  return (
    <section>
      <h1>History</h1>
      {!rows?.length && (
        <p>{rows ? "No listening sessions yet." : "Loading…"}</p>
      )}
      {rows?.map((p, i) => (
        <div key={p.id}>
          {rows[i - 1]?.day !== p.day && <h2 className="date">{p.day}</h2>}
          {rows[i - 1]?.session !== p.session && (
            <small className="session">
              Session ·{" "}
              {clock(
                rows
                  .filter((x) => x.session === p.session)
                  .reduce((r, x) => r + x.seconds, 0),
              )}{" "}
              shown
            </small>
          )}
          <a
            href={
              p.collection_id === undefined
                ? p.record_id
                  ? "#/record/" + p.record_id
                  : undefined
                : p.collection_id
                  ? "#/record/" + p.collection_id
                  : undefined
            }
            className="event"
          >
            <code>
              {new Date(p.started * 1000).toLocaleTimeString([], {
                hour: "2-digit",
                minute: "2-digit",
              })}
            </code>
            <Cover a={p} />
            <div>
              <b>{p.title}</b>
              <div className="dim">
                {p.artist} · {p.album}
              </div>
            </div>
            <small>
              {p.side ? "Side " + p.side + " / " : ""}
              {p.confidence}
            </small>
            <code>
              {clock(p.seconds)}
              {p.duration
                ? " · " +
                  Math.min(100, Math.round((p.seconds / p.duration) * 100)) +
                  "%"
                : ""}
            </code>
          </a>
        </div>
      ))}
      {rows?.length === limit && limit < 5000 && (
        <button className="btn" onClick={() => more(limit + 100)}>
          Show earlier sessions
        </button>
      )}
    </section>
  );
}
type Pairs = [string, number][];
function Bars({ name, rows }: { name: string; rows: Pairs }) {
  const max = Math.max(1, ...rows.map((x) => x[1]));
  return (
    <div>
      <h3>{name}</h3>
      {rows.map(([x, v]) => (
        <div className="bar" key={x}>
          <div className="row">
            <span>{x}</span>
            <code>{v}</code>
          </div>
          <i style={{ width: (v / max) * 100 + "%" }} />
        </div>
      ))}
    </div>
  );
}
type Stats = {
  seconds: number;
  records: number;
  songs: number;
  albums: number;
  artists: number;
  average: number;
  longest: number;
  streak: number;
  rotation: number;
  coverage: number;
  unplayed: string[];
  top_albums: Pairs;
  top_artists: Pairs;
  top_songs: Pairs;
  genres: Pairs;
  hours: number[];
  weekdays: Pairs;
  months: Pairs;
  days: Pairs;
  year: number;
  annual: number;
};
export function Statistics({ rev }: { rev: number }) {
  const [range, pick] = useState("All time"),
    [start, from] = useState(""),
    [end, to] = useState("");
  const params = new URLSearchParams({
    period: range,
    ...(range === "Custom" && start && end && start <= end
      ? { start, end }
      : {}),
  });
  const d = useData<Stats>("stats?" + params, rev);
  const max = Math.max(1, ...(d?.months.map((x) => x[1]) || []));
  return (
    <section>
      <div className="row">
        <h1>Statistics</h1>
        <select
          aria-label="Date range"
          value={range}
          onChange={(e) => pick(e.target.value)}
        >
          {[
            "Today",
            "Last 7 days",
            "Last 30 days",
            "This month",
            "This year",
            "All time",
            "Custom",
          ].map((x) => (
            <option key={x}>{x}</option>
          ))}
        </select>
      </div>
      {range === "Custom" && (
        <div className="row">
          <label>
            From
            <input
              type="date"
              value={start}
              onChange={(e) => from(e.target.value)}
            />
          </label>
          <label>
            Through
            <input
              type="date"
              value={end}
              onChange={(e) => to(e.target.value)}
            />
          </label>
        </div>
      )}
      {range === "Custom" && (!start || !end || start > end) ? (
        <p>Select a valid range.</p>
      ) : (
        d && (
          <>
            <div className="numbers">
              {Object.entries({
                "Time played": hours(d.seconds),
                "Record plays": d.records,
                "Track plays": d.songs,
                Albums: d.albums,
                Artists: d.artists,
                "Avg. session": clock(d.average),
                "Longest session": clock(d.longest),
                "Best streak": d.streak + " d",
                "Est. rotations": d.rotation.toLocaleString(),
                "Collection heard": d.coverage + "%",
              }).map(([x, v]) => (
                <div key={x}>
                  <small>{x}</small>
                  <h2>{v}</h2>
                </div>
              ))}
            </div>
            <div className="charts">
              <div>
                <h3>Listening by hour</h3>
                <div className="hourly">
                  {d.hours.map((v, i) => (
                    <i
                      key={i}
                      title={pad(i) + ":00 · " + clock(v)}
                      style={{
                        height:
                          Math.max(1, (v / Math.max(1, ...d.hours)) * 100) +
                          "%",
                      }}
                    />
                  ))}
                </div>
                <div className="row">
                  <small>00</small>
                  <small>12</small>
                  <small>23</small>
                </div>
              </div>
              <div>
                <h3>Monthly trend · Minutes</h3>
                <svg
                  className="trend"
                  preserveAspectRatio="none"
                  viewBox="0 0 400 150"
                >
                  <polyline
                    fill="none"
                    stroke="white"
                    strokeWidth="2"
                    points={d.months
                      .map((x, i) =>
                        [
                          (400 * i) / Math.max(1, d.months.length - 1),
                          148 - (144 * x[1]) / max,
                        ].join(","),
                      )
                      .join(" ")}
                  />
                  {d.months.map(([x, v], i) => (
                    <circle
                      key={x}
                      cx={(400 * i) / Math.max(1, d.months.length - 1)}
                      cy={148 - (144 * v) / max}
                      r="3"
                      fill="white"
                    >
                      <title>{x + " · " + v}</title>
                    </circle>
                  ))}
                </svg>
                <div className="row">
                  <small>{d.months[0]?.[0]}</small>
                  <small>{d.months.at(-1)?.[0]}</small>
                </div>
              </div>
              <Bars name="Records" rows={d.top_albums} />
              <Bars name="Songs" rows={d.top_songs} />
              <Bars name="Artists" rows={d.top_artists} />
              <Bars name="Genres" rows={d.genres} />
              <Bars name="Weekdays · Minutes" rows={d.weekdays} />
              <div>
                <h3>
                  {d.year} recap · {hours(d.annual)}
                </h3>
                <small>
                  Daily activity · {d.days[0]?.[0]} — {d.days.at(-1)?.[0]}
                </small>
                <div className="calendar">
                  {d.days.map(([x, v]) => (
                    <i
                      key={x}
                      title={x + " · " + clock(v)}
                      style={{
                        opacity: v ? Math.min(1, 0.35 + v / 3600) : 0.12,
                      }}
                    />
                  ))}
                </div>
                <h3>Never played · {d.unplayed.length}</h3>
                <p>{d.unplayed.join(" / ") || "—"}</p>
              </div>
            </div>
          </>
        )
      )}
    </section>
  );
}

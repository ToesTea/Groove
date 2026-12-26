const dayMs = 86400000;
const day = (ms) => new Date(ms).toISOString().slice(0, 10);
const add = (map, k, v = 1) => map.set(k, (map.get(k) || 0) + v);
const top = (map) => [...map].sort((a, b) => b[1] - a[1]).slice(0, 8);
const minutes = (n) => Math.round(n / 6) / 10;
const valid = (s) =>
  /^(19\d\d|20\d\d|21\d\d|2200)-\d\d-\d\d$/.test(s) &&
  Number.isFinite(Date.parse(s)) &&
  day(Date.parse(s)) === s;

export function statistics(history, collection, zone, params) {
  const today = new Intl.DateTimeFormat("sv-SE", { timeZone: zone }).format(
    new Date(),
  );
  const end = params.get("end") || today;
  const start =
    params.get("start") ||
    {
      Today: today,
      "Last 7 days": day(Date.parse(today) - 6 * dayMs),
      "Last 30 days": day(Date.parse(today) - 29 * dayMs),
      "This month": today.slice(0, 8) + "01",
      "This year": today.slice(0, 4) + "-01-01",
    }[params.get("period")] ||
    "";
  if (!valid(end) || (start && (!valid(start) || start > end))) return null;
  const year = Number(end.slice(0, 4));
  const hours = Array(24).fill(0),
    week = Array(7).fill(0);
  const sessions = new Map(),
    artists = new Map(),
    albums = new Map(),
    songs = new Map(),
    genres = new Map();
  const days = new Map(),
    months = new Map(),
    pressings = new Set(),
    heard = new Set(),
    matched = new Set();
  const ids = new Set(collection.map((r) => r.id));
  const hour = new Intl.DateTimeFormat("en-GB", {
    hour: "2-digit",
    hourCycle: "h23",
    timeZone: zone,
  });
  let seconds = 0,
    count = 0,
    rotation = 0,
    annual = 0;
  for (const p of history) {
    const collectionId = p.collection_id ?? p.record_id;
    heard.add(collectionId);
    if (Number(p.day.slice(0, 4)) === year) annual += p.seconds;
    if (p.day < start || p.day > end) continue;
    count++;
    seconds += p.seconds;
    const label = p.artist + " · " + (p.album || "Unknown");
    const id = JSON.stringify([p.session, collectionId ?? label]);
    if (!pressings.has(id)) add(albums, label);
    pressings.add(id);
    if (ids.has(collectionId)) matched.add(collectionId);
    add(artists, p.artist);
    add(songs, p.title + " · " + p.artist);
    if (p.genre) add(genres, p.genre);
    add(sessions, p.session, p.seconds);
    add(days, p.day, p.seconds);
    add(months, p.day.slice(0, 7), p.seconds);
    rotation += (p.seconds * (p.rpm === 45 ? 45 : 100 / 3)) / 60;
    hours[Number(hour.format(p.started * 1000))] += p.seconds;
    week[(new Date(p.day).getUTCDay() + 6) % 7] += p.seconds;
  }
  let streak = 0,
    run = 0,
    last;
  for (const d of [...days.keys()].sort()) {
    run = Date.parse(d) - last === dayMs ? run + 1 : 1;
    streak = Math.max(streak, run);
    last = Date.parse(d);
  }
  const calendar = [],
    trend = [];
  for (let i = 0; i < 364; i++) {
    const d = day(Date.parse(end) - i * dayMs);
    if (d < start) break;
    calendar.unshift([d, days.get(d) || 0]);
  }
  for (let i = 0; i < 12; i++) {
    const m = day(Date.UTC(year, Number(end.slice(5, 7)) - 1 - i, 1)).slice(
      0,
      7,
    );
    if (m < start.slice(0, 7)) break;
    trend.unshift([m, minutes(months.get(m) || 0)]);
  }
  return {
    seconds,
    songs: count,
    records: pressings.size,
    albums: albums.size,
    artists: artists.size,
    average: seconds / Math.max(1, sessions.size),
    longest: Math.max(0, ...sessions.values()),
    streak,
    rotation: Math.round(rotation),
    coverage: Math.round((100 * matched.size) / Math.max(1, collection.length)),
    unplayed: collection
      .filter((r) =>
        typeof r.plays === "number" ? r.plays === 0 : !heard.has(r.id),
      )
      .map((r) => r.album),
    top_albums: top(albums),
    top_artists: top(artists),
    top_songs: top(songs),
    genres: top(genres),
    hours,
    weekdays: "Mon Tue Wed Thu Fri Sat Sun"
      .split(" ")
      .map((label, i) => [label, minutes(week[i])]),
    months: trend,
    days: calendar,
    year,
    annual,
  };
}

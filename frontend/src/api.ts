import { useState, useEffect } from "react";
export type Track = {
  side: string;
  title: string;
  duration: number;
  spotify_id?: string;
};
export type Album = {
  id: number;
  album: string;
  artist: string;
  genre: string;
  year: number;
  date: string;
  label: string;
  catalog: string;
  country: string;
  color: string;
  size: number;
  rpm: number;
  art: string;
  tracks: Track[];
  plays: number;
  first: number;
  last: number;
  seconds: number;
  acquired_rank: number;
  automatic?: boolean;
  tracklist_source?: "catalogue" | "heard";
  mbid?: string;
};
export type Play = {
  id: number;
  title: string;
  artist: string;
  album: string;
  art: string;
  record_id: number | null;
  collection_id?: number | null;
  started: number;
  seconds: number;
  duration: number;
  side: string;
  session: string;
  confidence: string;
  day: string;
};
export type Frame = { bands: number[]; level: number };
export type Live = {
  wave?: number[];
  wave_end?: number | null;
  collection_removed?: boolean;
  state: string;
  demo: boolean;
  mono: boolean;
  visual: boolean;
  runout: boolean;
  alerts: string[];
  revision: number;
  session: number;
  position: number;
  position_known?: boolean;
  duration: number;
  title: string;
  artist: string;
  album: string;
  genre: string;
  art: string;
  year: number;
  record_id: number | null;
  side: string;
  index: number;
  count: number;
  rpm: number;
  flip: number | null;
  vinyl_confidence?: "confirmed" | "estimated" | "unknown";
  layout_reference?: boolean;
  track_position?: string;
  discogs_ids?: string[];
  discogs_expires?: number;
  discogs_duration?: boolean;
  conflicts?: string[];
  order_source?: "vinyl" | "digital" | "unknown";
  next: string;
  spotify?: { track?: string; artist?: string; album?: string; next?: string };
  spotify_client_id?: string;
  estimated: boolean;
  last?: { album: string; art: string; ago: number; session: number };
  received: number;
};
export const pad = (v: number) => String(Math.floor(v)).padStart(2, "0");
export function clock(n: number, h = false) {
  n = Math.max(0, Math.floor(n));
  return (
    (h || n >= 3600 ? pad(n / 3600) + ":" : "") +
    pad((n / 60) % 60) +
    ":" +
    pad(n % 60)
  );
}
export const day = (n: number) =>
  n
    ? new Date(n * 1000).toLocaleDateString(undefined, {
        month: "short",
        day: "numeric",
        year: "numeric",
      })
    : "—";
export const hours = (n: number) =>
  (n / 3600).toLocaleString(undefined, { maximumFractionDigits: 1 }) + " h";
export const speed = (n: number) => (n === 33 ? "33⅓" : n === 45 ? "45" : "—");
export async function api<T = any>(
  url: string,
  method = "GET",
  body?: unknown,
): Promise<T> {
  const upload = body instanceof FormData;
  const res = await fetch("/api/" + url, {
    method,
    headers: {
      "X-Groove": "1",
      ...(!upload && body ? { "Content-Type": "application/json" } : {}),
    },
    body: upload ? body : JSON.stringify(body),
  });
  if (!res.ok) {
    const d = (await res.json().catch(() => ({}))).detail;
    throw new Error(
      typeof d === "string"
        ? d
        : Array.isArray(d)
          ? d.map((x: any) => x.loc.slice(1).join(" ") + " " + x.msg).join(", ")
          : "Request failed (" + res.status + ")",
    );
  }
  return res.json();
}
export function useData<T>(path: string, rev = 0) {
  const [data, set] = useState<T>(),
    [error, fail] = useState("");
  useEffect(() => {
    let active = true;
    fail("");
    api<T>(path)
      .then((d) => active && set(d))
      .catch((e) => active && fail(e.message));
    return () => {
      active = false;
    };
  }, [path, rev]);
  if (error) throw new Error(error);
  return data;
}
export function useTime(interval = 500) {
  const [now, set] = useState(performance.now());
  useEffect(() => {
    const id = setInterval(() => set(performance.now()), interval);
    return () => clearInterval(id);
  }, [interval]);
  return now;
}
export const signal: { current: Frame } = { current: { bands: [], level: 0 } };
export function useLive() {
  const [live, set] = useState<Live>(),
    [lost, offline] = useState(false);
  useEffect(() => {
    let closed = false,
      ws: WebSocket,
      timer: number,
      last = 0,
      version = 0;
    function update(d: Live) {
      if (closed) return;
      version++;
      offline(false);
      set({ ...d, received: performance.now() });
      if (!d.visual) signal.current = { bands: [], level: 0 };
    }
    function connect() {
      const current = version;
      api<Live>("live")
        .then((d) => {
          if (version === current) update(d);
        })
        .catch(() => {
          if (version === current && !closed) offline(true);
        });
      ws = new WebSocket(
        (location.protocol === "https:" ? "wss://" : "ws://") +
          location.host +
          "/api/ws",
      );
      last = Date.now();
      ws.onmessage = (e) => {
        last = Date.now();
        const d = JSON.parse(e.data);
        if (d.bands) signal.current = d;
        else update(d);
      };
      ws.onclose = () => {
        if (!closed) {
          version++;
          offline(true);
          signal.current = { bands: [], level: 0 };
          timer = window.setTimeout(connect, 4000);
        }
      };
    }
    if (import.meta.env.VITE_NETLIFY === "true") {
      let pending = false;
      const poll = async () => {
        if (closed || document.hidden || pending) return;
        pending = true;
        clearTimeout(timer);
        try {
          update(await api<Live>("live"));
        } catch {
          if (!closed) offline(true);
        } finally {
          pending = false;
          if (!closed) timer = window.setTimeout(poll, 6000);
        }
      };
      void poll();
      document.addEventListener("visibilitychange", poll);
      return () => {
        closed = true;
        clearTimeout(timer);
        document.removeEventListener("visibilitychange", poll);
      };
    }
    connect();
    const watch = setInterval(() => {
      if (Date.now() - last > 25000) ws.close();
    }, 5000);
    return () => {
      closed = true;
      ws.close();
      clearTimeout(timer);
      clearInterval(watch);
    };
  }, []);
  return { live, lost };
}

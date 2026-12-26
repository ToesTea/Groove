import { createHash, timingSafeEqual } from "node:crypto";
import { gunzipSync } from "node:zlib";
import { statistics } from "./statistics.mjs";

const artPath = /^art\/[a-f0-9]{32}$/;
const json = (body, status = 200) =>
  Response.json(body, { status, headers: { "Cache-Control": "no-store" } });
const missing = () => json({ detail: "Not found" }, 404);

export function liveAt(snapshot, now) {
  const age = Math.max(0, (now - snapshot?.at) / 1000);
  const d = snapshot?.live;
  if (!d || age > (d.state === "playing" ? 95 : 300)) {
    return {
      state: "offline",
      demo: false,
      mono: false,
      visual: false,
      alerts: [],
      revision: 0,
      runout: false,
    };
  }
  const live = { ...d, visual: false, demo: false };
  if (live.state === "playing") {
    live.position += age;
    live.session += age;
    if (live.duration) live.position = Math.min(live.position, live.duration);
    if (live.flip != null) live.flip = Math.max(0, live.flip - age);
  }
  if (live.last) live.last = { ...live.last, ago: live.last.ago + age };
  return live;
}

async function ingest(request, store, key, verifier) {
  const token = request.headers
    .get("authorization")
    ?.match(/^Bearer ([A-Za-z0-9_-]{64})$/)?.[1];
  if (
    !token ||
    !/^[0-9a-f]{64}$/.test(verifier) ||
    !timingSafeEqual(
      createHash("sha256").update(token).digest(),
      Buffer.from(verifier, "hex"),
    )
  )
    return json({ detail: "Unauthorized" }, 401);
  if (!["live", "library"].includes(key) && !artPath.test(key))
    return missing();
  const data = await request.arrayBuffer();
  if (data.byteLength > 4_000_000) return json({ detail: "Too large" }, 413);
  if (artPath.test(key)) {
    if (new Uint8Array(data)[0] !== 255 || new Uint8Array(data)[1] !== 216)
      return json({}, 400);
    await store.set(key, data);
  } else {
    let payload;
    try {
      payload = JSON.parse(
        gunzipSync(data, { maxOutputLength: 32_000_000 }).toString("utf8"),
      );
    } catch {
      return json({ detail: "Invalid snapshot" }, 400);
    }
    if (key === "live") {
      if (!payload?.state || payload.demo || !Array.isArray(payload.alerts))
        return json({}, 422);
      await store.setJSON("live", { at: Date.now(), live: payload });
    } else {
      if (!Array.isArray(payload?.records) || !Array.isArray(payload?.history))
        return json({}, 422);
      await store.setJSON("library", {
        records: payload.records,
        history: payload.history,
        zone: payload.zone,
      });
    }
  }
  return json({ ok: true });
}

export async function handle(request, store, verifier) {
  const url = new URL(request.url);
  const path = url.pathname.slice("/api/".length);
  if (request.method === "POST" && path.startsWith("publish/"))
    return ingest(request, store, path.slice(8), verifier);
  if (request.method !== "GET") return missing();
  if (path === "pair") return json({ verifier });
  if (path === "live")
    return json(liveAt(await store.get("live", { type: "json" }), Date.now()));
  if (artPath.test(path)) {
    const data = await store.get(path, { type: "arrayBuffer" });
    return data
      ? new Response(data, {
          headers: {
            "Content-Type": "image/jpeg",
            "Cache-Control": "public,max-age=86400",
            "X-Content-Type-Options": "nosniff",
          },
        })
      : missing();
  }
  if (!/^(history|stats|records(?:\/-?\d+)?)$/.test(path)) return missing();
  const { records, history, zone } = (await store.get("library", {
    type: "json",
  })) ?? { records: [], history: [], zone: "UTC" };
  const q = url.searchParams;
  if (path === "history") {
    const offset = Math.max(0, Math.floor(Number(q.get("offset")) || 0));
    const limit = Math.min(
      5000,
      Math.max(1, Math.floor(Number(q.get("limit")) || 100)),
    );
    return json(history.slice(offset, offset + limit));
  }
  if (path === "stats") {
    const stats = statistics(history, records, zone, q);
    return stats ? json(stats) : json({ detail: "Invalid dates" }, 422);
  }
  if (path === "records") return json(records);
  const record = records.find((r) => r.id === Number(path.split("/")[1]));
  return record ? json(record) : missing();
}

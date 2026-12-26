import test from "node:test";
import assert from "node:assert/strict";
import { createHash, randomBytes } from "node:crypto";
import { gzipSync } from "node:zlib";
import { handle, liveAt } from "./public-api.mjs";
import { statistics } from "./statistics.mjs";
import groove, { config } from "./functions/groove.mjs";
const token = randomBytes(48).toString("base64url");
const verifier = createHash("sha256").update(token).digest("hex");
const db = new Map();
const store = {
  get: (k) => db.get(k),
  setJSON: (k, v) => db.set(k, v),
  set: (k, v) => db.set(k, v),
};
const call = (path, body, auth = token) =>
  handle(
    new Request(
      "https://example.test/api/" + path,
      body
        ? {
            method: "POST",
            body: gzipSync(JSON.stringify(body)),
            headers: { Authorization: "Bearer " + auth },
          }
        : {},
    ),
    store,
    verifier,
  );
test("only the paired device can publish, no management API", async () => {
  assert.equal(config.path, "/api/*");
  assert.equal(typeof groove, "function");
  assert.equal((await call("admin/status")).status, 404);
  assert.equal((await call("pi/update", {})).status, 404);
  assert.equal((await call("publish/live", {}, verifier)).status, 401);
  assert.equal(
    (await call("publish/live", { demo: true, state: "idle", alerts: [] }))
      .status,
    422,
  );
  assert.equal((await (await call("live")).json()).state, "offline");
  assert.equal(
    (await call("publish/live", { demo: false, state: "idle", alerts: [] }))
      .status,
    200,
  );
  assert.equal((await (await call("live")).json()).state, "idle");
});
test("position, freshness and private updates", () => {
  const now = Date.now();
  const snapshot = {
    at: now,
    live: {
      state: "playing",
      position: 40,
      duration: 200,
      flip: 100,
      session: 11,
      spotify: {
        track: "a".repeat(22),
        artist: "b".repeat(22),
        album: "c".repeat(22),
        next: "d".repeat(22),
      },
      spotify_client_id: "e".repeat(32),
    },
  };
  assert.equal(liveAt(snapshot, now + 20000).position, 60);
  assert.equal(liveAt(snapshot, now + 20000).flip, 80);
  assert.deepEqual(
    liveAt(snapshot, now + 20000).spotify,
    snapshot.live.spotify,
  );
  assert.equal(
    liveAt(snapshot, now + 20000).spotify_client_id,
    snapshot.live.spotify_client_id,
  );
  assert.equal(liveAt(snapshot, now + 96000).state, "offline");
  assert.equal(liveAt(snapshot, now + 96000).spotify, undefined);
  assert.equal(
    liveAt({ at: now, live: { state: "private" } }, now).title,
    undefined,
  );
});
test("initial empty collection, records, public history and ranges", async () => {
  assert.equal((await (await call("stats")).json()).seconds, 0);
  const records = [{ album: "Example", id: 2 }];
  const entry = {
    album: "Example",
    title: "A",
    artist: "Example",
    started: 1735761600,
    day: "2025-01-01",
    session: "a",
    record_id: 2,
    seconds: 61,
  };
  const history = [entry, { ...entry, day: "2025-01-02", title: "B" }];
  assert.equal(
    (await call("publish/library", { history, records, zone: "Europe/Vienna" }))
      .status,
    200,
  );
  assert.deepEqual(await (await call("records/2")).json(), records[0]);
  assert.equal((await (await call("history?limit=1")).json()).length, 1);
  assert.equal(
    (await (await call("stats?start=2025-01-01&end=2025-01-01")).json())
      .seconds,
    61,
  );
  const stats = statistics(
    history,
    records,
    "UTC",
    new URLSearchParams("end=2025-01-02"),
  );
  assert.equal(stats.records, 1);
  assert.equal(stats.streak, 2);
  assert.equal(stats.seconds, 122);
  assert.equal((await call("stats?end=bad")).status, 422);
});

test("automatically recognized albums are served from the public collection", async () => {
  const records = [
    { album: "Manual", id: 2, plays: 0 },
    { album: "Heard", id: -321, automatic: true, plays: 1 },
  ];
  const history = [
    {
      album: "Heard",
      artist: "Example",
      title: "A",
      started: 1735761600,
      day: "2025-01-01",
      session: "a",
      record_id: null,
      collection_id: -321,
      seconds: 61,
    },
  ];
  assert.equal(
    (await call("publish/library", { history, records, zone: "UTC" })).status,
    200,
  );
  assert.deepEqual(await (await call("records/-321")).json(), records[1]);
  const stats = await (await call("stats?end=2025-01-02")).json();
  assert.equal(stats.coverage, 50);
  assert.deepEqual(stats.unplayed, ["Manual"]);
});

import { test } from "node:test";
import assert from "node:assert/strict";
import { samples, overlap, wavePath, WaveBuffer } from "../src/wave.ts";

const window = Array.from(
  { length: 150 },
  (_, i) => (i * 13 + Math.floor(i / 31)) % 32,
);
const suffix = Array.from({ length: 96 }, (_, i) => (i * 7 + 4) % 32);
const next = [...window.slice(96), ...suffix];
const count = (path) => (path.match(/M/g) || []).length;

test("six-second snapshots scroll at a constant rate between deliveries", () => {
  const buffer = new WaveBuffer(128);
  buffer.ingest(window);
  assert.equal(buffer.pending.length, 128);
  assert.equal(buffer.frame(0).offset, 0);
  assert.equal(buffer.frame(31.25).offset, 2);
  assert.equal(buffer.frame(62.5).offset, 0);
  assert.equal(buffer.pending.length, 127);
  buffer.frame(3000);
  assert.equal(buffer.pending.length, 80);
  buffer.frame(6000);
  assert.equal(buffer.pending.length, 32);
  buffer.ingest(next);
  assert.equal(buffer.pending.length, 128);
  assert.deepEqual(buffer.pending.slice(-96), suffix);
  assert.equal(buffer.frame(6031.25).offset, 2);
  assert.equal(buffer.frame(9000).offset, 0);
  assert.equal(buffer.pending.length, 80);
  assert.equal(buffer.frame(12000).offset, 0);
  assert.equal(buffer.pending.length, 32);
  assert.equal(count(buffer.frame(12000).path), 151);
});

test("frequent snapshots keep the same clock, without replay or resetting position", () => {
  const buffer = new WaveBuffer(32);
  buffer.ingest(window);
  buffer.frame(0);
  const later = [...window.slice(16), ...suffix.slice(0, 16)];
  const before = buffer.frame(1000);
  buffer.ingest(later);
  assert.equal(buffer.pending.length, 32);
  assert.equal(buffer.frame(1000).offset, before.offset);
  buffer.ingest(later);
  assert.equal(buffer.pending.length, 32);
  buffer.frame(2000);
  assert.equal(buffer.pending.length, 16);
});

test("missing samples leave gaps instead of replaying or inventing levels", () => {
  const buffer = new WaveBuffer(32);
  buffer.ingest(window);
  buffer.frame(0);
  buffer.frame(4000);
  assert.equal(buffer.pending.length, 0);
  assert.ok(buffer.history.slice(-32).every((v) => v === null));
  assert.equal(buffer.frame(4031.25).offset, 2);
  buffer.frame(60000);
  assert.equal(buffer.history.length, 150);
  assert.equal(count(buffer.frame(60000).path), 0);
  buffer.ingest(next);
  assert.ok(buffer.pending.length <= 150);
  buffer.frame(60062.5);
  assert.equal(count(buffer.frame(60062.5).path), 2);
  buffer.ingest([]);
  assert.equal(buffer.frame(60100).path, "");
  assert.equal(buffer.pending.length, 0);
});

test("window helpers validate levels and bound paths", () => {
  assert.equal(overlap(window, next), 54);
  assert.deepEqual(samples([...Array(300).fill(10), -1, 32, NaN, 2]), [
    ...Array(146).fill(10),
    2,
  ]);
  assert.equal(samples().length, 0);
  assert.match(wavePath([1, 2, 3, 4]), /^M586 /);
  assert.equal(count(wavePath([1, null, 2])), 2);
});

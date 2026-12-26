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

test("late snapshots hold the measured waveform instead of cutting gaps", () => {
  const buffer = new WaveBuffer(32);
  buffer.ingest(window);
  buffer.frame(0);
  const stopped = buffer.frame(4000);
  assert.equal(buffer.pending.length, 0);
  assert.equal(count(stopped.path), 150);
  assert.equal(stopped.offset, 0);
  assert.deepEqual(buffer.frame(60000), stopped);
  buffer.ingest(next);
  buffer.frame(60062.5);
  assert.equal(count(buffer.frame(60062.5).path), 151);
  buffer.ingest([]);
  assert.equal(buffer.frame(60100).path, "");
});

test("extended measured window fills the entire display and buffers delivery jitter", () => {
  const ext = [...window, ...suffix, ...window.slice(0, 74)];
  const buffer = new WaveBuffer(128);
  buffer.ingest(samples(ext));
  assert.equal(count(buffer.frame(0).path), 151);
  buffer.frame(8000);
  assert.equal(count(buffer.frame(8000).path), 150);
  buffer.frame(12000);
  assert.equal(count(buffer.frame(12000).path), 150);
});

test("silent quantized levels produce a visible baseline mark", () => {
  assert.doesNotMatch(wavePath([0]), /v0$/);
});

test("window helpers validate levels and bound paths", () => {
  assert.equal(overlap(window, next), 54);
  assert.deepEqual(samples([...Array(300).fill(10), -1, 32, NaN, 2]), [
    ...Array(300).fill(10),
    2,
  ]);
  assert.equal(samples().length, 0);
  assert.match(wavePath([1, 2, 3, 4]), /^M586 /);
  assert.equal(count(wavePath([1, null, 2])), 2);
});

test("sample cursor distinguishes new identical measurements from duplicate deliveries", () => {
  const buffer = new WaveBuffer(128);
  const steady = Array(320).fill(8);
  buffer.ingest(steady, 320);
  buffer.frame(0);
  buffer.frame(6000);
  assert.equal(buffer.pending.length, 32);
  buffer.ingest(steady, 416);
  assert.equal(buffer.pending.length, 128);
  buffer.ingest(steady, 416);
  assert.equal(buffer.pending.length, 128);
  buffer.frame(12000);
  assert.equal(count(buffer.frame(12000).path), 151);
});

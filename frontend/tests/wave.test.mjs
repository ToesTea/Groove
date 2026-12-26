import { test } from "node:test";
import assert from "node:assert/strict";
import { samples, overlap, transition, wavePath } from "../src/wave.ts";

const window = Array.from(
  { length: 150 },
  (_, i) => (i * 13 + Math.floor(i / 31)) % 32,
);
const suffix = Array.from({ length: 16 }, (_, i) => i + 1);
const next = [...window.slice(16), ...suffix];
const count = (path) => (path.match(/M/g) || []).length;

test("scroll only the non-overlapping measured suffix", () => {
  assert.equal(overlap(window, next), 134);
  const movement = transition(window, next);
  assert.equal(movement.distance, 64);
  assert.equal(count(movement.scrollingPath), 166);
  assert.equal(movement.path, wavePath(next));
  assert.equal(count(movement.path), 150);
});
test("same snapshot, empty and unconnected windows never replay data", () => {
  for (const [before, after] of [
    [window, window],
    [window, []],
    [[], window],
    [
      [1, 2],
      [3, 4],
    ],
  ]) {
    const movement = transition(before, after);
    assert.equal(movement.distance, 0);
    assert.equal(movement.path, wavePath(after));
    assert.equal(movement.scrollingPath, movement.path);
  }
});
test("partial and saturated windows are right aligned, bounded and do not invent bars", () => {
  const short = transition([1, 2], [1, 2, 3, 4]);
  assert.equal(short.distance, 8);
  assert.equal(count(short.path), 4);
  assert.match(short.path, /^M586 /);
  assert.deepEqual(samples([...Array(300).fill(10), -1, 32, NaN, 2]), [
    ...Array(146).fill(10),
    2,
  ]);
  assert.equal(samples().length, 0);
  const large = transition(window, [window.at(-1), ...Array(149).fill(31)]);
  assert.ok(count(large.scrollingPath) <= 299);
  assert.equal(count(large.path), 150);
});

import { test } from "node:test";
import assert from "node:assert/strict";
import { playerLayout, layoutFields, infoFit } from "../src/player-layout.ts";

test("layout choices are validated and default to full", () => {
  for (const mode of ["full", "standard", "minimal"])
    assert.equal(playerLayout(mode), mode);
  for (const invalid of [null, undefined, "compact", "", "bad"])
    assert.equal(playerLayout(invalid), "full");
});
test("full and standard differ only in footer; minimal hides secondary content", () => {
  assert.deepEqual(layoutFields("full"), {
    artwork: true,
    extra: true,
    footer: true,
  });
  assert.deepEqual(layoutFields("standard"), {
    artwork: true,
    extra: true,
    footer: false,
  });
  assert.deepEqual(layoutFields("minimal"), {
    artwork: false,
    extra: false,
    footer: false,
  });
});
test("fit scales down only when content exceeds its available height", () => {
  assert.equal(infoFit(300, 240), 1);
  assert.equal(infoFit(120, 240), 0.5);
  assert.equal(infoFit(100, 0), 1);
});

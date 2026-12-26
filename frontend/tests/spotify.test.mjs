import { test } from "node:test";
import assert from "node:assert/strict";
import { spotifySearch } from "../src/spotify.ts";

test("track, album and artist searches use the matching Spotify category", () => {
  assert.equal(
    spotifySearch("tracks", "Sextape", "Deftones"),
    "https://open.spotify.com/search/Sextape%20Deftones/tracks",
  );
  assert.equal(
    spotifySearch("albums", "Diamond Eyes", "Deftones"),
    "https://open.spotify.com/search/Diamond%20Eyes%20Deftones/albums",
  );
  assert.equal(
    spotifySearch("artists", "Deftones"),
    "https://open.spotify.com/search/Deftones/artists",
  );
  assert.equal(
    spotifySearch("tracks", "Risk", "Deftones"),
    "https://open.spotify.com/search/Risk%20Deftones/tracks",
  );
});
test("metadata is encoded and missing titles do not create misleading links", () => {
  assert.equal(
    spotifySearch("tracks", "  A/B & C?  ", "  Sigur Rós  "),
    "https://open.spotify.com/search/A%2FB%20%26%20C%3F%20Sigur%20R%C3%B3s/tracks",
  );
  assert.equal(
    spotifySearch("albums", "A New Album", ""),
    "https://open.spotify.com/search/A%20New%20Album/albums",
  );
  assert.equal(spotifySearch("tracks", "", "Deftones"), undefined);
  assert.equal(spotifySearch("albums", "   ", "Deftones"), undefined);
});

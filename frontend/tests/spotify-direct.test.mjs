import { test } from "node:test";
import assert from "node:assert/strict";
import { spotifyHref } from "../src/spotify.ts";
import {
  authorizationUrl,
  challenge,
  exchangeToken,
  playbackRequest,
  validateCallback,
} from "../src/spotify-auth.ts";
const id = "a".repeat(22),
  client = "b".repeat(32);
const pending = {
  clientId: client,
  redirectUri: "https://example.com/",
  state: "state",
  verifier: "verifier",
  created: 1000,
};
test("verified IDs produce direct links, invalid IDs fall back, missing titles stay plain", () => {
  for (const [plural, singular] of [
    ["tracks", "track"],
    ["artists", "artist"],
    ["albums", "album"],
  ]) {
    assert.equal(
      spotifyHref(plural, id, "Title"),
      `https://open.spotify.com/${singular}/${id}`,
    );
  }
  assert.equal(
    spotifyHref("tracks", "https://bad", "Title", "Artist"),
    "https://open.spotify.com/search/Title%20Artist/tracks",
  );
  assert.equal(spotifyHref("tracks", id, ""), undefined);
});
test("authorization is least privilege and bound to the exact redirect and state", () => {
  const url = new URL(authorizationUrl(pending, "challenge"));
  assert.equal(url.origin, "https://accounts.spotify.com");
  assert.equal(url.searchParams.get("scope"), "user-modify-playback-state");
  assert.equal(url.searchParams.get("code_challenge_method"), "S256");
  assert.equal(url.searchParams.get("redirect_uri"), pending.redirectUri);
  assert.equal(
    validateCallback(
      pending,
      new URLSearchParams("state=state&code=ok"),
      pending.redirectUri,
      2000,
    ),
    "ok",
  );
  assert.throws(() =>
    validateCallback(
      pending,
      new URLSearchParams("state=other&code=ok"),
      pending.redirectUri,
      2000,
    ),
  );
  assert.throws(() =>
    validateCallback(
      pending,
      new URLSearchParams("state=state&code=ok"),
      "https://other.example/",
      2000,
    ),
  );
  assert.throws(() =>
    validateCallback(
      pending,
      new URLSearchParams("state=state&code=ok"),
      pending.redirectUri,
      700000,
    ),
  );
});
test("playback request targets the selected track only, without any audio retrieval", () => {
  const [url, options] = playbackRequest("fake-user-token", id);
  assert.equal(url, "https://api.spotify.com/v1/me/player/play");
  assert.equal(options.method, "PUT");
  assert.equal(options.headers.Authorization, "Bearer fake-user-token");
  assert.deepEqual(JSON.parse(options.body), { uris: [`spotify:track:${id}`] });
  assert.throws(() => playbackRequest("fake", "bad"));
});

test("PKCE token exchange and refresh use no client secret and retain refresh token", async (t) => {
  assert.equal(
    await challenge("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"),
    "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
  );
  const requests = [];
  t.mock.method(globalThis, "fetch", async (url, options) => {
    requests.push(Object.fromEntries(options.body));
    assert.equal(url, "https://accounts.spotify.com/api/token");
    assert.equal(options.credentials, "omit");
    return Response.json({
      access_token: "synthetic",
      expires_in: 3600,
      ...(requests.length === 1 ? { refresh_token: "synthetic-refresh" } : {}),
    });
  });
  const s = await exchangeToken(client, {
    grant_type: "authorization_code",
    code: "fixture-code",
    code_verifier: "fixture-verifier",
    redirect_uri: pending.redirectUri,
  });
  const next = await exchangeToken(
    client,
    { grant_type: "refresh_token", refresh_token: s.refreshToken },
    s.refreshToken,
  );
  assert.equal(requests[0].code_verifier, "fixture-verifier");
  assert.equal(requests[1].refresh_token, "synthetic-refresh");
  assert.ok(
    requests.every((r) => r.client_id === client && !("client_secret" in r)),
  );
  assert.equal(next.refreshToken, "synthetic-refresh");
});

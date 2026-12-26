export type Pending = {
  clientId: string;
  redirectUri: string;
  state: string;
  verifier: string;
  created: number;
};
export type Session = {
  clientId: string;
  accessToken: string;
  refreshToken: string;
  expires: number;
};
export const validClient = (value: unknown): value is string =>
  typeof value === "string" &&
  value.length === 32 &&
  /^[A-Za-z0-9]{32}$/.test(value);
const base64url = (bytes: Uint8Array) =>
  btoa(String.fromCharCode(...bytes))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
export const randomToken = () =>
  base64url(crypto.getRandomValues(new Uint8Array(32)));
export async function challenge(verifier: string) {
  return base64url(
    new Uint8Array(
      await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier)),
    ),
  );
}
export function authorizationUrl(p: Pending, codeChallenge: string) {
  return (
    "https://accounts.spotify.com/authorize?" +
    new URLSearchParams({
      client_id: p.clientId,
      response_type: "code",
      redirect_uri: p.redirectUri,
      state: p.state,
      scope: "user-modify-playback-state",
      code_challenge_method: "S256",
      code_challenge: codeChallenge,
    })
  );
}
export function validateCallback(
  p: Pending | null,
  query: URLSearchParams,
  redirectUri: string,
  now: number,
): string {
  if (
    !p ||
    !validClient(p.clientId) ||
    !p.state ||
    !p.verifier ||
    p.redirectUri !== redirectUri ||
    !Number.isFinite(p.created) ||
    now < p.created ||
    now - p.created > 600000 ||
    query.get("state") !== p.state
  )
    throw new Error("Spotify connection expired or could not be verified.");
  const code = query.get("code");
  if (!code || query.has("error"))
    throw new Error("Spotify connection was not granted.");
  return code;
}
export async function exchangeToken(
  clientId: string,
  fields: Record<string, string>,
  refreshToken = "",
): Promise<Session> {
  const response = await fetch("https://accounts.spotify.com/api/token", {
    method: "POST",
    credentials: "omit",
    redirect: "error",
    body: new URLSearchParams({ ...fields, client_id: clientId }),
  });
  if (!response.ok)
    throw new Error("Spotify authorization failed. Connect again.");
  const d = await response.json();
  if (
    typeof d.access_token !== "string" ||
    !d.access_token ||
    !Number.isFinite(d.expires_in) ||
    d.expires_in <= 0
  )
    throw new Error("Spotify returned an invalid token.");
  return {
    clientId,
    accessToken: d.access_token,
    refreshToken:
      typeof d.refresh_token === "string" ? d.refresh_token : refreshToken,
    expires: Date.now() + Math.max(0, d.expires_in - 30) * 1000,
  };
}
export function playbackRequest(
  token: string,
  id: string,
): [string, RequestInit & { headers: Record<string, string> }] {
  if (id.length !== 22 || !/^[A-Za-z0-9]{22}$/.test(id))
    throw new Error("Invalid Spotify track.");
  return [
    "https://api.spotify.com/v1/me/player/play",
    {
      method: "PUT",
      credentials: "omit",
      redirect: "error",
      headers: {
        Authorization: `Bearer ${token}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ uris: [`spotify:track:${id}`] }),
    },
  ];
}

import { useEffect, useRef, useState } from "react";
import {
  authorizationUrl,
  challenge,
  exchangeToken,
  playbackRequest,
  randomToken,
  validClient,
  validateCallback,
  type Pending,
  type Session,
} from "./spotify-auth";
const PENDING = "groove.spotify.pending",
  SESSION = "groove.spotify.session";
function read<T>(key: string): T | null {
  try {
    return JSON.parse(sessionStorage.getItem(key) || "null");
  } catch {
    return null;
  }
}
const redirectUri = () => location.origin + "/";
function storedSession(): Session | null {
  const s = read<Session>(SESSION);
  return s &&
    validClient(s.clientId) &&
    typeof s.accessToken === "string" &&
    typeof s.refreshToken === "string" &&
    Number.isFinite(s.expires)
    ? s
    : null;
}
export function useSpotifyPlayback(
  clientId: string | undefined,
  notify: (message: string) => void,
) {
  const [session, setSession] = useState(storedSession);
  const [busy, setBusy] = useState(false);
  const working = useRef(false);
  const connected = !!session && session.clientId === clientId;
  function save(s: Session) {
    try {
      sessionStorage.setItem(SESSION, JSON.stringify(s));
    } catch {
      /* use in memory until reload */
    }
    setSession(s);
  }
  function clear() {
    try {
      sessionStorage.removeItem(SESSION);
      sessionStorage.removeItem(PENDING);
    } catch {
      /* clear memory as well */
    }
    setSession(null);
  }
  useEffect(() => {
    const url = new URL(location.href);
    if (!url.searchParams.has("code") && !url.searchParams.has("error")) return;
    const p = read<Pending>(PENDING);
    // Remove only OAuth-related query values, preserving unrelated page options.
    if (!p && !url.searchParams.has("state")) return;
    const query = new URLSearchParams(url.searchParams);
    for (const key of ["code", "state", "error", "error_description"])
      url.searchParams.delete(key);
    history.replaceState(null, "", url.pathname + url.search + url.hash);
    try {
      sessionStorage.removeItem(PENDING);
    } catch {
      /* callback validation still applies */
    }
    setBusy(true);
    working.current = true;
    void (async () => {
      try {
        const code = validateCallback(p, query, redirectUri(), Date.now());
        if (!p) return;
        clear();
        save(
          await exchangeToken(p.clientId, {
            grant_type: "authorization_code",
            code,
            redirect_uri: p.redirectUri,
            code_verifier: p.verifier,
          }),
        );
        notify(
          "Spotify connected. Click a linked song to play on your active device.",
        );
      } catch (e) {
        notify(e instanceof Error ? e.message : "Spotify connection failed.");
      } finally {
        setBusy(false);
        working.current = false;
      }
    })();
  }, [notify]);
  async function connect() {
    if (working.current) return;
    if (session) {
      clear();
      notify("Spotify disconnected from this tab.");
      return;
    }
    if (!validClient(clientId)) return;
    if (
      !window.isSecureContext ||
      !crypto.subtle ||
      (location.protocol !== "https:" &&
        !["127.0.0.1", "[::1]"].includes(location.hostname))
    ) {
      notify(
        "Connect Spotify from the HTTPS site or the registered loopback address.",
      );
      return;
    }
    working.current = true;
    setBusy(true);
    try {
      const p: Pending = {
        clientId,
        redirectUri: redirectUri(),
        state: randomToken(),
        verifier: randomToken(),
        created: Date.now(),
      };
      sessionStorage.setItem(PENDING, JSON.stringify(p));
      location.assign(authorizationUrl(p, await challenge(p.verifier)));
    } catch {
      working.current = false;
      setBusy(false);
      notify(
        "Spotify connection unavailable. Check browser storage and try again.",
      );
    }
  }
  async function play(id: string) {
    if (!connected || !session || working.current) return;
    working.current = true;
    setBusy(true);
    try {
      let s = session;
      const refresh = async () => {
        if (!s.refreshToken)
          throw new Error(
            "Spotify session expired. Disconnect and connect again.",
          );
        s = await exchangeToken(
          s.clientId,
          { grant_type: "refresh_token", refresh_token: s.refreshToken },
          s.refreshToken,
        );
        save(s);
      };
      if (s.expires <= Date.now()) await refresh();
      let res = await fetch(...playbackRequest(s.accessToken, id));
      if (res.status === 401 && s.refreshToken) {
        await refresh();
        res = await fetch(...playbackRequest(s.accessToken, id));
      }
      if (res.ok) notify("Playing on Spotify.");
      else if (res.status === 404)
        notify("Open Spotify on a device first, then click the song again.");
      else if (res.status === 403)
        notify(
          "Spotify playback needs Premium and an authorized account. Open the direct link instead with Ctrl/Cmd-click.",
        );
      else if (res.status === 401) {
        clear();
        notify("Spotify session expired. Connect again.");
      } else if (res.status === 429)
        notify("Spotify is rate limiting playback. Try again later.");
      else
        notify(
          "Spotify playback unavailable. Open the direct link with Ctrl/Cmd-click.",
        );
    } catch {
      notify(
        "Spotify playback unavailable. Open the direct link with Ctrl/Cmd-click.",
      );
    } finally {
      working.current = false;
      setBusy(false);
    }
  }
  return {
    available: validClient(clientId) || !!session,
    hasSession: !!session,
    connected,
    busy,
    connect,
    play,
  };
}

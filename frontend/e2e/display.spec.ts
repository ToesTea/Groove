import { test, expect } from "@playwright/test";

test("Standby fits the viewport and returns to playback", async ({ page }) => {
  const live = {
    state: "idle",
    demo: false,
    mono: false,
    visual: false,
    runout: false,
    alerts: [],
    revision: 1,
    session: 0,
    position: 0,
    duration: 0,
    title: "",
    artist: "",
    album: "",
    art: "",
    next: "",
    last: { album: "Previous album", art: "", ago: 120, session: 900 },
  };
  await page.route("**/api/live", (route) => route.fulfill({ json: live }));
  let socket: import("@playwright/test").WebSocketRoute;
  await page.routeWebSocket("**/api/ws", (ws) => {
    socket = ws;
  });
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "No music detected" }),
  ).toBeVisible();
  await expect(page.locator(".standby-record img")).toHaveAttribute(
    "src",
    "/vinyl.png",
  );
  await expect(page.getByText("Previous album", { exact: true })).toBeVisible();
  for (const [width, height] of [
    [1440, 900],
    [390, 844],
    [320, 568],
    [667, 375],
    [800, 480],
  ]) {
    await page.setViewportSize({ width, height });
    await expect
      .poll(() =>
        page.evaluate(() => {
          const root = document.documentElement;
          return (
            root.scrollHeight <= innerHeight + 1 &&
            root.scrollWidth <= innerWidth + 1
          );
        }),
      )
      .toBe(true);
  }
  socket!.send(JSON.stringify({ ...live, state: "private" }));
  await expect(
    page.getByRole("heading", { name: "Private session" }),
  ).toBeVisible();
  await expect(page.getByText("Previous album", { exact: true })).toHaveCount(
    0,
  );
  socket!.send(
    JSON.stringify({
      ...live,
      state: "playing",
      title: "New track",
      artist: "New artist",
      album: "New album",
      duration: 200,
      last: undefined,
    }),
  );
  await expect(page.getByRole("heading", { name: "New track" })).toBeVisible();
  await expect(page.locator(".standby")).toHaveCount(0);
});

for (const reducedMotion of ["no-preference", "reduce"] as const) {
  test(`Live waveform and details (${reducedMotion})`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion });
    const mobile = reducedMotion === "reduce";
    await page.setViewportSize(
      mobile ? { width: 390, height: 844 } : { width: 1440, height: 900 },
    );
    const first = Array.from(
      { length: 150 },
      (_, i) => (i * 13 + Math.floor(i / 31)) % 32,
    );
    const next = [
      ...first.slice(16),
      ...Array.from({ length: 16 }, (_, i) => i + 1),
    ];
    const live = {
      state: "playing",
      demo: false,
      mono: false,
      visual: true,
      runout: false,
      alerts: [],
      revision: 1,
      session: 70,
      position: 70,
      duration: 200,
      title: "Test track",
      artist: "Test Artist",
      album: "Test Album",
      genre: "Jazz",
      year: 2020,
      art: "",
      record_id: null,
      side: "A",
      index: 1,
      count: 3,
      rpm: 33,
      flip: 300,
      next: "Next track",
      estimated: false,
      vinyl_confidence: "estimated",
      layout_reference: true,
      wave: first,
    };
    await page.route("**/api/live", (route) => route.fulfill({ json: live }));
    let socket: import("@playwright/test").WebSocketRoute;
    await page.routeWebSocket("**/api/ws", (ws) => {
      socket = ws;
    });
    await page.goto("/");
    await expect(
      page.getByRole("heading", { name: "Test track" }),
    ).toBeVisible();
    await expect(
      page.getByText("Playback details", { exact: true }),
    ).toHaveCount(0);
    await expect(page.getByText("Next track", { exact: true })).toBeVisible();
    await expect(page).toHaveTitle("GROVVE — Now Playing");
    await expect(page.locator(".brand")).toHaveText("GROVVE");
    await expect(page.getByText("Up next", { exact: true })).toBeVisible();
    await expect(page.getByText(/Ref\. |Next on reference/)).toHaveCount(0);
    await expect(page.locator(".times")).toContainText("03:20");
    await expect(page.getByLabel("Player layout")).toHaveValue("standard");
    await page.getByLabel("Player layout").selectOption("full");
    const footer = page.locator("footer");
    await expect(footer).toBeVisible();
    for (const label of ["Side", "Track", "Speed", "Session", "Flip in"]) {
      await expect(footer.getByText(label, { exact: true })).toBeVisible();
    }
    await expect(page.locator(".metadata")).toContainText("Jazz");
    const group = page.locator(".wave g");
    const path = group.locator("path");
    await expect(path).toHaveAttribute("d", /M.*M/);
    const initial = await path.getAttribute("d");
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBeLessThanOrEqual(mobile ? 390 : 1440);
    if (!mobile) {
      // Motion must continue even before a new snapshot arrives, not just for
      // the first 900 ms following each delivery.
      await expect(path).not.toHaveAttribute("d", initial!);
      await expect(group).toHaveAttribute("transform", /translate\(-[0-9]/);
      await page.waitForTimeout(1100);
      const later = await path.getAttribute("d");
      await expect(path).not.toHaveAttribute("d", later!);
    }
    socket!.send(JSON.stringify({ ...live, wave: next }));
    if (mobile) {
      await expect(path).not.toHaveAttribute("d", initial!);
      await expect(group).toHaveAttribute("transform", "translate(0 0)");
      const final = await path.getAttribute("d");
      expect(final!.match(/M/g)).toHaveLength(150);
      socket!.send(JSON.stringify({ ...live, wave: next }));
      await expect(path).toHaveAttribute("d", final!);
    } else {
      await expect(group).toHaveAttribute("transform", /translate\(-[0-9]/);
      expect(
        (await path.getAttribute("d"))!.match(/M/g)!.length,
      ).toBeLessThanOrEqual(151);
    }
    socket!.send(JSON.stringify({ ...live, wave: [] }));
    await expect(path).toHaveAttribute("d", "");
    await expect(group).toHaveAttribute("transform", "translate(0 0)");
    socket!.send(JSON.stringify({ ...live, wave: first }));
    await expect(path).toHaveAttribute("d", /M.*M/);
    if (!mobile) {
      await page.emulateMedia({ reducedMotion: "reduce" });
      await expect(group).toHaveAttribute("transform", "translate(0 0)");
      expect((await path.getAttribute("d"))!.match(/M/g)).toHaveLength(150);
      await page.emulateMedia({ reducedMotion: "no-preference" });
      await expect(group).toHaveAttribute("transform", /translate\(-[0-9]/);
    }
    await socket!.close();
    await expect(page.getByText("Reconnecting.")).toBeVisible({
      timeout: 2500,
    });
    await page.getByRole("link", { name: "Collection" }).click();
    await expect(
      page.getByRole("heading", { name: "Collection" }),
    ).toBeVisible();
    await expect(page.getByPlaceholder("Find records or tracks")).toBeVisible();
  });
}

for (const [width, height] of [
  [320, 568],
  [375, 667],
  [390, 844],
  [430, 932],
  [768, 1024],
  [844, 390],
  [800, 480],
  [1280, 720],
  [1440, 900],
  [1920, 1080],
]) {
  test(`all player layouts fit ${width} x ${height} and persist`, async ({
    page,
  }) => {
    const direct = width === 320 || width === 1440;
    const spotify = {
      track: "a".repeat(22),
      artist: "b".repeat(22),
      album: "c".repeat(22),
      next: "d".repeat(22),
    };
    const clientId = "e".repeat(32);
    const live = {
      ...(direct ? { spotify, spotify_client_id: clientId } : {}),
      state: "playing",
      demo: false,
      mono: false,
      visual: true,
      runout: false,
      alerts: ["5", "1"],
      revision: 1,
      session: 98,
      position: 56,
      duration: 245,
      title:
        "A very long track title that wraps naturally across multiple lines",
      artist: "A somewhat longer artist name & another artist",
      album:
        "An album title with an extended edition and another long description",
      genre: "Alternative Rock / Shoegaze",
      year: 2020,
      art: "",
      record_id: null,
      side: "A",
      index: 2,
      count: 6,
      rpm: 33,
      flip: 500,
      next: "Another song with a fairly long title",
      estimated: false,
      wave: Array.from({ length: 150 }, (_, i) => i % 32),
      discogs_ids: [123],
    };
    await page.route("**/api/live", (route) => route.fulfill({ json: live }));
    await page.routeWebSocket("**/api/ws", () => {});
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.setViewportSize({ width, height });
    await page.goto("/");
    const chooser = page.getByLabel("Player layout");
    await expect(
      page.getByRole("button", { name: "Connect Spotify playback" }),
    ).toHaveCount(direct ? 1 : 0);
    await expect(chooser).toHaveValue("standard");
    await expect(page.getByRole("heading", { name: live.title })).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    for (const layout of ["full", "standard", "minimal"]) {
      await chooser.selectOption(layout);
      await expect(page.locator(".playing")).toHaveClass(
        `playing layout-${layout}`,
      );
      await expect(page.locator(".playing footer")).toHaveCount(
        layout === "full" ? 1 : 0,
      );
      await expect(page.locator(".sleeve")).toHaveCount(
        layout === "minimal" ? 0 : 1,
      );
      await expect(page.locator(".status")).toHaveCount(
        layout === "minimal" ? 0 : 1,
      );
      await expect(page.locator(".metadata span")).toHaveCount(
        layout === "minimal" ? 0 : 2,
      );
      await expect(page.locator(".times > span")).toHaveCount(
        layout === "minimal" ? 1 : 2,
      );
      await expect(page.getByText(live.next, { exact: true })).toBeVisible();
      const links = [
        [live.title, "tracks", `${live.title} ${live.artist}`],
        [live.artist, "artists", live.artist],
        [live.album, "albums", `${live.album} ${live.artist}`],
        [live.next, "tracks", `${live.next} ${live.artist}`],
      ];
      for (const [i, [label, category, query]] of links.entries()) {
        const link = page.getByRole("link", { name: label, exact: true });
        await expect(link).toHaveAttribute(
          "href",
          direct
            ? `https://open.spotify.com/${category.slice(0, -1)}/${Object.values(spotify)[i]}`
            : `https://open.spotify.com/search/${encodeURIComponent(query)}/${category}`,
        );
        await expect(link).toHaveAttribute("target", "_blank");
        await expect(link).toHaveCSS("text-decoration-line", "none");
      }

      await expect(page.getByRole("progressbar")).toBeVisible();
      await expect(page.getByText("Data provided by Discogs.")).toBeVisible();
      await expect
        .poll(
          async () =>
            page.evaluate(() => {
              const root = document.documentElement;
              const elements = Array.from(
                document.querySelectorAll(
                  "header, header nav a, header .tools, .playing .sleeve, .playing .disc, .playing .info, .playing footer, .playing .vinyl-source",
                ),
              );
              return {
                fits:
                  root.scrollWidth <= innerWidth + 1 &&
                  root.scrollHeight <= innerHeight + 1,
                outside: elements
                  .filter((el) => {
                    const r = el.getBoundingClientRect();
                    return (
                      r.x < -1 ||
                      r.y < -1 ||
                      r.right > innerWidth + 1 ||
                      r.bottom > innerHeight + 1
                    );
                  })
                  .map((el) => el.className || el.tagName),
              };
            }),
          { message: `${layout} should fit ${width} x ${height}` },
        )
        .toEqual({ fits: true, outside: [] });
    }
    const track = page.getByRole("link", { name: live.title, exact: true });
    await track.hover();
    await expect(track).toHaveCSS("text-decoration-line", "underline");
    await expect(track).toHaveCSS("opacity", "1");
    await page.mouse.move(0, 0);
    await expect(track).toHaveCSS("text-decoration-line", "none");
    await page.reload();
    await expect(chooser).toHaveValue("minimal");
    await expect(page.locator(".playing")).toHaveClass(
      "playing layout-minimal",
    );
    if (width === 1440) {
      const requests: string[] = [];
      await page.route(
        "https://api.spotify.com/v1/me/player/play",
        async (route) => {
          if (route.request().method() === "PUT")
            requests.push(route.request().postDataJSON().uris[0]);
          await route.fulfill({
            status: 204,
            headers: {
              "Access-Control-Allow-Origin": "*",
              "Access-Control-Allow-Methods": "PUT, OPTIONS",
              "Access-Control-Allow-Headers": "Authorization, Content-Type",
            },
          });
        },
      );
      await page.evaluate(
        ({ clientId }) =>
          sessionStorage.setItem(
            "groove.spotify.session",
            JSON.stringify({
              clientId,
              accessToken: "fixture-access",
              refreshToken: "fixture-refresh",
              expires: Date.now() + 600000,
            }),
          ),
        { clientId },
      );
      await page.reload();
      await expect(
        page.getByRole("button", { name: "Disconnect Spotify playback" }),
      ).toBeVisible();
      await page.getByRole("link", { name: live.title, exact: true }).click();
      await expect
        .poll(() => requests)
        .toEqual([`spotify:track:${spotify.track}`]);
      await expect(
        page.getByRole("button", { name: "Disconnect Spotify playback" }),
      ).toBeEnabled();
      await page.getByRole("link", { name: live.next, exact: true }).click();
      await expect
        .poll(() => requests)
        .toEqual([
          `spotify:track:${spotify.track}`,
          `spotify:track:${spotify.next}`,
        ]);
      await expect(
        page.getByRole("button", { name: "Disconnect Spotify playback" }),
      ).toBeEnabled();
      await page
        .getByRole("button", { name: "Disconnect Spotify playback" })
        .click();
      await expect(
        page.getByRole("button", { name: "Connect Spotify playback" }),
      ).toBeVisible();
    }
    await page.getByRole("link", { name: "Collection" }).click();
    await expect(page.locator(".player-screen")).toHaveCount(0);
    await expect(
      page.getByRole("heading", { name: "Collection" }),
    ).toBeVisible();
  });
}

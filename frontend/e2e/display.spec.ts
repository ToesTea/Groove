import { test, expect } from "@playwright/test";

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
    const summary = page.getByText("Playback details", { exact: true });
    await expect(summary).toBeVisible();
    await expect(
      page.getByText("Next track", { exact: true }),
    ).not.toBeVisible();
    await summary.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByText("Next track", { exact: true })).toBeVisible();
    await page.keyboard.press("Space");
    await expect(
      page.getByText("Next track", { exact: true }),
    ).not.toBeVisible();
    await expect(page.locator(".times")).toContainText("03:20");
    await expect(page.locator(".session-timers")).toBeVisible();
    await expect(page.locator(".session-timers")).toContainText("Session");
    await expect(page.locator(".session-timers")).toContainText("Flip in");
    await expect(page.locator(".metadata")).toContainText("Jazz");
    const group = page.locator(".wave g");
    const path = group.locator("path");
    await expect(path).toHaveAttribute("d", /M.*M/);
    const initial = await path.getAttribute("d");
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBeLessThanOrEqual(mobile ? 390 : 1440);
    await group.evaluate((el) => {
      const observer = new MutationObserver(() => {
        if (el.getAttribute("transform") !== "translate(0 0)")
          el.setAttribute("data-scrolled", "true");
      });
      observer.observe(el, {
        attributes: true,
        attributeFilter: ["transform"],
      });
    });
    socket!.send(JSON.stringify({ ...live, wave: next }));
    if (reducedMotion === "no-preference") {
      await expect(group).toHaveAttribute("transform", /translate\(-[1-9]/);
    }
    await expect(group).toHaveAttribute("transform", "translate(0 0)");
    await expect(path).not.toHaveAttribute("d", initial!);
    const final = await path.getAttribute("d");
    expect(final!.match(/M/g)).toHaveLength(150);
    if (reducedMotion === "reduce")
      await expect(group).not.toHaveAttribute("data-scrolled", "true");
    socket!.send(JSON.stringify({ ...live, wave: next }));
    await expect(group).toHaveAttribute("transform", "translate(0 0)");
    await expect(path).toHaveAttribute("d", final!);
    socket!.send(JSON.stringify({ ...live, wave: [] }));
    await expect(path).toHaveAttribute("d", "");
    socket!.send(JSON.stringify({ ...live, wave: first }));
    await expect(path).toHaveAttribute("d", initial!);
    socket!.send(JSON.stringify({ ...live, wave: next }));
    if (!mobile)
      await expect(group).toHaveAttribute("transform", /translate\(-[1-9]/);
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

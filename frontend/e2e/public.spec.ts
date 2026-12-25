import { test, expect } from "@playwright/test";
for (const [width, height] of [
  [1440, 900],
  [390, 844],
  [800, 480],
  [1280, 720],
]) {
  test("Visitor experience " + width, async ({ page }, info) => {
    await page.setViewportSize({ width, height });
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(String(e)));
    const socket = page.waitForEvent("websocket");
    await page.goto("/");
    await socket;
    await expect(page.getByText("Demo", { exact: true })).toBeVisible();
    await expect(page.getByRole("progressbar")).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    await page.waitForTimeout(600);
    await page.screenshot({
      path: info.outputPath("player.png"),
      fullPage: true,
    });
    const size = await page.evaluate(() => [
      document.documentElement.scrollWidth,
      document.documentElement.scrollHeight,
    ]);
    expect(size[0]).toBeLessThanOrEqual(width);
    if (width > 760) expect(size[1]).toBeLessThanOrEqual(height + 1);
    await page.getByLabel("Open visualizer").click();
    await page.getByLabel("Layout").selectOption("VU");
    await page.getByLabel("Exit visualizer").click();
    await page.getByRole("link", { name: "Collection" }).click();
    await page.getByPlaceholder("Find records or tracks").fill("Solar");
    await page.getByLabel("List view").click();
    await page
      .getByText("Solar Drift", { exact: true })
      .filter({ visible: true })
      .first()
      .click();
    await expect(page.getByText("Side B")).toBeVisible();
    await page.getByRole("link", { name: "History" }).click();
    await expect(page.locator(".event").first()).toBeVisible();
    await page.getByRole("link", { name: "Statistics" }).click();
    await page.getByLabel("Date range").selectOption("Last 30 days");
    await expect(page.locator(".calendar i")).toHaveCount(30);
    expect(errors).toEqual([]);
  });
}

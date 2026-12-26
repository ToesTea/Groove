import { test, expect } from "@playwright/test";
test("Owner creates a record and publishes authenticated metadata", async ({
  page,
  request,
}) => {
  const address = "http://127.0.0.1:8120";
  await page.goto(address + "/#/admin");
  await page.getByLabel("Password").fill(process.env.E2E_PASSWORD!);
  await page.getByText("Sign in").click();
  await page.getByLabel("Enable microphone").check();
  await page.getByLabel("Allow AudD sample uploads").check();
  await page.getByLabel("Share aggregated meters while playing").check();
  await page.getByText("Save settings").click();
  await expect(page.getByRole("status")).toContainText("Settings saved");
  await page.getByRole("button", { name: "Records", exact: true }).click();
  await page.getByLabel("Artist", { exact: true }).fill("Test Artist");
  await page.getByLabel("Album", { exact: true }).fill("Test Album");
  await page
    .getByLabel(/^Tracks/)
    .fill("A | Test track | 03:20\nB | Test two | 04:00");
  await page.getByLabel("Notes").fill("keep private");
  await page.getByText("Save record").click();
  await expect(page.getByRole("status")).toContainText("Record saved");
  const event = {
    boot: "a".repeat(32),
    seq: 1,
    state: "playing",
    match: { title: "Test track", artist: "Test Artist", position: 70 },
    wave: [2, 15, 23, 8],
    status: {},
  };
  const response = await request.post(address + "/api/pi/update", {
    headers: { authorization: "Bearer " + process.env.DEVICE_TOKEN },
    data: event,
  });
  expect(response.ok()).toBeTruthy();
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByText("Sign in")).toBeVisible();
  await page.getByText("Now Playing", { exact: true }).click();
  await expect(page.getByRole("heading", { name: "Test track" })).toBeVisible();
  await expect(page.getByRole("progressbar")).toHaveAttribute(
    "aria-valuemax",
    "200",
  );
  await expect(page.getByText("keep private")).toHaveCount(0);
  const bars = page.locator(".wave g path");
  await expect(bars).toHaveAttribute("d", /M.*M.*M.*M/);
  expect((await bars.getAttribute("d"))!.match(/M/g)).toHaveLength(4);
  await expect(page.getByLabel("Player layout")).toHaveValue("standard");
  await page.getByLabel("Player layout").selectOption("full");
  await expect(page.locator("footer")).toBeVisible();
  await expect(page.locator("footer")).toContainText("33⅓");
  await expect(page.locator("footer")).toContainText("01");
  await expect(page.locator("footer")).toContainText("~02:");
  await expect(page.locator(".times")).toContainText("03:20");
  const records = await request.get(address + "/api/records");
  expect(await records.text()).not.toContain("keep private");

  // A new identity without an offset must not display a made-up position.
  const missing = await request.post(address + "/api/pi/update", {
    headers: { authorization: "Bearer " + process.env.DEVICE_TOKEN },
    data: {
      ...event,
      seq: 2,
      match: { title: "Test two", artist: "Test Artist", position: null },
    },
  });
  expect(missing.ok()).toBeTruthy();
  await expect(page.getByRole("heading", { name: "Test two" })).toBeVisible();
  await expect(page.getByText("Position unknown")).toBeVisible();
  await expect(page.getByRole("progressbar")).not.toHaveAttribute(
    "aria-valuenow",
    /.+/,
  );
  const corrected = await request.post(address + "/api/pi/update", {
    headers: { authorization: "Bearer " + process.env.DEVICE_TOKEN },
    data: {
      ...event,
      seq: 3,
      match: { title: "Test two", artist: "Test Artist", position: 50 },
    },
  });
  expect(corrected.ok()).toBeTruthy();
  await expect(page.getByText("Position unknown")).toHaveCount(0);
  await expect(page.getByRole("progressbar")).toHaveAttribute(
    "aria-valuenow",
    /.+/,
  );
});

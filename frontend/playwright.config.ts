import { defineConfig } from "@playwright/test";
import { randomBytes } from "node:crypto";
process.env.E2E_PASSWORD ??= randomBytes(32).toString("hex");
process.env.DEVICE_TOKEN ??= randomBytes(32).toString("hex");
const python =
  process.platform === "win32"
    ? ".venv\\Scripts\\python.exe"
    : ".venv/bin/python";
export default defineConfig({
  webServer: [
    {
      command: python + " -m tests.owner_server",
      url: "http://127.0.0.1:8120/api/live",
      cwd: "..",
    },
    {
      command: python + " -m tests.owner_server --demo",
      url: "http://127.0.0.1:8119/api/live",
      cwd: "..",
    },
  ],
  testDir: "e2e",
  workers: 1,
  use: {
    baseURL: "http://127.0.0.1:8119",
    channel: process.platform === "win32" ? "msedge" : "chromium",
    trace: "retain-on-failure",
  },
});

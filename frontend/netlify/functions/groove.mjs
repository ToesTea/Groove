import { getStore } from "@netlify/blobs";
import { handle } from "../public-api.mjs";

// A verifier for a random 384-bit device token. The token exists only on the Pi.
const verifier =
  "e6a0000669451e2cb5a6717356185a3431dc02357085859aa983bf341c7c64d1";
export const config = { path: "/api/*" };

export default async function groove(request) {
  const store = getStore({ name: "groove-public-v1", consistency: "strong" });
  return handle(request, store, process.env.GROOVE_VERIFIER || verifier);
}

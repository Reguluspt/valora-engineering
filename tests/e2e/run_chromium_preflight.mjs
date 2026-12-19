import assert from "node:assert/strict";
import { startChromium } from "./chromium_startup.mjs";

const [browser, profile] = process.argv.slice(2);
assert.ok(browser && profile, "Expected the Chromium executable and runner temporary directory");

const session = await startChromium({ browser, profile });
assert.ok(await session.close(), "Chromium preflight process did not stop");
console.log(JSON.stringify({ chromiumPreflight: "PASS", ...session.startup }));

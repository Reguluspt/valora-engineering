import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { mkdtemp, realpath, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { PassThrough, Writable } from "node:stream";
import test from "node:test";
import { startChromium } from "./chromium_startup.mjs";

const protocol = {
  "Target.getTargets": { targetInfos: [{ type: "page", targetId: "initial" }] },
  "Browser.getVersion": { product: "Chrome/test" },
  "Target.attachToTarget": { sessionId: "test-session" },
};

async function fixture(t, outcomes) {
  const tmp = await realpath(tmpdir());
  const profile = await mkdtemp(join(tmp, "valora-startup-test-"));
  assert.equal(dirname(profile), tmp);
  t.after(() => rm(profile, { recursive: true, force: true }));
  const profiles = [];
  const commands = [];
  const diagnostics = [];
  function launch(_browser, args) {
    const outcome = outcomes[profiles.length];
    assert.ok(outcome, "Unexpected extra Chromium launch");
    profiles.push(args.find((arg) => arg.startsWith("--user-data-dir=")).slice("--user-data-dir=".length));
    const child = new EventEmitter();
    const stderr = new PassThrough();
    const output = new PassThrough();
    function exit(code, signal = null) {
      stderr.end();
      output.end();
      child.emit("exit", code, signal);
      child.emit("close", code, signal);
    }
    const input = new Writable({
      write(chunk, _encoding, done) {
        const { id, method } = JSON.parse(chunk.toString().slice(0, -1));
        commands.push(method);
        queueMicrotask(() => {
          if (method === "Target.getTargets" && outcome.silent) return;
          if (method === "Target.getTargets" && outcome.exit) {
            if (outcome.stderr) stderr.write(outcome.stderr);
            exit(outcome.exit);
            return;
          }
          const message = method === outcome.reject
            ? { id, error: { message: "synthetic rejection" } }
            : { id, result: protocol[method] ?? {} };
          output.write(JSON.stringify(message) + "\0");
          if (method === "Browser.close") exit(0);
        });
        done();
      },
    });
    Object.assign(child, {
      pid: profiles.length,
      stderr,
      stdio: [null, null, stderr, input, output],
      kill(signal = "SIGTERM") { queueMicrotask(() => exit(null, signal)); },
    });
    return child;
  }
  return {
    profiles, commands, diagnostics,
    start: () => startChromium({ browser: "fixture-browser", profile }, {
      launch, timeoutMs: 50, report: (details) => diagnostics.push(details),
    }),
  };
}

test("a healthy startup performs the real CDP handshake and closes", async (t) => {
  const f = await fixture(t, [{}]);
  const browser = await f.start();
  assert.equal(browser.startup.attempts, 1);
  assert.equal(browser.startup.product, "Chrome/test");
  assert.deepEqual(f.commands, [
    "Target.getTargets", "Browser.getVersion", "Target.attachToTarget",
    "Page.bringToFront", "Emulation.setFocusEmulationEnabled",
  ]);
  assert.ok(await browser.close());
  assert.deepEqual(f.diagnostics, []);
});

test("early process exit is diagnosed and retries with a new profile", async (t) => {
  const f = await fixture(t, [{ exit: 23, stderr: "pthread_create: Resource temporarily unavailable (11)" }, {}]);
  const browser = await f.start();
  assert.equal(browser.startup.attempts, 2);
  assert.equal(new Set(f.profiles).size, 2);
  assert.equal(dirname(f.profiles[0]), dirname(f.profiles[1]));
  assert.deepEqual(f.diagnostics[0].processExit, { code: 23, signal: null });
  assert.deepEqual(f.diagnostics[0].stderrTags, ["thread_limits"]);
  assert.equal(f.diagnostics[0].retry, true);
  assert.ok(await browser.close());
});

test("two startup timeouts record two attempts and stop before navigation", async (t) => {
  const f = await fixture(t, [{ silent: true }, { silent: true }]);
  await assert.rejects(f.start(), /timed out on Target.getTargets/);
  assert.equal(new Set(f.profiles).size, 2);
  assert.deepEqual(f.diagnostics.map(({ retry }) => retry), [true, false]);
  assert.deepEqual(f.commands, ["Target.getTargets", "Target.getTargets"]);
});

test("sandbox configuration failure stops immediately and raw stderr stays private", async (t) => {
  const f = await fixture(t, [{
    exit: 25,
    stderr: "No usable sandbox! https://invalid.test/?token=fixture-sensitive-value",
  }]);
  await assert.rejects(f.start(), /Chromium exited/);
  assert.deepEqual(f.diagnostics[0].stderrTags, ["sandbox_unavailable"]);
  assert.doesNotMatch(JSON.stringify(f.diagnostics), /https|fixture-sensitive-value/);
  assert.equal(f.diagnostics[0].retry, false);
  assert.equal(f.profiles.length, 1);
});

test("Chrome namespace sandbox errors are not transient startup failures", async (t) => {
  const f = await fixture(t, [{
    exit: 82,
    stderr: "Failed to move to new namespace: PID namespaces supported, but failed: errno = Operation not permitted",
  }]);
  await assert.rejects(f.start(), /Chromium exited/);
  assert.deepEqual(f.diagnostics[0].stderrTags, ["sandbox_unavailable"]);
  assert.equal(f.diagnostics[0].retry, false);
  assert.equal(f.profiles.length, 1);
});

test("a DevTools protocol rejection during startup is not retried", async (t) => {
  const f = await fixture(t, [{ reject: "Target.attachToTarget" }]);
  await assert.rejects(f.start(), /Chromium rejected Target.attachToTarget/);
  assert.equal(f.diagnostics[0].reason, "protocol_error");
  assert.equal(f.profiles.length, 1);
});

test("navigation failure stays in the original browser session", async (t) => {
  const f = await fixture(t, [{ reject: "Page.navigate" }]);
  const browser = await f.start();
  try {
    await assert.rejects(browser.page("Page.navigate", { url: "about:blank" }), /Chromium rejected Page.navigate/);
    assert.equal(f.profiles.length, 1);
    assert.deepEqual(f.diagnostics, []);
  } finally {
    assert.ok(await browser.close());
  }
});

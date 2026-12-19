import { spawn } from "node:child_process";
import { appendFileSync, readFileSync } from "node:fs";
import { mkdtemp } from "node:fs/promises";
import { availableParallelism, freemem, platform } from "node:os";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";

const startupDeadlineMs = 12_000;
const stderrLimit = 8_192;
const knownDiagnostics = [
  ["sandbox_unavailable", /no usable sandbox|running as root without --no-sandbox|failed to move to new namespace/i],
  ["shared_library_unavailable", /error while loading shared libraries/i],
  ["debugging_pipe_unavailable", /remote debugging pipe file descriptors are not open/i],
  ["display_unavailable", /missing x server or .display/i],
  ["launch_permission_denied", /(?:failed to launch|zygote|exec).*permission denied/i],
  ["thread_limits", /pthread_create.*resource temporarily unavailable|error creating thread.*resource temporarily unavailable/i],
  ["memory_pressure", /out of memory|cannot allocate memory/i],
  ["dbus_connect", /failed to connect to the bus/i],
];
const configurationErrors = new Set([
  "sandbox_unavailable", "shared_library_unavailable", "debugging_pipe_unavailable",
  "display_unavailable", "launch_permission_denied",
]);
const retryableErrors = new Set(["timeout", "pipe_closed", "process_exit", "resource_exhausted", "page_missing"]);

function failure(code, message, method) {
  return Object.assign(new Error(message), { code, method });
}

function readSystemFile(path) {
  try {
    return readFileSync(path, "utf8").trim();
  } catch {
    return null;
  }
}

function resourceSnapshot() {
  const os = platform();
  const resources = { os, availableCpus: availableParallelism(), freeMemoryMiB: Math.round(freemem() / 1_048_576) };
  if (os !== "linux") return resources;

  const unified = readSystemFile("/proc/self/cgroup")?.split("\n").find((line) => line.startsWith("0::"));
  if (!unified) return resources;
  const relative = unified.slice(3).split("/");
  if (relative.includes("..")) return resources;
  const cgroup = join("/sys/fs/cgroup", ...relative);
  const counters = ["pids.current", "pids.max", "pids.events", "memory.events"];
  const values = Object.fromEntries(counters.flatMap((key) => {
    const data = readSystemFile(join(cgroup, key));
    return data !== null && /^(?:max|\d+|[a-z_]+ \d+(?:\n[a-z_]+ \d+)*)$/.test(data) ? [[key, data]] : [];
  }));
  return { ...resources, cgroup: values };
}

function reportStartup(details) {
  const line = "[chromium-startup] " + JSON.stringify(details);
  console.error(line);
  if (process.env.GITHUB_STEP_SUMMARY) {
    try {
      appendFileSync(process.env.GITHUB_STEP_SUMMARY, line + "\n");
    } catch {
      // Stderr remains available if the runner summary is unavailable.
    }
  }
}

function connect(browser, profile, office, launch) {
  const started = performance.now();
  const child = launch(browser, [
    ...(office ? ["--incognito"] : ["--headless=new"]),
    "--remote-debugging-pipe", "--user-data-dir=" + profile,
    "--no-first-run", "--no-default-browser-check", "--disable-background-networking", "--disable-extensions",
    "--disable-default-apps", "--disable-component-update",
    "--window-size=1440,1000", "about:blank",
  ], { stdio: ["ignore", "ignore", "pipe", "pipe", "pipe"], windowsHide: !office });
  const input = child.stdio[3];
  const output = child.stdio[4];
  const pending = new Map();
  const stderrTags = new Set();
  let serial = 0;
  let frame = Buffer.alloc(0);
  let stderrTail = "";
  let firstResponseMs = null;
  let processExit = null;
  let channelFailure;
  let hadStderr = false;
  let streamsClosed = false;
  let browserReady = false;
  let pcError = null;
  let terminationRequested = false;

  function rejectPending(error) {
    channelFailure ??= error;
    for (const request of pending.values()) {
      clearTimeout(request.timeout);
      request.reject(channelFailure);
    }
    pending.clear();
  }

  child.stderr.on("data", (chunk) => {
    const text = stderrTail + chunk.toString();
    hadStderr = true;
    for (const [key, pattern] of knownDiagnostics) {
      if (pattern.test(text)) stderrTags.add(key);
    }
    stderrTail = text.slice(-stderrLimit);
  });
  child.stderr.on("error", () => { hadStderr = true; });
  child.on("error", (error) => {
    pcError = /^[A-Z][A-Z0-9_]+$/.test(error.code) ? error.code : null;
    const transient = ["EAGAIN", "ENOMEM", "EMFILE", "ENFILE"].includes(pcError);
    rejectPending(failure(transient ? "resource_exhausted" : "spawn_error", "Chromium process could not be started"));
  });
  child.once("exit", (code, signal) => {
    processExit = { code, signal };
    rejectPending(failure("process_exit", "Chromium exited while a DevTools response was pending"));
  });
  const closed = new Promise((resolve) => child.once("close", () => {
    streamsClosed = true;
    resolve();
  }));
  function closePipe() {
    rejectPending(failure("pipe_closed", "Chromium DevTools pipe closed"));
  }
  input.on("error", closePipe);
  output.on("error", closePipe);
  output.on("end", closePipe);
  output.on("data", (chunk) => {
    frame = Buffer.concat([frame, chunk]);
    for (let end = frame.indexOf(0); end >= 0; end = frame.indexOf(0)) {
      let response;
      try {
        response = JSON.parse(frame.subarray(0, end));
      } catch {
        rejectPending(failure("protocol_error", "Chromium sent an invalid DevTools frame"));
        return;
      }
      frame = frame.subarray(end + 1);
      const request = pending.get(response?.id);
      if (!request) continue;
      firstResponseMs ??= Math.round(performance.now() - started);
      pending.delete(response.id);
      clearTimeout(request.timeout);
      if (response.error) request.reject(failure("protocol_error", "Chromium rejected " + request.method, request.method));
      else request.resolve(response.result);
    }
  });

  function send(method, params = {}, sessionId, timeoutMs = startupDeadlineMs) {
    if (channelFailure) return Promise.reject(channelFailure);
    return new Promise((resolve, reject) => {
      const id = ++serial;
      const timeout = setTimeout(() => {
        pending.delete(id);
        reject(failure("timeout", "Chromium timed out on " + method, method));
      }, timeoutMs);
      pending.set(id, { method, resolve, reject, timeout });
      input.write(JSON.stringify({ id, method, params, sessionId }) + "\0");
    });
  }

  async function close() {
    if (!streamsClosed && child.pid && !processExit) {
      if (browserReady && !channelFailure) {
        await Promise.race([send("Browser.close", {}, undefined, 750).catch(() => {}), closed]);
        await Promise.race([closed, delay(750, undefined, { ref: false })]);
      } else if (channelFailure) {
        // The read pipe can close before Node delivers the process exit event.
        await Promise.race([closed, delay(150, undefined, { ref: false })]);
      }
      if (!processExit && !streamsClosed) {
        terminationRequested = true;
        child.kill();
      }
    }
    await Promise.race([closed, delay(1_000, undefined, { ref: false })]);
    if (!processExit && !streamsClosed && child.pid) {
      terminationRequested = true;
      child.kill("SIGKILL");
      await Promise.race([closed, delay(1_000, undefined, { ref: false })]);
    }
    rejectPending(failure("pipe_closed", "Chromium DevTools session was closed"));
    return streamsClosed || Boolean(processExit) || !child.pid;
  }

  function diagnostic() {
    return {
      pid: child.pid ?? null,
      durationMs: Math.round(performance.now() - started),
      firstResponseMs,
      processExit,
      spawnErrorCode: pcError,
      stderrTags: [...stderrTags].sort(),
      hadStderr,
      terminationRequested,
    };
  }

  async function ready(timeoutMs) {
    const request = (method, params, sessionId) => {
      const remaining = timeoutMs - (performance.now() - started);
      if (remaining <= 0) throw failure("timeout", "Chromium startup deadline reached before " + method, method);
      return send(method, params, sessionId, remaining);
    };
    const { targetInfos } = await request("Target.getTargets");
    const target = targetInfos.find(({ type }) => type === "page");
    if (!target) throw failure("page_missing", "Chromium did not expose an initial page");
    const { product } = await request("Browser.getVersion");
    const { sessionId } = await request("Target.attachToTarget", { targetId: target.targetId, flatten: true });
    await request("Page.bringToFront", {}, sessionId);
    await request("Emulation.setFocusEmulationEnabled", { enabled: true }, sessionId);
    browserReady = true;
    return {
      send, close, page: (method, params) => send(method, params, sessionId),
      startup: { product, firstResponseMs, durationMs: Math.round(performance.now() - started) },
    };
  }

  return { close, diagnostic, ready };
}

export async function startChromium({ browser, profile, office = false }, {
  launch = spawn,
  timeoutMs = startupDeadlineMs,
  report = reportStartup,
} = {}) {
  for (const attempt of [1, 2]) {
    const directory = await mkdtemp(join(profile, "nccq-chromium-"));
    const channel = connect(browser, directory, office, launch);
    try {
      const session = await channel.ready(timeoutMs);
      return { ...session, startup: { ...session.startup, attempts: attempt } };
    } catch (error) {
      const atFailure = channel.diagnostic();
      const resources = resourceSnapshot();
      const stopped = await channel.close();
      const afterClose = channel.diagnostic();
      const reason = error.code === "pipe_closed" && afterClose.processExit && !afterClose.terminationRequested
        ? "process_exit"
        : error.code ?? "invalid_startup_response";
      const retry = attempt === 1 && stopped && retryableErrors.has(reason) &&
        !afterClose.stderrTags.some((tag) => configurationErrors.has(tag));
      report({
        attempt, reason, retry, command: error.method ?? null,
        ...atFailure, exitAfterCleanup: afterClose.processExit, cleanupConfirmed: stopped,
        cleanupTerminationRequested: afterClose.terminationRequested,
        stderrTags: afterClose.stderrTags, hadStderr: afterClose.hadStderr, resources,
      });
      if (!retry) throw error;
    }
  }
}

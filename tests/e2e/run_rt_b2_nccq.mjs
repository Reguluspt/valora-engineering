import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { setTimeout as delay } from "node:timers/promises";

const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const input = JSON.parse(Buffer.concat(chunks));
assert.match(input.origin, /^http:\/\/127\.0\.0\.1:4672\d$/);
assert.ok(input.browser && input.profile && input.login && input.target);

const browser = spawn(input.browser, [
  ...(input.office ? ["--incognito"] : ["--headless=new"]), "--remote-debugging-pipe", `--user-data-dir=${input.profile}`,
  "--no-first-run", "--no-default-browser-check", "--disable-background-networking", "--disable-extensions",
  "--disable-default-apps", "--disable-component-update",
  "--window-size=1440,1000", "about:blank",
], { stdio: ["ignore", "ignore", "ignore", "pipe", "pipe"], windowsHide: !input.office });

const pending = new Map();
let serial = 0;
let frame = Buffer.alloc(0);
browser.stdio[4].on("data", (chunk) => {
  frame = Buffer.concat([frame, chunk]);
  for (let end = frame.indexOf(0); end >= 0; end = frame.indexOf(0)) {
    const response = JSON.parse(frame.subarray(0, end));
    frame = frame.subarray(end + 1);
    const request = pending.get(response.id);
    if (!request) continue;
    pending.delete(response.id);
    clearTimeout(request.timeout);
    if (response.error) request.reject(new Error(`Chromium rejected ${request.method}`));
    else request.resolve(response.result);
  }
});
browser.on("error", (error) => {
  for (const request of pending.values()) request.reject(error);
});
browser.stdio[3].on("error", () => { /* Process exit is reported by pending calls and cleanup. */ });

function send(method, params = {}, sessionId) {
  return new Promise((resolve, reject) => {
    const id = ++serial;
    const timeout = setTimeout(() => { pending.delete(id); reject(new Error(`Chromium timed out on ${method}`)); }, 12_000);
    pending.set(id, { method, resolve, reject, timeout });
    browser.stdio[3].write(`${JSON.stringify({ id, method, params, sessionId })}\0`);
  });
}

async function eventually(check, description) {
  for (let index = 0; index < 140; index += 1) {
    if (await check()) return;
    await delay(100);
  }
  throw new Error(description);
}

const editCells = 'td[data-row-id][data-slot-id]';
const cellNumbers = `${editCells} .nccq-amount`;

try {
  const { targetInfos } = await send("Target.getTargets");
  const target = targetInfos.find((page) => page.type === "page");
  assert.ok(target);
  const { sessionId } = await send("Target.attachToTarget", { targetId: target.targetId, flatten: true });
  const page = (method, params) => send(method, params, sessionId);
  await page("Page.bringToFront");
  await page("Emulation.setFocusEmulationEnabled", { enabled: true });
  async function evaluate(fn, ...args) {
    const response = await page("Runtime.evaluate", {
      expression: `(${fn.toString()})(...${JSON.stringify(args)})`, returnByValue: true, awaitPromise: true,
    });
    if (response.exceptionDetails) throw new Error("NCCQ browser expression failed");
    return response.result.value;
  }
  async function button(label) {
    assert.ok(await evaluate((text) => {
      const target = [...document.querySelectorAll("button")].find((node) => node.textContent.trim() === text);
      if (!target || target.disabled) return false;
      target.click();
      return true;
    }, label), `Button unavailable (${label})`);
  }
  const amounts = () => evaluate((selector) => [...document.querySelectorAll(selector)].map((node) => node.textContent), cellNumbers);
  async function key(key, code, windowsVirtualKeyCode, modifiers = 0) {
    for (const type of ["rawKeyDown", "keyUp"]) await page("Input.dispatchKeyEvent", { type, key, code, windowsVirtualKeyCode, modifiers });
  }
  async function paste() {
    assert.ok(await evaluate((selector) => {
      const first = document.querySelector(selector);
      if (!first) return false;
      window.nccqTestPaste = null;
      document.addEventListener("paste", (event) => {
        const html = event.clipboardData.getData("text/html");
        const inert = document.createElement("template");
        inert.innerHTML = html;
        window.nccqTestPaste = { trusted: event.isTrusted, types: [...event.clipboardData.types],
          textLength: event.clipboardData.getData("text/plain").length, htmlLength: html.length,
          tags: [...new Set(Array.from(inert.content.querySelectorAll("*"), (node) => node.tagName))],
          officeLinks: Array.from(inert.content.querySelectorAll("link"), (node) => ({
            rel: node.getAttribute("rel"), scheme: (node.getAttribute("href") || "").match(/^\w*:/)?.[0] || "relative",
          })),
          attributes: [...new Set(Array.from(inert.content.querySelectorAll("*"), (node) => Array.from(node.attributes, (attr) => attr.name)).flat())] };
      }, { capture: true, once: true });
      first.click();
      return document.activeElement === first;
    }, editCells));
    await key("v", "KeyV", 86, 2);
  }

  await page("Page.navigate", { url: `${input.origin}/_nccq/` });
  await eventually(() => evaluate(() => !!document.querySelector('input[name="organization_slug"]')), "Browser login did not load");
  await evaluate((login) => {
    for (const name of ["organization_slug", "email", "password"]) {
      document.querySelector(`input[name="${name}"]`).value = login[name];
    }
    document.querySelector("form").requestSubmit();
  }, input.login);
  await eventually(async () => (await amounts()).length === input.target.rows * 3, "The exact proposal grid did not load");
  assert.equal(await evaluate(() => document.querySelector('[role="grid"]').getAttribute("aria-multiselectable")), "true");
  assert.equal(await evaluate(() => document.querySelectorAll('td[aria-readonly="true"]').length), input.target.rows * 6);
  await button("Tự điền ô trống");
  await eventually(async () => (await amounts()).every((amount) => /^\d+$/.test(amount)), "Historical and automatic prices did not persist");
  const fromOwners = await amounts();
  assert.ok(input.target.historical.every((price) => fromOwners.includes(price)));
  const modes = input.office === "both" || (input.office && input.target.rows === 150) ? ["excel", "word"] : [input.office || null];
  if (!input.office) {
    await send("Browser.grantPermissions", { origin: input.origin, permissions: ["clipboardReadWrite", "clipboardSanitizedWrite"] });
  }
  const clipboardProofs = [];
  let expected = fromOwners;
  for (const mode of modes) {
    const base = { excel: 700, word: 1300 }[mode] ?? 300;
    const rows = Array.from({ length: input.target.rows }, (_, row) => Array.from({ length: 3 }, (_, column) => String(base + row * 3 + column)));
    let finishOffice = () => {};
    if (mode) {
      finishOffice = await readOfficeClipboard(mode, rows);
    } else {
      const clipboard = await evaluate(async (values) => {
        try {
          await navigator.clipboard.writeText(values.map((row) => row.join("\t")).join("\n"));
          return { written: true };
        } catch (error) { return { written: false, error: error.name, focused: document.hasFocus() }; }
      }, rows);
      assert.deepEqual(clipboard, { written: true });
    }
    try {
      await paste();
      try {
        await eventually(async () => (await amounts())[0] === rows[0][0], "Native Chromium paste did not apply the expected rectangle");
      } catch (failure) {
        const details = await evaluate(() => ({ ready: document.hasFocus(), paste: window.nccqTestPaste,
          status: document.querySelector(".nccq-grid [role='status']")?.textContent || null }));
        throw new Error(`${failure.message} (${JSON.stringify(details)})`);
      }
    } finally { await finishOffice(); }
    const observed = await evaluate(() => window.nccqTestPaste);
    assert.equal(observed?.trusted, true);
    assert.ok(observed.types.includes("text/plain"));
    if (mode) assert.ok(observed.types.includes("text/html"));
    assert.deepEqual(await amounts(), rows.flat());
    await key("z", "KeyZ", 90, 2);
    assert.deepEqual(await amounts(), expected);
    await key("y", "KeyY", 89, 2);
    expected = rows.flat();
    assert.deepEqual(await amounts(), expected);
    await button("Lưu giá đề xuất");
    await eventually(() => evaluate(() => !![...document.querySelectorAll("button")].find((node) => node.textContent.trim() === "Lưu giá đề xuất")?.disabled),
      "The command did not leave the edit buffer");
    await eventually(() => evaluate(() => document.querySelector(".nccq-preparation")?.getAttribute("aria-busy") === "false"), "Save did not finish");
    assert.ok(await evaluate((selector) => [...document.querySelectorAll(`${selector} small`)].every((node) => node.textContent === "Thủ công"), editCells));
    await page("Page.reload", { ignoreCache: true });
    await eventually(async () => (await amounts()).length === expected.length, "The persisted proposal did not reload");
    assert.deepEqual(await amounts(), expected);
    clipboardProofs.push({ office: mode, clipboard_types: observed.types, clipboard_event_trusted: observed.trusted, cells: expected.length });
  }

  const snapshot = await evaluate(async (authority) => {
    const first = document.querySelector("td[data-slot-id]");
    const group = document.querySelector('[role="tabpanel"]').id.replace("nccq-panel-", "");
    const response = await fetch(`/_nccq/api/${authority.project}/snapshot/${group}/${first.dataset.slotId}?session=${authority.session}`);
    return response.ok ? await response.json() : { status: response.status };
  }, input.target);
  assert.equal(snapshot.actual_coverage, 0);
  assert.match(snapshot.snapshot_sha256, /^[0-9a-f]{64}$/);
  assert.deepEqual(snapshot.lines.map((line) => line.proposal.amount_vnd), expected.filter((_, index) => index % 3 === 0));
  console.log(JSON.stringify({ source: input.sha, tree: input.tree, chromium: true, rows: input.target.rows, clipboards: clipboardProofs,
    persisted_cells: expected.length, actual_coverage: snapshot.actual_coverage, snapshot_sha256: snapshot.snapshot_sha256 }));
} finally {
  if (browser.exitCode === null && browser.pid) {
    const exited = once(browser, "exit");
    try { await Promise.race([send("Browser.close"), exited]); } catch { browser.kill(); }
    await Promise.race([exited, delay(1500)]);
    if (browser.exitCode === null) browser.kill();
  }
  for (const request of pending.values()) clearTimeout(request.timeout);
}

async function readOfficeClipboard(kind, rows) {
  assert.equal(process.platform, "win32");
  assert.ok(kind === "excel" || kind === "word");
  const payload = Buffer.from(JSON.stringify(rows), "utf8").toString("base64");
  const script = `
$ErrorActionPreference = 'Stop'
$rows = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('${payload}')) | ConvertFrom-Json
$kind = '${kind}'
$type = if ($kind -eq 'excel') { 'Excel.Application' } else { 'Word.Application' }
$processName = if ($kind -eq 'excel') { 'EXCEL' } else { 'WINWORD' }
$before = @(Get-Process -Name $processName -ErrorAction SilentlyContinue | ForEach-Object Id)
$app = New-Object -ComObject $type
$document = $null
$private = $false
try {
  $workers = @(Get-Process -Name $processName -ErrorAction Stop | Where-Object { $_.Id -notin $before })
  $count = if ($kind -eq 'excel') { $app.Workbooks.Count } else { $app.Documents.Count }
  if ($workers.Count -ne 1 -or $workers[0].SessionId -ne (Get-Process -Id $PID).SessionId -or $count -ne 0) {
    throw 'Private native Office instance is unavailable'
  }
  $private = $true
  $app.Visible = $true
  if ($kind -eq 'excel') {
    $document = $app.Workbooks.Add()
    $sheet = $document.Worksheets.Item(1)
    $values = New-Object 'object[,]' $rows.Count,3
    for ($row = 0; $row -lt $rows.Count; $row++) {
      for ($column = 0; $column -lt 3; $column++) { $values[$row,$column] = $rows[$row][$column] }
    }
    $range = $sheet.Range('A1', ('C' + $rows.Count))
    $range.Value2 = $values
    [void]$range.Copy()
  } else {
    $document = $app.Documents.Add()
    $table = $document.Tables.Add($document.Range(), $rows.Count, 3)
    for ($row = 0; $row -lt $rows.Count; $row++) {
      for ($column = 0; $column -lt 3; $column++) { $table.Cell($row + 1, $column + 1).Range.Text = $rows[$row][$column] }
    }
    [void]$table.Range.Copy()
  }
  [Console]::Out.WriteLine('COPIED')
  [Console]::Out.Flush()
  [void][Console]::ReadLine()
} finally {
  if ($document) { [void]$document.Close(0) }
  if ($private) {
    $remaining = if ($kind -eq 'excel') { $app.Workbooks.Count } else { $app.Documents.Count }
    if ($remaining -eq 0) { [void]$app.Quit() }
  }
  [void][Runtime.InteropServices.Marshal]::ReleaseComObject($app)
}
`;
  const office = spawn("powershell.exe", ["-NoProfile", "-STA", "-NonInteractive", "-EncodedCommand", Buffer.from(script, "utf16le").toString("base64")],
    { stdio: ["pipe", "pipe", "ignore"], windowsHide: true });
  const exited = once(office, "exit");
  try {
    const [bytes] = await Promise.race([once(office.stdout, "data"), exited.then(() => { throw new Error("Native Office did not copy the synthetic table"); }),
      delay(30_000, undefined, { ref: false }).then(() => { throw new Error("Native Office copy or consent is pending"); })]);
    assert.match(bytes.toString(), /COPIED/);
    await send("Target.activateTarget", { targetId: (await send("Target.getTargets")).targetInfos.find((target) => target.type === "page").targetId });
    // Office still owns delayed-rendering clipboard formats while the browser pastes.
    return async () => {
      office.stdin.end("complete\n");
      const [code] = await exited;
      assert.equal(code, 0, "Native Office session did not close its synthetic document");
    };
  } catch (error) {
    office.stdin.end("complete\n");
    throw error;
  }
}

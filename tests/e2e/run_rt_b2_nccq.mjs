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
  await evaluate((selector) => document.querySelector(selector).click(), editCells);
  await key("ArrowRight", "ArrowRight", 39);
  assert.equal(await evaluate((selector) => [...document.querySelectorAll(selector)].indexOf(document.activeElement), editCells), 1);
  await key("ArrowDown", "ArrowDown", 40, 8);
  assert.equal(await evaluate((selector) => [...document.querySelectorAll(selector)].indexOf(document.activeElement), editCells), 4);
  assert.equal(await evaluate((selector) => document.querySelectorAll(`${selector}[aria-selected="true"]`).length, editCells), 2);
  await key("Tab", "Tab", 9);
  assert.equal(await evaluate((selector) => [...document.querySelectorAll(selector)].indexOf(document.activeElement), editCells), 5);
  await key("Tab", "Tab", 9, 8);
  assert.equal(await evaluate((selector) => [...document.querySelectorAll(selector)].indexOf(document.activeElement), editCells), 4);
  await key("F2", "F2", 113);
  assert.equal(await evaluate(() => document.activeElement.tagName), "INPUT");
  await key("a", "KeyA", 65, 2);
  await page("Input.insertText", { text: "987" });
  await key("Escape", "Escape", 27);
  assert.deepEqual(await amounts(), fromOwners);
  assert.equal(await evaluate((selector) => [...document.querySelectorAll(selector)].indexOf(document.activeElement), editCells), 4);
  await key("Enter", "Enter", 13);
  await key("a", "KeyA", 65, 2);
  await page("Input.insertText", { text: "876" });
  await key("Enter", "Enter", 13);
  assert.equal((await amounts())[4], "876");
  assert.equal(await evaluate((selector) => [...document.querySelectorAll(selector)].indexOf(document.activeElement), editCells), 7);
  assert.equal(await evaluate(() => [...document.querySelectorAll("button")].find(node => node.textContent === "Tự điền ô trống")?.disabled), true);
  await key("z", "KeyZ", 90, 2);
  assert.deepEqual(await amounts(), fromOwners);
  await key("Delete", "Delete", 46);
  assert.equal((await amounts())[7], "—");
  await key("z", "KeyZ", 90, 2);
  assert.deepEqual(await amounts(), fromOwners);
  const copied = await evaluate(() => {
    const clipboardData = new DataTransfer();
    document.activeElement.dispatchEvent(new ClipboardEvent("copy", { bubbles: true, cancelable: true, clipboardData }));
    return clipboardData.getData("text/plain");
  });
  assert.equal(copied, fromOwners[7]);
  await button("Thủ công");
  assert.equal(await evaluate(() => [...document.querySelectorAll("button")].some(node => node.textContent === "Tự điền ô trống")), false);
  await button("Tự động");

  const oneCell = "<table><tr><td>901</td></tr></table>";
  const badHtml = [
    ["rowspan", '<table><tr><td rowspan="2">901</td></tr></table>'],
    ["colspan", '<table><tr><td colspan="2">901</td></tr></table>'],
    ["header", "<table><thead><tr><th>901</th></tr></thead><tr><td>902</td></tr></table>"],
    ["active-element", `<script type="text/plain"></script>${oneCell}`],
    ["formula", '<table><tr><td x:fmla="=1+1">901</td></tr></table>'],
    ["css-url", `<style>td { background: url("#synthetic"); }</style>${oneCell}`],
    ["css-expression", '<table><tr><td style="width:expression(1)">901</td></tr></table>'],
    ["meta-refresh", `<meta http-equiv="refresh" content="0">${oneCell}`],
    ["two-tables", oneCell + oneCell],
    ["inside-office-link", '<table><tr><td><link rel="file-list" href="file:///synthetic.xml">901</td></tr></table>'],
    ["unsupported-link", `<link rel="stylesheet" href="file:///synthetic.css">${oneCell}`],
  ];
  async function deliverHtml(html, selector = editCells) {
    await evaluate((payload, targetSelector) => {
      const cell = document.querySelector(targetSelector);
      const clipboardData = new DataTransfer();
      clipboardData.setData("text/html", payload);
      clipboardData.setData("text/plain", "999");
      cell.click();
      cell.dispatchEvent(new ClipboardEvent("paste", { bubbles: true, cancelable: true, clipboardData }));
    }, html, selector);
  }
  for (const [name, html] of badHtml) {
    await deliverHtml(html);
    assert.deepEqual(await amounts(), fromOwners, `Invalid Word HTML changed the draft (${name})`);
  }
  await deliverHtml(oneCell, 'td[aria-readonly="true"]');
  assert.deepEqual(await amounts(), fromOwners, "An official field accepted clipboard input");
  await deliverHtml('<link rel="file-list" href="file:///synthetic.xml">' + oneCell);
  assert.equal((await amounts())[0], "901");
  await key("z", "KeyZ", 90, 2);
  assert.deepEqual(await amounts(), fromOwners);
  await deliverHtml("<table><tr><td>901</td><td>902</td><td>903</td></tr><tr><td>904</td><td>905</td><td>906</td></tr></table>");
  assert.deepEqual((await amounts()).slice(0, 7), ["901", "902", "903", "904", "905", "906", fromOwners[6]]);
  await key("z", "KeyZ", 90, 2);
  assert.deepEqual(await amounts(), fromOwners);
  await evaluate((selector) => {
    const cell = document.querySelector(selector);
    const clipboardData = new DataTransfer();
    clipboardData.setData("text/plain", "911\t912\t913\n914\t915\t916");
    cell.dispatchEvent(new ClipboardEvent("paste", { bubbles: true, cancelable: true, clipboardData }));
  }, editCells);
  assert.deepEqual((await amounts()).slice(0, 7), ["911", "912", "913", "914", "915", "916", fromOwners[6]]);
  await key("z", "KeyZ", 90, 2);
  assert.deepEqual(await amounts(), fromOwners);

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
  await deliverHtml(oneCell);
  assert.equal((await amounts())[0], "901");
  const revoked = await evaluate(async () => {
    const csrf = document.cookie.split("; ").find(cookie => cookie.startsWith("XSRF-TOKEN="))?.slice("XSRF-TOKEN=".length);
    const response = await fetch("/api/v1/auth/logout", {
      method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": decodeURIComponent(csrf ?? "") }, body: "{}",
    });
    return response.status;
  });
  assert.equal(revoked, 200);
  await button("Lưu giá đề xuất");
  await eventually(() => evaluate(() => !document.querySelector('[role="grid"]')
    && document.querySelector(".nccq-preparation")?.textContent.includes("Phiên hoặc quyền truy cập hiện không khả dụng.")),
  "The grid stayed available after session revocation");
  assert.equal(await evaluate(() => Object.keys(sessionStorage).filter(key => key.startsWith("valora:nccq:r2:"))
    .map(key => JSON.parse(sessionStorage.getItem(key)))
    .some(state => state.pending === null && Object.values(state.buffers).some(buffer => Object.keys(buffer.edits).length > 0))), true);
  await button("Tải lại");
  await eventually(() => evaluate(() => !document.querySelector('[role="grid"]')
    && document.querySelector(".nccq-preparation")?.getAttribute("aria-busy") === "false"), "Reload exposed a revoked grid");
  console.log(JSON.stringify({ source: input.sha, tree: input.tree, chromium: true, rows: input.target.rows, clipboards: clipboardProofs,
    rejected_word_html: badHtml.map(([name]) => name), keyboard_range_focus_mode: true, logout_revocation: true,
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

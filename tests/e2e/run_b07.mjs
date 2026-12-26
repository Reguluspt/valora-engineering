import assert from "node:assert/strict";
import { writeFile } from "node:fs/promises";
import { setTimeout as delay } from "node:timers/promises";
import { startChromium } from "./chromium_startup.mjs";

const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const input = JSON.parse(Buffer.concat(chunks));
const loopback = /^http:\/\/127\.0\.0\.1:([1-9][0-9]{0,4})$/.exec(input.origin);
assert.ok(loopback && Number(loopback[1]) <= 65535, "Expected an exact IPv4 loopback origin");
assert.ok([3, 150].includes(input.rows));

const browser = await startChromium(input);
const { page } = browser;
try {
  async function evaluate(fn, ...args) {
    const result = await page("Runtime.evaluate", {
      expression: `(${fn.toString()})(...${JSON.stringify(args)})`, returnByValue: true, awaitPromise: true,
    });
    assert.ok(!result.exceptionDetails, "The synthetic page could not evaluate the interaction");
    return result.result.value;
  }

  async function poll(check, message) {
    const deadline = Date.now() + 90_000;
    while (Date.now() < deadline) {
      const result = await check();
      if (result) return result;
      await delay(75);
    }
    assert.fail(message);
  }

  for (const cookie of input.cookies) {
    const result = await page("Network.setCookie", { ...cookie, url: input.origin, sameSite: "Strict" });
    assert.ok(result.success, "Could not bind the synthetic browser session");
  }

  await page("Page.navigate", { url: input.origin });
  await poll(() => evaluate(n => document.querySelectorAll("tbody input").length === n, input.rows), "No B07 grid");
  const entered = { ...input.prices, ...input.thresholds };
  await evaluate(prices => {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
    for (const row of document.querySelectorAll("tbody tr")) {
      const cell = row.querySelector("input");
      const id = row.querySelector("[data-line]").dataset.line;
      setter.call(cell, prices[id]);
      cell.dispatchEvent(new Event("input", {bubbles:true}));
    }
  }, entered);
  async function press(key, windowsVirtualKeyCode) {
    for (const type of ["keyDown", "keyUp"]) {
      const text = type === "keyDown" && key === "Enter" ? "\r" : undefined;
      await page("Input.dispatchKeyEvent", { type, key, code: key, windowsVirtualKeyCode, text });
    }
  }
  async function typeFirst(value) {
    await evaluate(() => document.querySelector("tbody input").select());
    await page("Input.insertText", { text: value });
    await press("Tab", 9);
    assert.ok(await evaluate(() => document.activeElement === document.querySelectorAll("tbody input")[1]));
  }
  async function submit() {
    await evaluate(() => document.querySelector("button").focus());
    await press("Enter", 13);
  }
  const first = await evaluate(() => document.querySelector("[data-line]").dataset.line);
  await typeFirst("999999999999999999");
  await submit();
  await poll(() => evaluate(() => document.querySelector("[role=alert]")?.innerText.includes("Chưa lưu")),
    "Expected a rejected edit");
  assert.ok(await evaluate((prices, firstId) => [...document.querySelectorAll("tbody tr")].every(row => {
    const id = row.querySelector("[data-line]").dataset.line;
    return row.querySelector("input").value === (id === firstId ? "999999999999999999" : prices[id]);
  }), entered, first));
  await typeFirst(entered[first]);
  await submit();
  await poll(() => evaluate(() => document.querySelector("[role=alert]")?.innerText.includes("Chưa rõ")), "Missing recovery action");
  const notice = await evaluate(() => document.querySelector("[role=alert]").innerText);
  assert.match(notice, /Chưa rõ/);
  await evaluate(() => document.querySelector("button").click());
  await poll(() => evaluate(() => !!document.querySelector("[data-receipt]")), "Missing receipt");
  await evaluate(() => document.querySelector("button").click());
  await poll(() => evaluate(n => document.querySelectorAll("[data-reference]").length === n, input.rows), "No references");
  assert.ok(await evaluate(prices => [...document.querySelectorAll("[data-reference]")].every(row =>
    row.querySelector("strong").innerText.replace(/[^0-9]/g,"") === prices[row.dataset.reference]), input.prices));
  assert.ok(await evaluate(() => [...document.querySelectorAll("[data-reference]")].every((row, i) =>
    row.dataset.reference === document.querySelectorAll("tbody tr")[i].querySelector("[data-line]").dataset.line &&
    row.innerText.startsWith(document.querySelectorAll("tbody th")[i].innerText))));
  const shot = await page("Page.captureScreenshot", {format:"png"});
  await writeFile(input.profile + ".png", Buffer.from(shot.data,"base64"));
  console.log(JSON.stringify({rows:input.rows, recovered:true, prices:true, keyboard:true, preservedAfter4xx:true, thresholds: Object.keys(input.thresholds).length}));
} finally {
  assert.ok(await browser.close(), "The isolated Chromium process did not close");
}

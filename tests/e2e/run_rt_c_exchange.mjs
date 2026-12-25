import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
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
    const deadline = Date.now() + 15_000;
    while (Date.now() < deadline) {
      const result = await check();
      if (result) return result;
      await delay(75);
    }
    assert.fail(message);
  }

  async function call(path, body, { status = 200, csrf = true } = {}) {
    await evaluate((attempt) => {
      document.querySelector("#attempt").value = JSON.stringify(attempt);
      document.querySelector("button").click();
    }, { path, body, csrf });
    const result = await poll(() => evaluate(() => {
      const value = document.querySelector("#outcome").textContent;
      return value ? JSON.parse(value) : null;
    }), `No browser outcome for ${path}`);
    assert.equal(result.status, status, `${path} returned ${JSON.stringify(result.body)}`);
    return result.body;
  }

  const command = (action, fields = {}) => ({
    action, command_id: randomUUID(), token: input.token, ...fields,
  });
  await page("Page.navigate", { url: input.origin });
  await poll(() => evaluate(() => !!document.querySelector("form")), "The synthetic browser page did not load");
  await call("/exchange", undefined, { status: 401 });
  for (const cookie of input.cookies) {
    const result = await page("Network.setCookie", { ...cookie, url: input.origin, sameSite: "Strict" });
    assert.ok(result.success, "Could not bind the synthetic browser session");
  }
  await call(`/receipts/${randomUUID()}`, undefined, { status: 404 });
  const initial = await call("/exchange");
  assert.equal(initial.next_action, "AcceptDocumentRevision");
  assert.equal(initial.actual_coverage, 0);
  const acceptance = command("AcceptDocumentRevision", { candidate: input.candidate, acknowledged: true });
  await call("/commands", acceptance, { status: 403, csrf: false });
  const accepted = await call("/commands", acceptance);
  assert.equal(accepted.next_action, "RecordSent");
  const send = command("RecordSent", { accepted_receipt_id: accepted.receipt_id, acknowledged: true });
  const sent = await call("/commands", send);
  assert.equal(sent.next_action, "AdmitActual");
  const returned = await call(`/fixture-return/${send.command_id}`, {});
  const awaitingAdmission = await call("/exchange");
  assert.equal(awaitingAdmission.next_action, "AdmitActual");
  assert.equal(awaitingAdmission.actual_coverage, 0);
  assert.deepEqual(await call("/commands", acceptance), { ...accepted, replayed: true });
  assert.deepEqual(await call("/commands", send), { ...sent, replayed: true });
  const admission = command("AdmitActual", { sent_receipt_id: sent.receipt_id, returned });
  const admitted = await call("/commands", admission);
  assert.equal(admitted.next_action, "ConfirmActual");
  assert.equal((await call("/exchange")).actual_coverage, 0);

  const confirm = command("ConfirmActual", { admitted_receipt_id: admitted.receipt_id, acknowledged: true });
  const unknown = await call("/commands", confirm, { status: 503 });
  assert.equal(unknown.detail.error_code, "synthetic_response_lost_after_commit");
  const committed = await call(`/receipts/${confirm.command_id}`);
  assert.equal(committed.original_actual_coverage, input.rows);
  const current = await call("/exchange");
  assert.equal(current.next_action, "REVIEW_GROUP_COVERAGE");
  assert.equal(current.actual_coverage, input.rows);
  assert.equal(new Set(current.current_lines).size, input.rows);

  const replacement = await call("/fixture-advance", {});
  assert.equal(returned.document_id, replacement.document_id);
  assert.notEqual(returned.revision_id, replacement.revision_id);
  assert.notEqual(returned.sha256, replacement.sha256);
  const stale = await call("/exchange");
  assert.equal(stale.next_action, "REVIEW_RETURN_CUSTODY");
  assert.equal(stale.actual_coverage, 0);
  assert.equal(stale.can_withdraw, true);
  assert.deepEqual(await call(`/receipts/${confirm.command_id}`), committed);
  const denied = await call("/commands", confirm, { status: 409 });
  assert.equal(denied.detail.error_code, "rt_c_current_revision_required");
  assert.deepEqual(await call("/commands", acceptance), { ...accepted, replayed: true });
  assert.deepEqual(await call("/commands", send), { ...sent, replayed: true });

  const withdrawal = { command_id: randomUUID(), confirmed_receipt_id: committed.receipt_id, acknowledged: true };
  await call("/withdraw", withdrawal, { status: 403, csrf: false });
  const withdrawn = await call("/withdraw", withdrawal);
  assert.equal(withdrawn.stage, "WithdrawActual");
  assert.deepEqual(await call("/withdraw", withdrawal), withdrawn);
  const final = await call("/exchange");
  assert.equal(final.next_action, "EXCHANGE_WITHDRAWN");
  assert.equal(final.actual_coverage, 0);
  assert.deepEqual(await call(`/receipts/${confirm.command_id}`), committed);
  assert.deepEqual(await call(`/receipts/${withdrawal.command_id}`), withdrawn);
  console.log(JSON.stringify({
    rows: input.rows, chromium: browser.startup, confirmed_coverage: current.actual_coverage,
    held_coverage: stale.actual_coverage, final_coverage: final.actual_coverage,
    confirmed_receipt: committed.receipt_id, confirmed_receipt_sha256: committed.receipt_sha256,
    withdrawn_receipt: withdrawn.receipt_id, withdrawn_receipt_sha256: withdrawn.receipt_sha256,
    original_return_revision: returned.revision_id, original_return_sha256: returned.sha256,
    replacement_return_revision: replacement.revision_id, replacement_return_sha256: replacement.sha256,
    next_action_with_pending_return: awaitingAdmission.next_action, early_replays_without_return: true,
    unknown_outcome_recovered: true, stale_retry_denied: true, csrf_denied: true, signed_in_required: true,
  }));
} finally {
  assert.ok(await browser.close(), "The isolated Chromium process did not close");
}

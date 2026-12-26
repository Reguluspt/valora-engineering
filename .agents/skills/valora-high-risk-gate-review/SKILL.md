---
name: valora-high-risk-gate-review
description: Dispatch and verify independent native review on one frozen Valora High, Product or Security candidate, then record the PM Gate verdict.
---

# High-risk Gate Review

[Apply P05–P06 before dispatch and at collection](../../../docs/plan/VALORA_PM_OPERATING_PLAYBOOK_V1.md#evidence-and-findings). Check the same source and evidence manifest on both sides. Separate direct checks, receipts and historical evidence. Keep each native verdict, reproduce material findings where feasible and record the Gate Owner’s independent reasoning.

1. Verify live authority, Local Saturation, frozen base/HEAD/tree and the explicit path/hash manifest. Check the required CI and review order for the task. Use immutable source and raw evidence for the required Antigravity reviewer; keep stricter active task contracts.
2. Verify the exact available reviewer models and permission route under [CODEX §10.1](../../../CODEX.md#101-responsibilities) and the [native reviewer preflight](../../../docs/plan/VALORA_PM_OPERATING_PLAYBOOK_V1.md#native-reviewer-permission-preflight-po-decision-2026-12-02). Start a separate native session for each required reviewer, honor actual consent and preserve authorized tool autonomy. Provide each reviewer the whole candidate assignment and keep conclusions independent. Checkpoint the session/window, model, permission route, HEAD/tree and evidence locations. Hand off monitoring under [GOV-01](../../../docs/plan/VALORA_AGENT_OPERATING_PROTOCOL_V2.md#async-ci-and-failure-classification).
3. At resume verify actual substantive native finals and before/after integrity. Missing or empty final, unavailable required model or wrong identity leaves INCOMPLETE. Keep a valid review on the same HEAD and continue only the missing review. Group duplicate causes after collection and retain the original findings from each lane. Adjudicate material findings with evidence.
4. Require exact-head CI SUCCESS, applicable local checks and zero unresolved material findings before Gate PASS. If a correction changes HEAD, renew required review and CI. Record PASS, PASS WITH REQUIRED FIXES, FAIL or INCOMPLETE under the [Gate checklist](../../../docs/templates/VALORA_GATE_REVIEW_CHECKLIST.md).

Stop at the Gate verdict. Preserve Draft on an incomplete or unauthorized transition. For authorized integration only, use [integration closeout](../valora-integration-closeout/SKILL.md).

After verifying Engineering authority, an authorized task may consult procedure `valora-high-risk-gate-review` under the [Operations contract](../../../docs/plan/VALORA_OPERATIONS_CONTRACT.md#select-an-exact-release). Use this Engineering entrypoint when the pinned procedure cannot be verified.

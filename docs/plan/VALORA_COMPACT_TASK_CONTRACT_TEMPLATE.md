# VALORA Compact Task Contract

**Lifecycle/status:** CURRENT SUPPORTING TASK-CONTRACT TEMPLATE — 2026-10-04.
**Authority role:** Developer task preparation/execution support only; not product, domain, runtime or deployment authority. Live CODEX, permanent guardrails, accepted scoped authority and the assigned task govern. No product/runtime dependency or new permission is created.

Supporting template for the [Agent Operating Protocol v2](VALORA_AGENT_OPERATING_PROTOCOL_V2.md). Both delivery modes use the contract, session bootstrap and compact [OpenViking policy](VALORA_OPENVIKING_OPERATING_PROFILE_V1.md#mcp-usage-block). For a real transfer, use the complete [model-prefixed handoff](../../.agents/skills/valora-dev-handoff/SKILL.md). Keep permanent authority in the linked sources.

## TASK ID
`<ID>`

## OBJECTIVE
`<One bounded outcome>`

## BASELINE + exact CI
`<branch>` at `<40-character SHA>`; `<CI run/number>` = SUCCESS on that SHA. Name predecessor state.

## RISK TIER
`Low | Medium | High/Product/Security` — `<reason>`; for Medium, state whether one independent review is materially useful.

## AUTHORITY CONTRACT
`<Named governing CODEX/task authority sections and task-specific invariant delta; preserve domain/security/tenant/audit/idempotency/human gates without recopying permanent policy>`

## DELIVERY AND PERMISSIONS

`<contract version, source decision, DIRECT | TRANSFER, recipient, receipt/evidence>`

Record exact task permissions for resources, source changes, Git commits, push, Draft PR, review and integration separately. Include the authorized worktree, Git common dir, branch, state/evidence store and exclusions. A transfer records the complete prompt and any prior checkpoint. Direct delivery records the receiving role and accepted task delta.

## MODEL AND COST

`<requested and observed model/effort, reason, escalation, catalog evidence, budget/unit, usage source and measurement window>`

Use the [model and subagent policy](VALORA_AGENT_OPERATING_PROTOCOL_V2.md#model-subagent-and-cost-policy). Record each delegation's ID, parent ID, immutable input identity, read-only scope, status, output, verification and aggregate-usage disposition. Describe fallback for optional routes and the stop condition for required routes. Record UNKNOWN when measurement is unavailable.

## V4.1 CONTINUITY AND EXACT IDENTIFIERS

Record the primary Desktop UUID, current reasoning route, task / feature / roadmap / decision references, prerequisite and successor boundary. Name the approved single implementation writer, worker model, run ID, assignment and receipt paths, evidence root, exact identifiers with independently verified values and sources, time and usage budget. At handoff verify checkpoint version/hash and actual Git/CI/PR state. A local OpenCode dispatch requires completed dispatch turn and verified scope, then end the turn. Apply the automation only after its certification. GOV-01 continues for review and CI.

## TASK-SPECIFIC REFERENCES
`<Exact document sections, code paths and tests needed for this task>`

## SELECTED SKILLS / AVAILABILITY

Send the [TASK START report](VALORA_PM_OPERATING_PLAYBOOK_V1.md#report-templates) before implementation. Record stage, Matt Pocock fit and exceptions, OpenCode USE / PARTIAL / NO with reason, model, owner, allowed paths, handoff checks and STOP. Announce later additions before use.

`NONE | <skill name> — <purpose> — <source/commit> — <OPTIONAL/REQUIRED> — <FILES_INSTALLED_ONLY/DISCOVERED/CONTENT_LOADED/UNAVAILABLE/POLICY_BLOCKED> — <fallback>`

Gate Owner selects only skills relevant to this task using [Task-scoped Codex skill routing](VALORA_AGENT_OPERATING_PROTOCOL_V2.md#task-scoped-codex-skill-routing-po-decision-2026-11-03). Codex records what was **actually discovered/used**; file installation is not activation proof. Missing an optional skill never waives the normal checks or blocks otherwise authorized implementation. A required skill absent at execution needs Gate Owner disposition. Do not bypass tool execution policy, install or update more skills, or modify product design based on an external skill.

## FRONTEND ARCHITECTURE APPLICABILITY
`N/A | APPLIES` — `<scope-based reason>`

Set APPLIES when scope touches `frontend/**`, React presentation, tokens/theme/shared UI, feature components, screens/pages or a React/native or browser-side native bridge adapter. Named authority MUST include [Frontend Architecture Rule](../architecture/VALORA_FRONTEND_ARCHITECTURE_RULE.md); ACCEPTANCE selects applicable checks from its frontend PR checklist, not every item mechanically. TESTS remain task/risk based. Unrelated backend, worker, DB/migration, server-deployment and unrelated docs-only work is N/A.

## ALLOWED SCOPE
`<Files or bounded subsystem; expected behavior>`

## FORBIDDEN SCOPE
`<Explicit exclusions, including later product gates>`

## LOCAL-FIRST WORK PACKAGE
`<Dedicated worktree + branch; one coherent authority/capability boundary; bounded outcome; reviewed local checkpoints within commit authorization; T0/T1/selective T2 edit-loop checks; risk/contract-driven T3; GitHub final integration/certification>`

## PARALLELISM / INTEGRATION SERIALIZATION
`<Separable path/authority ownership and dependencies, or no parallel work; serialize final freeze/review/CI if another merge can stale evidence; name shared workflow/process/schema/API/RBAC/selector/root-config boundaries>`

## ACCEPTANCE
`<Observable outcomes and evidence>`

## TESTS
`<T0/T1/T2/T3 as risk requires; T4 exact-head PR CI and applicable post-merge exact-main CI>`

## STOP CONDITIONS
`<Baseline mismatch, missing authority, conflicting invariant, scope expansion or prerequisite failure; pre-freeze fetch origin, compare baseline, return BASELINE_DRIFT before reviewer/full CI if changed>`

## TASK_STATE

For local PostgreSQL include [P04 run identity and evidence](VALORA_PM_OPERATING_PLAYBOOK_V1.md#local-postgresql). At each PO decision stop record [P10–P12](VALORA_PM_OPERATING_PLAYBOOK_V1.md#decision-stops) with the next risk, model and effort recommendation, OpenCode role, measured context or UNKNOWN, session choice and rationale.
Record at interruption and material transitions in the authorized task store, targeting approximately 150–250 tokens. Use the [checkpoint schema and helper](../../.agents/skills/valora-session-handoff/references/continuity.md#cơ-chế-local), and revalidate SHA/CI on resume. For pending CI or native reviews, include exact run/URL/SHA/attempt or session/window/HEAD/tree, evidence/result paths, state, PO monitoring owner and next authorized action under [PO-owned monitoring and resume](VALORA_AGENT_OPERATING_PROTOCOL_V2.md#async-ci-and-failure-classification). Hand off monitoring and end the turn; PO notification triggers verification, not PASS. Do not include secrets or persist volatile state to durable memory.

**SESSION REBASELINE:** On a fresh session or [material checkpoint](VALORA_AGENT_OPERATING_PROTOCOL_V2.md#gate-owner-session-startup-and-rebaseline), check live main, CODEX blob, exact CI, current Issue/PR/gate/task and worktree, conflicts and next authorized action; output `PROJECT AUTHORITY READY: YES/NO` before issuing the contract.

This example is a complete helper input for `Tasks/VALORA-TASK-EXAMPLE/TASK_STATE.json`. Use the same `task_id` in `Management/ACTIVE_TASK.json` and provide `Management/COST_LEDGER.csv` with its required header. Replace the illustrative decision and Git values with verified task evidence before use.

```json
{
  "task_id": "VALORA-TASK-EXAMPLE",
  "checked_at": "2026-10-04T10:00:00+00:00",
  "contract": {"version": "1", "reference": "task-private contract"},
  "authority": {"decision": "task-private PO decision reference"},
  "git": {
    "baseline_sha": "d283c690b9f014833fa5c98e1125939351966b81",
    "baseline_ci": "#527 SUCCESS",
    "branch": "codex/example",
    "head_sha": "d283c690b9f014833fa5c98e1125939351966b81"
  },
  "delivery": {"mode": "DIRECT", "receipt": "task-private receipt"},
  "model": {"requested": "gpt-6.2-sol", "effort": "high", "observed_usage": "UNKNOWN"},
  "phase": "implement",
  "checks": {"T0": "pending", "T4": "pending"},
  "evidence": [],
  "pending": ["T0 verification"],
  "blocker": [],
  "agents": [],
  "lessons": [],
  "next": "Verify the bounded change",
  "stop": "PM Gate Review before integration"
}
```

## CLOSEOUT
Report selected/used skills and availability, including `NOT VERIFIED` and fallback. Record observed model/effort, usage source, count disposition, timing, GitHub writes and required evidence separately. Skill use supplies no product test PASS.

Target approximately 300–500 tokens for Low/Medium and 500–800 for High/Security: task ID, baseline, files changed, policy/behavior changed, raw checks, limitations, local/remote HEAD, Draft PR/CI and `READY FOR GATE REVIEW: YES/NO`. Freeze one clean HEAD after the pre-freeze checks; required reviews and exact-head CI must certify that SHA. Gate Owner owns authorized Ready/expected-head guarded squash and exact-main certification. Ideal one final exact-head PR CI + one exact-main CI is a target; material findings justify renewed evidence.

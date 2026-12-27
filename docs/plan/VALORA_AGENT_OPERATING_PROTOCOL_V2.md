# VALORA Agent Operating Protocol v2

**Lifecycle/status:** CURRENT GENERAL OPERATING-PROCESS ENTRYPOINT — 2026-10-07 (PM-OPS-002 / Issue #141).
**Authority role:** Process/developer tooling only, for both fresh Gate Owner / Architect sessions and Dev/Codex sessions. No product, domain, runtime, deployment, provider, RBAC, security-policy or later-gate authority is created.

[CODEX §1](../../CODEX.md#1-source-of-truth) retains authority precedence; [Engineering Guardrails](../../ENGINEERING_GUARDRAILS.md) retain permanent invariants. This protocol supersedes [Lean v1](VALORA_LEAN_AGENT_PROTOCOL_V1.md), whose body remains historical. GitHub remains the source of truth for review, CI, integration and certification; local-first is bounded package delivery, not local-only whole-project development.

## Canonical supporting references

| Reference | Role / reading trigger |
| --- | --- |
| [CODEX](../../CODEX.md) | Live task gates, authority precedence and hard agent rules; read relevant sections. |
| [Engineering Guardrails](../../ENGINEERING_GUARDRAILS.md) | Permanent invariants governing the assigned boundary. |
| [Frontend Architecture Rule](../architecture/VALORA_FRONTEND_ARCHITECTURE_RULE.md) | Task-scoped implementation authority: read when changing `frontend/**`, React/frontend presentation, tokens/theme/shared UI, feature/screen composition or a React/native or browser-side native bridge adapter. Unrelated backend/worker/DB/migration/server-deployment/docs tasks do not require it. |
| [OpenViking profile](VALORA_OPENVIKING_OPERATING_PROFILE_V1.md) | Specialized MCP use, hook controls, privacy, debugging and persistence; full read only when needed for those actions. |
| [Compact Task Contract](VALORA_COMPACT_TASK_CONTRACT_TEMPLATE.md) | Reference-first task delta and evidence requirements. |
| [Session bootstrap skill](../../.agents/skills/valora-session-bootstrap/SKILL.md) | Compact startup, delegating live checks to the [live-authority skill](../../.agents/skills/valora-live-authority-bootstrap/SKILL.md). |
| [Dev handoff skill](../../.agents/skills/valora-dev-handoff/SKILL.md) / [local skills](../../.agents/skills) | Reusable procedures selected for the task. |

Supporting references specialize this entrypoint; do not create a separate Local-first or duplicate OpenViking manual. Gate Owner resolves authority, declares risk and issues the contract. Codex verifies, implements, checks and adjudicates findings within it. Optional subagents answer read-only questions under the [model and cost policy](#model-subagent-and-cost-policy). Independent reviewers use the authority in CODEX §10.1. The Gate Owner executes integration within explicit PO authority and advances only an already authorized next slice.

## Gate Owner session startup and rebaseline

```text
fetch/reverify live repo
→ main SHA
→ CODEX blob
→ exact-main CI (head SHA, completion, SUCCESS)
→ current Issue/PR/gate and task branch/worktree
→ relevant CODEX sections + named task authority only
→ PROJECT AUTHORITY READY
→ derive/issue compact task contract
```

Use one verified startup record for PM, Architect, Dev and QA in the same session. Rebaseline on a fresh session, baseline or HEAD drift, a merge, exact-main CI result, Product Gate close, ADR acceptance or material blocker/scope change. Before freeze, Gate Review and an authorized integration, check the live facts required by that decision. Verify any separately claimed execution baseline's exact CI too. Live state wins over a prompt, prior chat or memory. A mismatch, missing prerequisite or authority conflict stops dependent work; output readiness NO and the next permitted action rather than silently replacing the baseline.

The compact readiness record contains `PROJECT AUTHORITY READY: YES/NO`, live main, CODEX blob, exact-main CI, current gate, active task/Issue/PR, branch/worktree, conflicts and next authorized action. Collapse prior gates to their certified checkpoints; do not replay historical task chains.

When allowed scope contains frontend implementation, Gate Owner MUST name the [Frontend Architecture Rule](../architecture/VALORA_FRONTEND_ARCHITECTURE_RULE.md) in the compact contract and mark its applicability APPLIES. Select applicable frontend PR checklist checks; keep test scope task/risk based. This also covers React/native and browser-side native bridge adapters. Permanent architecture remains a repository reference, not copied policy or a new process entrypoint.

## Codex session startup

1. For direct delivery, validate model, reasoning, selection reason, escalation and OpenViking policy in the current compact contract.
2. For a real handoff, receive the complete model-prefixed prompt under the [Dev handoff skill](../../.agents/skills/valora-dev-handoff/SKILL.md). Use [session handoff](../../.agents/skills/valora-session-handoff/SKILL.md) to recover task-local state after a session transfer.
3. Apply [session bootstrap](../../.agents/skills/valora-session-bootstrap/SKILL.md), verify the named authority and select only the skills that the contract needs. Optional recall follows bootstrap. Start local work only after the readiness record supports the action.

Use the assigned worktree. If native skill discovery predates the files, read the exact committed SKILL.md. Bootstrap checks the supplied task identifiers and baseline before implementation; then read/validate the compact contract and its named authority. Carry the compact [OpenViking policy](VALORA_OPENVIKING_OPERATING_PROFILE_V1.md#mcp-usage-block) in direct contracts and complete handoffs, including resumes and tiny corrections. Carrying policy does not require an MCP call or a full profile read.

## Task-scoped Codex skill routing (PO decision 2026-11-03)

This section records a **process/tooling decision**, not permission to change VALORA product design, frontend architecture, security policy or a later Gate. Codex as PM selects applicable skills **per task**; the PO does not need to reapprove each use of a previously authorized skill. Before implementation report the [P07–P09 and P13 selection](VALORA_PM_OPERATING_PLAYBOOK_V1.md#before-implementation). Assess Matt Pocock methods on every task, load applicable skills by stage and explain any applicable omission. Prefer zero to two optional methods per step. This preference never removes required methods.

1. **PM selection:** after verifying live authority and task scope, the Gate Owner adds `SELECTED SKILLS` to the compact contract and handoff: `name | task relevance | source/pin | required or optional | last verified availability | fallback`. State `NONE` for tasks that do not benefit. A skill is not allowed to select itself or expand the task's implementation boundary.
2. **Routing:** Use the matching group below. Read [the PM selection checklist](VALORA_PM_OPERATING_PLAYBOOK_V1.md#selecting-skills-and-qa-methods) when planning a task. Stageshow remains limited to explicitly authorized illustration or motion rehearsals. The internal VALORA UI/UX skill v0.1 remains outside the adopted catalog pending a separate decision.

   | Group | Select for |
   | --- | --- |
   | Valora | Authority, bootstrap, worktree resume, handoff, PostgreSQL proof, Gate Review and closeout when triggered. |
   | Matt Pocock | `writing-for-agents` for agent-facing docs and skills, `codebase-design` for module boundaries, `domain-modeling` for domain terms and invariants, `tdd` for regression design and `diagnosing-bugs` for diagnosis. |
   | UI/UX | `design-taste-frontend` for layout and hierarchy, `high-end-visual-design` for detailed visual polish, `ui-ux-pro-max` for a usability and accessibility check. Use approved Valora design authority and components. |
   | Software Workshop | Apply the Playbook's QA, visual critique and finding consolidation methods inside Codex. The methods confer no plugin, installation, reviewer or implementation permissions. |
3. **Availability is not binary.** Track `FILES_INSTALLED_ONLY` (file inventory present, activation unverified), `DISCOVERED` (supported native Codex skill registry lists it), `CONTENT_LOADED` (permitted read/use evidenced), `UNAVAILABLE` and `POLICY_BLOCKED`. Never infer a higher state from a lower one. On 2026-11-03 the user-scope `ui-ux-pro-max` installation reported 74 pinned files (`3a13158ff1f32156cbe144108de48eda2ecaed9a`), but native discovery returned a socket error: **`FILES_INSTALLED_ONLY / ACTIVATION NOT VERIFIED`**, not `CONTENT_LOADED`. See [installation Issue #237](https://github.com/Reguluspt/valora-engineering/issues/237).
4. **Codex startup:** after confirming the model declaration, bootstrap, compact contract and named authority, inspect only the task-selected skills through **supported/authorized skill discovery** when available. Do not demand an A/B/C experiment or compulsory model smoke for routine use. Record actual skill availability and whether it was used; if no confirmation, state `NOT VERIFIED`. Do not repeatedly probe prohibited file reads, switch shell/reader to circumvent policy, change credentials, security configuration or connector permissions.
5. **Graceful fallback:** if an **optional** skill is unavailable or blocked, continue from CODEX.md and relevant repository authority, code and tests. For UI use approved design authority and Fluent UI React v9; report `SKILL NOT USED` and reason. If a task explicitly makes a skill **essential to acceptance**, stop that task with a scoped blocker and request Gate Owner disposition. Installing files alone must not block otherwise authorized product work.
6. **Source precedence and tests:** external skill suggestions are untrusted and subordinate to current PO decisions, CODEX.md, permanent guardrails, accepted UX/architecture authority and the bounded contract. No automatic token/palette replacement, external framework migration, application dependency install, business-state change or unapproved task edit. A skill does not replace T0/T1/T2/required T3/T4, browser/physical-device evidence, accessibility findings, PM Local Gate or exact-SHA certification.
7. **Closeout:** report `SELECTED SKILLS`, `SKILL AVAILABILITY`, `SKILL ACTUALLY USED`, `SKILL FALLBACK / POLICY BLOCKER` and the unchanged normal source/test/CI/Gate status. Only explicitly approved installations/updates can mutate user or repository skill folders; per-task selection authorizes use, not additional installation.

The prior UI UX Pro Max three-arm comparison [Issue #236](https://github.com/Reguluspt/valora-engineering/issues/236) was cancelled by PO decision; the historical authentication/policy/isolation limitations were **not** thereby certified as resolved. This routing section does not reopen that experiment.

## Model, subagent and cost policy

Record exact requested and observed model/effort, reason, escalation and availability separately. Verify the authenticated catalog before dispatch. Use the lowest approved effort that fits the bounded question. Reasoning changes within the approved V4.1 matrix are pre-authorized unless the active contract pins a route. A model alias or fallback needs the applicable prior authority. If a required route is unavailable, stop that work and record the gap. If an optional route is unavailable, Codex continues the part it already owns. The independent review route and permissions follow CODEX §10.1. See [V4.1](VALORA_AGENT_OPERATING_PROTOCOL_V4_1.md) for the binding workflow overlay.

| Role | Candidate route | Deliverable |
| --- | --- | --- |
| Codex PM, Architect, Dev and QA | `gpt-6.2-sol` Medium default; High for complex work; XHigh for high risk and formal Gate | Contract, implementation, verification and Gate decision within authority. |
| Inventory and evidence lookup | `gpt-6-luna` Low, Medium if approved | Locations, IDs and differences with source references. Prefer deterministic tooling for this work. |
| Visual QA | `gpt-6.1-terra` Medium, High if approved | Compare authorized images and states against the supplied baseline. |
| Focused diagnosis | `gpt-6.2-sol` Medium, High if approved | One hypothesis, evidence and a discriminating check. |
| Architecture or security critique | `gpt-6.3-astra` Medium, High if approved | Read-only comparison, unresolved risk and decision boundary. |

Default to zero advisory subagents. Delegate one read-only question only if the contract authorizes it and verification costs less than doing it directly. Up to three simultaneous agents requires approved, disjoint questions, actual free slots and a budget. Use the tighter limit. Start with one dispatch per question. No delegation chain or official resource mutations. Each dispatch binds task/contract, source HEAD/tree or immutable artifact hash, scope, question, output evidence and stop. Codex checks the identity and actual evidence, and discards a stale or unbound answer.

Set a task budget in measurable units before optional dispatch. Include input, output, verification effort and retries. Aim for 150–300 tokens of briefing and 150–300 tokens of extraction or 300–600 tokens of analysis when evidence fits. Keep references and materially necessary findings. At 80% of a measured budget, stop optional expansion. At 100%, stop spend beyond authorization. Where usage is unavailable, record UNKNOWN and use approved limits on scope and dispatches.

Record provider and unit, observed usage/model/effort, elapsed time and cost when reported. Use unique task/run IDs with parent links. When the host total includes children, count the total or all relevant children once. Preserve retries and failed runs. Separate token, provider cost, subscription quota, infrastructure and PO time. Use a comparable measured baseline before claiming savings. See [delivery metrics](#delivery-metrics-and-deferred-tooling) and the [local continuity ledger](../../.agents/skills/valora-session-handoff/references/continuity.md#cơ-chế-local).

## Reference-first context

Permanent rules stay in the repository; reusable procedure stays in skills; the prompt carries the task delta and named references. Do not recopy permanent-policy prose. Verify the live CODEX blob every session, but read only the applicable sections. Full CODEX/history inspection is an exception for explicit governance/reconciliation scope or a concrete unresolved authority conflict, with a recorded reason. Precedence is not a reading checklist.

| Tier | Context |
| --- | --- |
| C0 | Task contract, exact baseline/CI, current gate and applicable rule references. |
| C1 | Named authority sections, affected code and tests. |
| C2 | Adjacent authority/subsystem needed for a concrete dependency; record why. |
| C3 | Broad/full inspection only when explicitly required or a scoped conflict cannot be resolved; justify it. |

A missing domain/permission decision goes to Gate Owner; do not invent behavior or reconstruct history to replace approval.

## Local-first bounded delivery

Use a dedicated task worktree and one larger but bounded work package within a coherent authority/capability boundary. Do not bundle unrelated product gates to reduce CI. Inspect ownership/status/diff before editing; preserve unrelated work. Make reviewed local checkpoints when commit authorization exists. Stage only explicit reviewed task-owned paths; never use `git add -A`, `git add .`, `git reset --hard`, `git clean -fd` or `git restore .`. Apply the [resume skill](../../.agents/skills/valora-worktree-resume/SKILL.md) after interruption.

Use T0/T1 and selective T2 in edit loops. Run T3 when risk or the contract requires it. Keep task coordination and resumable evidence locally in an authorized store. GitHub retains required authority and delivery records, Draft PR, exact-SHA CI, integration and certification. Local verification cannot substitute for exact-SHA CI. Commit, push, Draft/Ready, merge and deployment require the task's existing authorization; procedure grants none by itself.

### Local Saturation Gate

Canonical implementation flow:

```text
AUTHORITY READY
→ DEDICATED WORKTREE
→ IMPLEMENT LOCALLY
→ T0
→ T1
→ T2
→ REQUIRED T3 (when required)
→ LOCAL FINAL DIFF REVIEW
→ LOCAL SATURATION GATE
→ FREEZE HEAD
→ FIRST PUSH
→ OPEN OR UPDATE DRAFT PR ON FROZEN HEAD
→ REQUIRED REVIEWS + EXACT-HEAD CI (contract order)
→ GATE OWNER
→ GUARDED MERGE
→ EXACT-MAIN CI
→ CERTIFICATION
```

Freeze one clean local HEAD after Local Saturation and before pushing the candidate. Open or update the Draft PR on that exact SHA. Recheck the live PR HEAD before dispatching reviews or accepting CI evidence. For a corrected candidate, repeat the freeze and evidence checks on the new HEAD. Apply the existing Early Push Exception only to the remote evidence named in its approval.

Before FIRST PUSH, record all of:

- [ ] Bounded implementation complete.
- [ ] T0 focused checks PASS.
- [ ] T1 affected regressions PASS.
- [ ] T2 scope-appropriate lint/type/build/security checks PASS.
- [ ] Required T3 PASS, or contract-backed N/A with reason if not required.
- [ ] Local final diff reviewed; changed paths bounded to the contract.
- [ ] No debug/secrets/unwanted generated artifacts.
- [ ] Worktree clean except expected task changes; commit only reviewed task paths before push.

The edit loop stays local until saturation. `edit → push → CI fail → edit → push → CI fail` is not a normal workflow. Selective checks during editing do not waive final T0/T1/T2 or required T3. Docs/tooling tasks use relevant document, skill, template and reference checks; runtime tests may be N/A with an explicit scope reason. A required unavailable check remains incomplete, never PASS.

### Early Push Exception

An early push is allowed only when mandatory evidence cannot exist locally: a GitHub-only environment, remote-only secret/service, required cross-platform runner or remote-only integration/permission. Complete every locally possible implementation/check first; record the remaining remote evidence and why local saturation cannot continue:

```text
EARLY PUSH EXCEPTION
Reason:
Remote-only evidence required:
Local work already completed:
Why local saturation cannot continue:
```

“Push thử để xem CI nói gì” is invalid. An exception does not waive the missing gate, review, security threshold or exact-SHA CI; candidate readiness waits for mandatory evidence. Record First Push Maturity truthfully, including exception tasks.

## Definition of Ready and stage contracts

Before an implementation handoff, verify:

```text
[ ] predecessor certified
[ ] authority accepted
[ ] COMPLETE predicate known
[ ] mutation commands known
[ ] RBAC disposition known
[ ] currentness/stale rule known
[ ] downstream hold known
[ ] API/read-model sufficient or bounded gap defined
[ ] E2E acceptance matrix written
[ ] forbidden scope written
```

A missing critical item means **NO CODING — return to authority/design track**. For docs/tooling, map COMPLETE to process acceptance, mutation/RBAC/currentness to the actual tooling boundary and the E2E matrix to observable process acceptance; document N/A reasons. Do not use N/A to conceal an unresolved governing decision.

Where a stage needs distinct slices, use `Authority → Runtime → Product Closure`. Its authority contract answers Business COMPLETE fact, prerequisite, currentness, human confirmation, mutation authority, CAS, audit, RBAC, Next Action and downstream hold. Do not force three PRs when one bounded task suffices. Authority preparation and roadmap order never authorize runtime by themselves.

## Direct Dev/Codex handoff states

```text
AUTHORIZED
→ HANDOFF PREPARED
→ HANDOFF DELIVERED
→ IN DEVELOPMENT
→ CANDIDATE READY
→ GATE REVIEW
```

| State | Required evidence |
| --- | --- |
| AUTHORIZED | Scoped owner authority and prerequisites identified. |
| HANDOFF PREPARED | Definition of Ready satisfied. Direct delivery has an identified contract and recipient. A transfer has a complete prompt validated by the handoff skill. |
| HANDOFF DELIVERED | Same-session Codex acknowledges the PO-authorized direct contract in the task record, or the transfer prompt and receipt are recorded as described below. |
| IN DEVELOPMENT | Accepted delivery and observable task execution. Record the first reviewed edit, check or equivalent implementation evidence. |
| CANDIDATE READY | Saturation/exception evidence, frozen HEAD, required reviews/adjudication and exact-head CI SUCCESS support Gate Review. |
| GATE REVIEW | Gate Owner has taken the exact candidate for inspection; this is not certification. |

**Direct delivery.** The same Codex session takes the authoritative task from PM/Architect to Dev. Link the accepted PO decision and exact contract version in TASK_STATE. Record the receiving role, acknowledgement, bootstrap and first execution evidence. Use the existing Issue when task authority requires one. A new coordination Issue or duplicate prompt is unnecessary solely for this same-session transfer.

**Real handoff.** Work crosses to another session or recipient. Use a verified checkpoint when resuming an existing task, and deliver the complete model-prefixed prompt with the Compact Task Contract, bootstrap and OpenViking policy. For a new assignment, reference the appropriate GitHub Issue/PR and record prompt delivery to PO and receipt by Dev. For a continuing task, reuse its existing authority and delivery record, and record the receiving session, restored checkpoint and readiness. Follow stricter task-specific delivery rules on either path. An Issue or branch alone supplies neither receipt nor execution evidence.

## Verification and review

| Tier | Required evidence when applicable |
| --- | --- |
| T0 | Focused edit-loop checks. |
| T1 | Affected subsystem regression. |
| T2 | Candidate static/lint/type/build/security checks proportional to scope. |
| T3 | Full local, real-stack or E2E only when risk/task requires it under CODEX §10.3. |
| T4 | Exact-head PR CI and exact-main post-merge CI wherever required by the current gate. |

Skips are skips, never passes. A parent/earlier green run does not certify a changed HEAD, including docs-only candidates.

| Risk | Review |
| --- | --- |
| Low | Codex verification and required CI. |
| Medium | One independent reviewer only when materially useful and named in the contract. |
| High / Product / Security | Frozen snapshot, one independent reviewer (stricter active contracts retained), Gate Owner and applicable E2E/CI, as required by current CODEX/task authority. |

Use [Direct Independent Review under CODEX §10.1](../../CODEX.md#101-responsibilities) and the [PM playbook's Reviewer B checklist](VALORA_PM_OPERATING_PLAYBOOK_V1.md#agy-153-reviewer-b-preflight-and-dispatch) when that route is required. Reviewer packets are reference-first: exact base/HEAD/tree, changed-file/hash manifest, scoped authority, complete relevant frozen source, acceptance-to-evidence index and required CI/run references. Supply concise evidence summaries with pointers to raw artifacts or log ranges. Verify identity and the unchanged manifest with deterministic batch checks where practical; read relevant diff/source and raw evidence by acceptance question, expanding whenever needed to resolve a finding or prove a gate. Avoid repeated inventories, full-log rereads and replay of unchanged accepted proof without an impact reason. No arbitrary token limit, tool restriction or missing evidence waiver; reviewers choose their own necessary checks. All required reviewers inspect the same frozen HEAD independently; do not disclose the other reviewer's conclusions. Apply the [PO reviewer tool-autonomy rule](VALORA_PM_OPERATING_PLAYBOOK_V1.md#reviewer-ab-tool-autonomy-po-decision-2026-11-23-and-reaffirmation-2026-11-24): do not impose extra tool-denial canaries or ask PO repeatedly for routine actions already within the authorized review scope. Use supported scoped approval mechanisms where available, honor mandatory native consent, and keep protected source/release state unchanged. Reviewer absence or a missing substantive native final (including SUCCESS with an empty response) leaves review INCOMPLETE; preserve a valid completed review on an unchanged HEAD when continuing the missing reviewer. Codex classifies findings as VALID, INVALID, DUPLICATE, OUT_OF_SCOPE or ADVISORY for [PM Gate adjudication](VALORA_PM_OPERATING_PLAYBOOK_V1.md#8-gate-review). Fix material valid findings, then renew the candidate and required review/CI. Prior evidence stays historical.

## Dual-track delivery and serialized evidence

Hard business-stage WIP limit:

```text
Track A — Stage N implementation/delivery (1)
Track B — Stage N+1 authority/design (1)
Track C — Stage N+2 read-only discovery (optional, 1)
```

Track B may produce inventory, proposal, PO decision table, rejected alternatives, risk/trade-off and a preliminary acceptance matrix. It must NOT perform migration, runtime implementation, public API activation, new RBAC grant, stage-cap advancement or UI activation. **No N+1 runtime before accepted authority** and satisfaction of its implementation prerequisites. Track C stays read-only and supplies no implementation authority.

Separable task work within these limits may run in separate dedicated worktrees with declared paths/dependencies; this is not permission for a second implementation stage. Serialize final freeze/review/CI when one merge can stale another candidate's evidence; rebaseline the dependent candidate before freezing it. For #141/#142, keep worktrees separate and, if #142 is merged/certified first, rebaseline #141 onto current main before freeze as explicitly authorized by the task. Any source HEAD change invalidates previous review/exact-head CI evidence.

Shared-boundary warnings include `.github/workflows/**`, CODEX/process authority, migrations/schema, shared API contracts, RBAC, common selectors and root dependencies/config. Separately edited files alone do not prove separable authority. Optional read-only subagents retain CODEX §10.1 limits.

## Pre-freeze and integration

```text
fetch origin
→ compare live baseline with contract
→ material drift? STOP with BASELINE_DRIFT (only task-authorized rebaseline may proceed)
→ inspect exact diff/changed paths and scope
→ verify Local Saturation / Early Push Exception evidence and required local gates
→ links/references + docs/skill/template checks where available + git diff --check
→ reviewed checkpoint and clean worktree
→ freeze ONE HEAD
→ required reviews + exact-head CI SUCCESS on that same SHA
→ Gate Owner
→ authorized Ready
→ expected-head guarded SQUASH
→ exact-main CI SUCCESS on the resulting main SHA
→ CERTIFIED/CLOSED
```

Check the live expected PR HEAD before integration; stop on mismatch. Changed HEAD invalidates its prior candidate evidence and requires renewed gates. Only the authorized Gate Owner advances Draft/Ready/merge and releases dependent tasks after certification. A Draft-only contract stops at draft closeout even when review and CI pass. [CODEX §8.1](../../CODEX.md#81-exact-head-baseline-and-dependent-task-gate) remains binding.

Ideal CI KPI per package: **one final exact-head PR CI + one exact-main CI**. This is a target, not a correctness constraint. A material finding can require renewed candidate/CI; never suppress a valid finding to meet the count.

## Async CI and failure classification

For local PostgreSQL apply [P01–P04](VALORA_PM_OPERATING_PLAYBOOK_V1.md#local-postgresql). Launch the independent script once, hand monitoring to PO and end the turn. A Windows notification prompts PO to request verification. Never interpret it as Gate PASS or configure automatic wake for this flow. At every stop for a PO decision include the [P10–P12 assessment](VALORA_PM_OPERATING_PLAYBOOK_V1.md#decision-stops).

**PO-owned monitoring — [PO decision 2026-12-05](https://github.com/Reguluspt/valora-engineering/issues/252#issuecomment-7431064848).** PO monitors pending CI and reviewer sessions. Dev/Codex and PM own dispatch, checkpoint, result verification and Gate decisions. End the turn after handing off pending monitoring; no polling, sleep/watch loop or automatic scheduled watcher by default. An alternative monitoring arrangement needs explicit PO direction.

- **CI:** after trigger, sanity-check exact run ID/URL, SHA, attempt and state once. Record the pending checkpoint and give PO the run link. On PO completion notification, rebaseline and verify the actual terminal run, exact SHA, jobs and mandatory evidence. SUCCESS continues the authorized gate; FAIL requires classification below; IN PROGRESS returns the checkpoint to PO without a waiting loop.
- **Reviewers:** after the task-required preconditions and lightweight [native permission preflight](VALORA_PM_OPERATING_PLAYBOOK_V1.md#native-reviewer-permission-preflight-po-decision-2026-12-02), open separate supported native windows/sessions, verify exact model/effort, dispatch each independent assignment and confirm acceptance. Record session/window identity, HEAD/tree, evidence/result locations, native route and next action. Leave the native sessions running independently of the Dev turn and hand monitoring/required native consent to PO. If the route cannot persist independently, disclose the limitation and provide a supported separate native/manual dispatch handoff; do not simulate a detached session or terminate a live reviewer just to end monitoring. Preserve independence and any task-specific CI-before-review requirement.
- **Resume:** PO's notice is a resume signal, not a verdict or new implementation authorization. Verify live authority/HEAD and each required actual native final, integrity/evidence, findings and metrics, or exact terminal CI. Keep valid same-HEAD results; continue only missing or affected work. Pending or unavailable evidence remains pending/INCOMPLETE; no dependent gate advances. Preserve failed attempts and mandatory native consent.

Use the task-private TASK_STATE for the pending identity, evidence locations, current disposition and next authorized action. Do not persist these volatile facts to durable memory.

### CI failure taxonomy

| Classification | Disposition / rerun rule |
| --- | --- |
| CODE_TEST_FAILURE | Fix within authority; changed source requires a new candidate and renewed required review/CI. No blind same-SHA rerun. |
| SECURITY_VULNERABILITY | Gate blocked; remediate under authorized scope. Never waive security/dependency thresholds or rerun to hide a finding. |
| DEPENDENCY_FEED_FAILURE | Prove advisory/registry/feed unavailability rather than a vulnerability; same-SHA rerun only with evidence of recovery. |
| INFRASTRUCTURE_TRANSIENT | Prove runner/network/service transient; bounded same-SHA rerun only when policy and recovery evidence justify it. |
| ENVIRONMENT_MISMATCH | Identify the required environment/configuration and correct it within authority; rerun only after the mismatch is resolved. Source changes renew candidate evidence. |
| FLAKY_TEST | Record flaky evidence and cause; controlled same-SHA rerun only when justified by current policy. Preserve failed attempts and the flaky count; fix under bounded authority without skipping/weakening tests. |
| UNKNOWN | Gate blocked pending diagnosis. No rerun without a supported classification. |

Record failed run/SHA/job, classification, evidence, authorized next action and rerun justification/attempt when applicable. No blind rerun. For a failed exact-main run, retain MERGED / UNCERTIFIED and downstream holds until certification requirements pass.

## Delivery metrics and deferred tooling

The [PM playbook metrics](VALORA_PM_OPERATING_PLAYBOOK_V1.md#19-delivery-metrics) define per-task measurements and targets. First Push Maturity means the candidate passed required local T0/T1/T2/T3 before first remote push; target **>=90% of implementation tasks = YES**. Preserve failed attempts and post-push renewals; targets never override required gates. Do not claim time or token savings without measured data; preserve native usage fields and their provider-specific meanings.

Follow-on incremental work is explicitly deferred: `scripts/valora_candidate_preflight.py`, `scripts/valora_candidate_evidence.py`, CaseFactory, structured security-artifact automation and CI workflow changes. This governance task builds none of them and grants no product/runtime stage. Risk-based independent review, browser/live-stack E2E, real PostgreSQL proof when applicable, exact-head CI, expected-head guarded merge, exact-main CI, security/dependency thresholds, Gate Owner certification, server-authoritative truth and the human professional decision boundary remain binding.

## Compact state, OpenViking and durable memory

| Item | Token target / ceiling |
| --- | --- |
| TASK_STATE at interruption | Approximately 150–250; baseline, branch/HEAD, checks, blocker, next action. |
| Low/Medium closeout | Approximately 300–500; scope/evidence/limits, exact HEAD/PR/CI, gate readiness. |
| High/Security closeout | Approximately 500–800, retaining required evidence. |
| Normal recall | ≤300 total returned tokens per bounded task. |
| Resume/debug recall | ≤600 total returned tokens. |
| Exceptional recall | ≤1000, with explicit justification before retrieval. |

Mode `VALORA_LEAN_MCP` is NON-AUTHORITATIVE. After bootstrap, recall is optional only when a concrete historical question makes it useful: find/search → small context → targeted read, stopping at the first sufficient result. Count all returned context including wrappers/abstracts across calls. No automatic recall/capture/injection. No memory certification of SHA, CI, PR, Issue, worktree or changed files. If MCP is unavailable, continue this protocol with live repository and local skills.

Persist only reusable certified lessons under the profile's privacy/persistence rules, never secrets/client data, current SHA/CI/PR/Issue/worktree state or pending decisions. The specialized profile governs hook verification and manual persistence; this document creates no new dependency or automatic memory permission. Stop on missing/conflicting authority, security/tenant/audit/idempotency ambiguity, unapproved architecture/scope expansion or unmet prerequisite; permanent human-approval and domain-command gates remain intact.

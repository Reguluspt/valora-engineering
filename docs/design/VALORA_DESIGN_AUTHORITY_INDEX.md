# Valora Design Authority Index

**Status:** Canonical reading order and conflict-resolution index
**Reconciled:** 2026-10-06 (A7 runtime certified; A8 product implementation candidate pending certification)
**Purpose:** Prevent older roadmap or provisional text from overriding newer owner-approved decisions.
**Documentation lifecycle:** `docs/DOCUMENTATION_STATUS_INDEX.md`.
**v2.3 gate:** PR-00 — **CLOSED**; PR-01 / PR-02 / PR-03 / PR-04 contracts — **ACCEPTED** and merged.

## 1. Read order

Product/UX/business semantics and visual authority are governed by `VALORA_UIUX_HANDOFF_v2.3.md`, `VALORA_UIUX_V2_3_AUTHORITY_INDEX.md` and directly relevant v2.3 addenda. Development ordering / architecture integration is governed by `docs/VALORA_APPRAISAL_OS_UNIFIED_ROADMAP_V2_3.md`. `docs/architecture/VALORA_AI_MASTER_PLAN_V1.md` details OS-G7 architecture and AI-readable-by-design constraints but does not activate AI runtime. An explicit current Product Owner decision wins only in the scope it names.

1. Explicit current Product Owner decision — wins only in the scope it names.
2. `CODEX.md` — live task gate and agent operating rules.
3. `ENGINEERING_GUARDRAILS.md` — permanent security, tenant, audit and mutation invariants.
4. `VALORA_UIUX_HANDOFF_v2.3.md` — canonical UI/UX master.
5. `VALORA_UIUX_V2_3_AUTHORITY_INDEX.md` — v2.3 reading order and scope.
6. The current v2.3 addendum directly governing the assigned scope.
7. `docs/VALORA_APPRAISAL_OS_UNIFIED_ROADMAP_V2_3.md` — current development sequencing / architecture integration.
8. `docs/architecture/VALORA_AI_MASTER_PLAN_V1.md` — OS-G7 / AI-readiness architecture detail; never runtime authorization by itself.
9. Accepted scoped ADR governing the assigned boundary.
10. Current task / implementation contract, including `docs/implementation/VALORA_UIUX_V2_3_IMPLEMENTATION_CONTRACT.md` where applicable.
11. `docs/VALORA_PROJECT_HANDOFF.md` and current acceptance evidence.
12. Design Book v1.2-final plus v1.3/v1.4, sprint, audit, remediation and research material — historical/domain evidence where not superseded.

This file is a supersession/navigation map for the authority above; it does not create a higher
authority tier of its own.

When two sources conflict, the newer explicit decision governs only the scope it names. Security, tenant isolation, immutable evidence, append-only decisions and human approval remain cumulative unless an accepted ADR explicitly supersedes them.

## 1.1 Deployment/client v1 scoped decision

[ADR 0050](../adr/0050-linux-server-windows-native-client.md) records the Product Owner decision in Issue #89: Linux Server + HTTPS LAN + WinUI 3/WebView2 + server-hosted React/Fluent 2 light + typed native bridge + MSIX, no local LLM/model-weight/GPU dependency. It supersedes Docker Desktop production direction and architecture selection after Preview only; server business/auth/tenant/document authority and v2.3 UX remain unchanged. Formal [Windows Preview/UAT](../implementation/VALORA_WINDOWS_PREVIEW_TASK_BRIEF.md) remains after Software Completion; explicit architecture/skeleton tasks and Linux Deployment Pilot are separate. Repository-wide status reconciliation belongs to Issue #90.

## 2. Version relationship

| Authority | Continues to govern | Superseded or extended by later authority |
|---|---|---|
| UI/UX Handoff v2.3 + v2.3 Authority Index | North-star flow, single-user UX, stage/state vocabulary, NCC, M365, Publishing and audit/lineage UI semantics | Newer explicit v2.3 addendum wins only in its named scope |
| Design Book v1.2-final | Core domain architecture, canonical assets, evidence/knowledge, workflow and document boundaries | Extended, not replaced, by v1.3/v1.4 |
| Design Book v1.3 | Historical MVP/domain/provider/AI foundation | **Astryx visual-system authority is superseded by UI/UX Handoff v2.3 Microsoft Fluent 2 light**; roadmap sequencing is superseded by the Unified Roadmap v2.3 |
| Design Book v1.4 | Adaptive workbook intake, Column Mapping Memory, Asset Identity Memory, historical dossier bootstrap, row alignment and feedback | Does **not** silently change S12 Apply v1 |
| Excel staging contract §15 / ADR 0029 | Frozen historical S12 Apply command and `s12-pr-004-v1` foundation (implemented/merged) | [ADR 0048](../adr/0048-post-intake-guarded-apply-and-asset-review-authority.md) / A2 implemented guarded Apply v2 on the same command; no naked v1 bypass after activation |
| ADR 0014 | Historical deterministic candidate-generation rationale | Automated batch approval wording is superseded by **ADR 0031** |
| ADR 0030 | Column Mapping Memory and Adaptive Workbook Intake | Historical implementation foundation; current product placement is under `OS-G1` Pre-case/intake slices where required, not an S13 sequencing gate |
| ADR 0031 | Asset Identity Memory and human-confirmed feedback | Historical implementation foundation; current product placement is under `OS-G2` Asset Review/Workbench where required, not an S14 sequencing gate |
| ADR 0032 | Paired dossier aggregate, extraction and row alignment | Historical/domain foundation; activate only when a current Unified Roadmap slice requires it, not through the old S15 sequencing gate |
| ADR 0033 | Audited AI task runs, Decision Episodes and learning evidence | Domain provenance foundation remains valid; provider-backed AI runtime/learning expansion belongs to `OS-G7`. Earlier OS-G5 work may define UX/task contracts or deterministic candidate logic, but provider/model execution requires the AI Master Plan gate unless separately and explicitly authorized |
| ADR 0034 | Risk-tiered Execution Policy and reliable autonomous commands | Defines extension point only; no autonomous capability is promoted by historical S13–S16. Controlled automation belongs to `OS-G7` unless separately authorized earlier |
| ADR 0036 | Computed Global Case State projection | Accepted foundation; PR-01 computed-on-read runtime is implemented and accepted; resume persistence remains deferred |
| ADR 0037 | Durable Official Intake commit | Accepted foundation; the durable official-intake fact and command feed the implemented PR-01 provider |
| ADR 0038 | Current-source preliminary prefix predicates and immutable analysis/result facts | ADR 0046 defines explicit batch selection and highest-valid-version currentness for G1.1; G1.1C/D now implement highest-valid-version analysis/result selection |
| ADR 0045 | Working-copy change observation and human-confirmed document revision | Automatic notification/delta/revalidation may create Change Candidates and recommendations; authoritative business mutation and Revision N+1 require explicit human-confirmed commit. Supersedes ADR 0044 only for immediate DOCX Working re-import promotion semantics. |
| ADR 0046 | Optional Pre-case Customer, explicit current batch, immutable versioned analysis/result lifecycle | Accepted scoped successor to ADR 0030/0037/0038; bounded lifecycle implemented and OS-G1 CERTIFIED/CLOSED through G1.1K / PR #68 / CI #527. Unimplemented extensions still need separate tasks |
| ADR 0047 | Explicit, versioned current Column Mapping selection and recovery for Pre-case | Accepted 2026-09-29; F0 / PR #62 / CI #514 and G1.1H / PR #63 / CI #516 MERGED/CERTIFIED; bounded journey closed with G1.1K / PR #68 / CI #527 |
| [ADR 0048](../adr/0048-post-intake-guarded-apply-and-asset-review-authority.md) | Post-Intake guarded Apply v2, sealed initial set and Asset Review Case State | A2 / PR #76 / CI #538 implemented; [Case State contract](../implementation/VALORA_OS_G2_ASSET_REVIEW_CASE_STATE_CONTRACT.md) retains full-set/fail-closed predicates; later membership/stages remain gated |
| [ADR 0049](../adr/0049-asset-line-human-review-and-validation-authority.md) | Dedicated server validation and explicit human line review, separate from ADR 0028 value drafts | A4 / PR #80 / CI #545 implemented; [Line Decision Contract](../implementation/VALORA_OS_G2_ASSET_REVIEW_LINE_DECISION_CONTRACT.md) governs proof/negative-hold/CAS/audit/replay. A5 / PR #86 / CI #555 CERTIFIED/CLOSED ASSET_REVIEW. [A6 authority](../plan/VALORA_OS_G2_ASSET_WORKBENCH_AUTHORITY_PROPOSAL.md) / Issue #120 / PR #121 CERTIFIED/CLOSED, D1–D8 ACCEPTED; A7 / Issue #122 / PR #123 / CI #597 CERTIFIED/CLOSED ASSET_WORKBENCH backend runtime. A8 / Issue #126 UX/E2E is implemented as an uncertified candidate; PRICE_EVIDENCE+ stays UNAUTHORIZED / NOT_AVAILABLE |

### NCCQ Iteration 7 scoped supersession — 2026-11-28

Use the [v2.3 scoped authority](VALORA_UIUX_V2_3_AUTHORITY_INDEX.md#nccq-iteration-7--target-authority-2026-11-28) and [Iteration 7 baseline](assets/VALORA_NCCQ_BASELINE_v2.3.md) for the approved visual scope. [Successor v1.2](../plan/VALORA_252_SUCCESSOR_ADR_DRAFT_v1.2.md) consolidates the six PO-accepted target decisions. [Clause-specific supersession](../plan/VALORA_252_TECHNICAL_RECONCILIATION_AND_DOR_V1.md#clause-specific-supersession) governs target conflicts in A15, ADR 0039, PROPOSED ADR 0051, Selection Iteration 1 and the protected Draft #147 A16 inventory. For the Final Result visual baseline use its company layout and STT, with the [Final Result addendum](VALORA_UIUX_HANDOFF_v2.3_FINAL_RESULT_BASELINE_ADDENDUM.md) governing the newer checkpoint and finalization semantics. S17 Iteration 3 retains detail, exceptions and lineage. The v1.1 draft and Iteration 6 remain historical. The [Profile contract](VALORA_OFFICIAL_CASE_PROFILE_CONTRACT_V1.md) preserves S09/S10 and actual document field dependencies. [CODEX](../../CODEX.md#price-evidence-and-supplier-quotes-certified-scope-vs-approved-design) records the certified A9–A14 runtime and holds.

**RT-A R1 scope (2026-11-28).** The [RT-A Physical Contract R1](../plan/VALORA_252_RT_A_PHYSICAL_CONTRACT_R1.md#8-scoped-precedence-and-document-routing) records the precedence of approved [D03-R1](https://github.com/Reguluspt/valora-engineering/issues/252#issuecomment-7240299141) over v2 independent reference-source and working-proof deadline clauses. D01-A/D02-A are also APPROVED. [AUTH-02](https://github.com/Reguluspt/valora-engineering/pull/264#issuecomment-7238851456) is CERTIFIED. R1 is a PROPOSED physical contract with docs certification PENDING and technical proof NOT_RUN. The certified A9–A14 runtime keeps its v1 meaning.

## 3. Engineering baseline (evidence, not evergreen)

```text
Gate 0c design authority squash-merged to main:
  99dfccbc7bf2893fa5b0dce8d52a01068655e39a
  (PR #13; audited head 656dc9ff70a453ee5b83f47d13b7040b3f062076;
   parent a3672f41bc54f42420fb70639a27bf50d604376a)
Post-merge main CI:
  run 29504915362 — PASS
Prior S13-PR-001 / closeout evidence (historical):
  7f7473e… / CI 29429680504; a3672f4… / CI 29474065397
Prior S12-PR-004 evidence (historical):
  a9f2c1e… / CI 29419008129 PASS
S13-PR-002 closed evidence:
  main 137f8c527422b656974e569c924dafa8150b8b22 (PR #15); CI 29641452155 PASS
S13-PR-003 closed evidence:
  main 2af753520ab6b7885555adc5b7945a28d32ee311 (PR #17); CI 29676915010 PASS
Historical UI/UX integration evidence through PR #31:
  PR-00 through PR-04 merged by PR #29 at 2775cb9a96a8067be3e558a84c96bb69566859cb
  PR-05 merged by PR #30 at 42a87fca1a90f5b94724a4ca0d7a83fa5dec1699
  PR-06 merged by PR #31 at 27d1cc630f97cb9b56fbfbb4c5bc04d4be305cc6
  Per-layer truth: docs/implementation/VALORA_UIUX_V2_3_PR00_PR13_FEATURE_ACCEPTANCE_MATRIX.md
```


Agents must `git fetch origin` and verify live `origin/main`. Do **not** treat historical feature SHAs (`259ee59…`) or historical `main` (`32024be…` / `a9f2c1e…` alone) as current status when a newer accepted main exists.

## 4. Active roadmap

```text
Live baseline: run valora-live-authority-bootstrap; fetch origin/main, verify live HEAD/CODEX, assigned task and exact-head CI SUCCESS.
Historical OS-G0 milestone (2026-09-27): `51eab8648005186197d2fbb37a19bde4332aeaa5` (squash PR #32); exact-head CI #485 SUCCESS, not current main certification.
Completed integration source: `feat/operational-frontend-m365` / `0ccc9c14aba520d2f6ae405129018e5d5ec26cb2`; historical branch evidence, not active authority
G6 Local immutable storage: ACCEPTED
G8 OneDrive Personal Exchange offline implementation: COMPLETE at f896f15…
ADR 0045 / Working Change Observation design authority: ACCEPTED

Current product direction:
Authority cleanup
→ Pre-case product journey CERTIFIED/CLOSED (OS-G1 / G1.1K)
→ OS-G2 PARTIAL: ASSET_REVIEW, A6 authority and A7 ASSET_WORKBENCH backend CERTIFIED/CLOSED; A8 UX/E2E implementation candidate pending certification; PRICE_EVIDENCE+ remains gated
→ Document Workspace with automatic observation/revalidation + Change Candidate + Human Commit
→ Release/Publishing
→ traceability/state/fidelity/E2E
→ Valora Intelligence Platform & Assistant (OS-G7)

Original direct OneDrive replacement PR-07 write path: BLOCKED/HISTORICAL.
Protected Old/V/W and explicit conflict semantics remain reusable.
New document-change runtime is gated by an ADR-0045 implementation contract; webhook/subscription/
delta runtime is not authorized by ADR 0045 alone.

G9 live AppFolder conformance: separate Product Owner gate; not automatically opened by G8.
Historical PR-08 through PR-13 capability labels remain not product-complete; current closure ordering is `OS-G0 → OS-G7`.
Windows Preview: only after Software Completion.
```

Infrastructure expansion is not a roadmap goal by itself. New storage/provider/Graph abstractions are
justified only when a concrete North-star slice cannot safely close without them.

## 5. Binding v1.4 decisions

- `ColumnMappingProfile` remembers customer/template workbook interpretation; it does not own asset identity.
- `RawAssetObservation` preserves exact customer wording and source locator; normalization never overwrites it.
- Asset Identity Memory owns contextual aliases, candidate explanations and human identity decisions.
- Historical Excel and Word/PDF files enter one `DossierBundle`; extracted tables remain source-backed candidates until reviewed.
- Supplier quotes, appraiser proposal and final appraised price are separate semantics.
- Only authenticated human-confirmed decisions create feedback. No per-click online training.
- AI may propose or rerank; it cannot confirm mapping, identity or price, Apply staging, or activate knowledge.
- Domain decisions remain authoritative; `AITaskRun` and `DecisionEpisode` add task/learning provenance without duplicating domain truth.
- Workflow-pattern learning uses domain commands and committed outcomes, never UI clickstream.
- AI/rules create typed proposals only. Write-capable execution requires deterministic `ExecutionPolicy` and an allowlisted idempotent domain command.
- Historical S13–S16 scope did not promote R2 auto-draft/auto-stage. Any future promotion follows the current `OS-G7` controlled-AI boundary and still requires task-specific design, shadow evaluation and owner-approved release.
- Human, system and AI-service principals remain distinct; AI/system execution cannot impersonate human approval.
- Long-running AI/extraction tasks require durable idempotent jobs and recoverable database/object-storage failure semantics before production automation.
- Public fixtures must be anonymized; real client files never enter the public repository.

## 6. Implementation gates

S13-PR-001 documentation/design-authority prerequisites (satisfied):

1. S13-PR-001 independent design audit PASS — **satisfied**.
2. Owner Ready, squash and merge of S13-PR-001 — **satisfied** (main `7f7473e…`).
3. Post-merge main CI PASS — **satisfied** (run `29429680504`).

Gate 0c — bounded-AI automation readiness (satisfied):

1. Design Book v1.4 §20 plus ADR 0033–0034 reconciled across authority, roadmap, handoff and agent rules — **satisfied**.
2. Independent design audit PASS on head `656dc9ff70a453ee5b83f47d13b7040b3f062076` — **satisfied**.
3. Owner Ready, squash and merge of Gate 0c PR #13 — **satisfied** (main `99dfccbc7bf2893fa5b0dce8d52a01068655e39a`).
4. Exact post-merge main CI PASS — **satisfied** (run `29504915362`).

Historical S13 runtime gate record:

1. Separate explicit owner assignment of a runtime task ID.
2. Runtime work must branch from the then-current accepted `origin/main`.
3. Follow PR order in `docs/remediation/S13_S16_ADAPTIVE_INTAKE_KNOWLEDGE_MEMORY_REMEDIATION_PLAN.md`.

S13-PR-002 through S13-PR-004 are implemented historical foundation. This record does not
authorize S13-PR-005 or override the current Unified Roadmap `OS-G0 → OS-G7`. Historical PR-00→PR-13 labels remain acceptance/evidence references only.

Current v2.3 disposition:

1. PR-00 through PR-04 — merged bounded foundations/slices.
2. PR-05 / PR-06 — merged OneDrive Personal read/revalidation foundations.
3. PR #32 — MERGED/CLOSED on main; operational frontend + accepted Local G6 + completed G8 offline Exchange are part of the merged OS-G0 baseline.
4. ADR 0045 — accepted target semantics for automatic Working observation, Change Candidate and
   explicit human-confirmed Revision N+1.
5. A7 / Issue #122 / PR #123 / exact-main CI #597 certifies provider coverage/cap through ASSET_WORKBENCH.
   A6 D1–D8 are ACCEPTED; the certified backend uses
   `asset_workbench_confirmation_v1` and the shared v4 confirmation token. Completion opens no
   downstream action unless a higher-priority authorized blocker applies. PRICE_EVIDENCE+ remains
   NOT_AVAILABLE / UNAUTHORIZED; A8 / Issue #126 UX/E2E is an uncertified implementation candidate and full OS-G2 remains PARTIAL.
6. PR-07 direct OneDrive replacement execution is historical/blocked; new document-change runtime
   requires the ADR-0045 implementation contract.
7. Historical PR-08 through PR-13 capability gaps remain open, but they must be closed in the current Unified Roadmap order `OS-G0 → OS-G7`, not by restoring the old PR sequence.


## 7. Module ownership (future runtime)

| Module | Future ownership |
|---|---|
| `excel_import` | Adaptive Intake, workbook adapters, Column Mapping Memory |
| `taxonomy_asset_identity` | Raw Asset Observation integration, contextual aliases, identity candidates/decisions |
| `document_engine_intelligence` | Dossier source roles, extraction, table roles, row alignment |
| `knowledge_evidence` | Reviewed quote/spec/knowledge candidates and activation |
| `ai_governance_security` | Task registry, context-manifest governance, provider gateway, AI-task provenance and deterministic Execution Policy boundary |
| Worker / reliable task runtime | Durable job/outbox execution, attempts, lease/retry/timeout/cancellation and stale-generation rejection |
| Workbench / frontend | Vietnamese Microsoft Fluent 2 light review surfaces; desktop-first, data-heavy/table-first |

Cross-module calls use application services / contracts. Direct active-knowledge injection is forbidden.

## 8. Key ADR index

- ADR 0028 — restricted official Workbench mutation gate.
- ADR 0029 — S12 Apply command and provenance (**implemented**).
- ADR 0030 — versioned Column Mapping Memory and Adaptive Workbook Intake.
- ADR 0031 — contextual Asset Identity Memory and human-confirmed feedback.
- ADR 0032 — paired dossier aggregate, document extraction and row alignment.
- ADR 0033 — audited AI task runs, Decision Episodes and learning evidence.
- ADR 0034 — risk-tiered Execution Policy and reliable autonomous commands.

Historical audit prose never overrides code plus CI evidence for the cited SHA.

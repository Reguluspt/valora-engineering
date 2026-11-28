# VALORA Appraisal OS — Unified Reconciliation & Development Roadmap v2.3

**Status:** CURRENT ROADMAP / PRODUCT-ENGINEERING DIRECTION
**Last reconciled:** 2026-10-07 (A14 SUPPLIER_QUOTES certified; Issue #142 visual-governance / OS-G6 reconciliation)
**Roadmap authority:** this Unified Roadmap v2.3 supersedes v2.2 for development ordering while preserving its reconciled decisions
**Integrated sub-domain:** Report Template Recognition / Fill Engine technical direction
**Repository state (dated evidence, 2026-09-27):** PR #32 closed OS-G0 at `51eab8648005186197d2fbb37a19bde4332aeaa5` (CI #485 SUCCESS); G1.0 closed by merged PR #51 at `7db69708b4668b77f49c97ec59b195be2b0f6037` (CI #491 SUCCESS). The pre-squash integration source head `0ccc9c14aba520d2f6ae405129018e5d5ec26cb2` is historical branch evidence only. ADR 0046 is accepted G1.1 design authority; G1.1 runtime and OS-G2 remain not started. Verify live main before implementation.

## 1. Executive decision

VALORA uses one product roadmap:

> Appraisal OS ordering wins. Template Recognition / Fill Engine is a Document & Template platform
> sub-roadmap and must not replace the North-star business roadmap.

Keep the generic template architecture, Template IR, deterministic Fill Engine, multi-signal locator,
Office intelligence sidecar, Template Family, visual QA and AI mapping candidates, but place them at
the correct point in the Appraisal OS sequence.

Global direction:

```text
Authority cleanup
→ Pre-case product closure
→ Appraisal Core vertical slices
→ Document Runtime
→ Release / Publishing
→ Template Intelligence / Fidelity expansion
→ OS-G6 Product Completion, including Final Visual Convergence
→ Windows Preview / Formal UAT
→ Valora Intelligence Platform & Assistant
```

## 2. Authority roles and non-negotiable model

Conflict resolution / role split:

```text
1. Explicit current Product Owner decision — wins only in the scope it names
2. `CODEX.md`
3. `ENGINEERING_GUARDRAILS.md`
4. Current UI/UX Handoff v2.3
5. Current UI/UX v2.3 Authority Index
6. Applicable current v2.3 addendum
   → product semantics, workflow, IA, interaction and visual baseline
7. This Unified Roadmap v2.3
   → development sequencing and architecture integration
8. `docs/architecture/VALORA_AI_MASTER_PLAN_V1.md`
   → OS-G7 / AI-readiness architecture detail only; not runtime authorization
9. Accepted scoped ADR
10. Current task / implementation contract
11. Current handoff / acceptance evidence
12. Historical Design Book / sprint / audit / remediation / research evidence
```

`VALORA_UIUX_Handoff_v2.3` therefore answers **what the product must be**; this roadmap answers **what to build first and how the architecture is integrated**. The older Part 2C `PR-00 → PR-13` sequence is superseded for ordering only; its still-current UX/business contracts and acceptance invariants remain valid.

- VALORA owns authoritative business facts.
- PostgreSQL + append-only `DocumentRevision` + `DocumentRevisionCurrentHead` own accepted
  document-version authority.
- App-owned immutable blobs hold exact accepted revision bytes.
- Word/Excel/OneDrive are external ports/surfaces, never business authority.
- AI and Office analysis tools produce observations/proposals, not authoritative decisions.
- Human/domain commands control official mutation.
- Case State is computed from authoritative facts; do not add a synthetic workflow-state database.
- Do not revive Review Queue, standalone Validation Dashboard, KSCL workflow, reviewer workflow,
  multi-level approval, NCCQ intermediate workflow, global Audit screen, standalone progress/version-lock screens.
- New infrastructure/provider abstractions are allowed only when a concrete North-star slice cannot
  close safely without them.
- Product visual authority is **Microsoft Fluent 2 light**, desktop-first, Vietnamese-first, data-heavy/table-first. Approved v2.3 mockups/baselines govern shell, navigation, density, tables, drawers, command bars and states. Astryx is not product visual authority; any retained Astryx primitive must be visually remapped to Fluent 2 light.

## 3. Current engineering state

### Merged main

Run `valora-live-authority-bootstrap`: fetch `origin/main`, verify its live HEAD/CODEX, the assigned task and successful CI on the exact claimed SHA. Dated milestones below are not evergreen current-main certification.

Current certified product disposition (verified 2026-10-07): OS-G0 COMPLETE; OS-G1 CERTIFIED/CLOSED through G1.1K / PR #68 / CI #527. OS-G2 remains **PARTIAL / INCOMPLETE**. Its earlier ASSET_REVIEW / ASSET_WORKBENCH and PRICE_EVIDENCE milestones are followed by [A14 / Issue #139 final certification](https://github.com/Reguluspt/valora-engineering/issues/139#issuecomment-6041091878): PR #140 merged at main `dbcc4f5ca39803dffa360e4eddba064156335dd3`, [exact-main CI #625 / run 37639051093](https://github.com/Reguluspt/valora-engineering/actions/runs/37639051093) COMPLETED / SUCCESS. **Certified product/runtime boundary = SUPPLIER_QUOTES. SUPPLIER_SELECTION and APPRAISAL_RESULT remain UNAUTHORIZED.** After SUPPLIER_QUOTES COMPLETE, product truth remains `NO_AUTHORIZED_DOWNSTREAM_ACTION`. Full WIN-4 remains PARTIAL. This dated evidence does not certify a later main or authorize a next implementation task.

### Historical OS-G0 / PR #32 milestone (2026-09-27)

Dated snapshot (2026-09-27), superseded for current execution state by the certified disposition above: PR #32 is merged/closed by squash. Its source integration head was `0ccc9c14aba520d2f6ae405129018e5d5ec26cb2`; the merged-main OS-G0 result was `51eab8648005186197d2fbb37a19bde4332aeaa5`. F2-PR-001 through F2-PR-008 are closed on main. G1.0 is also merged by PR #51; ADR 0046 governs the active G1.1 authority work. G1.1 runtime still requires an explicit Product Owner implementation task.

Contains:
- Operational Frontend merged through PR #32;
- Local immutable DocumentBlobStore;
- OneDrive Personal Exchange;
- current Design Authority/ADR reconciliation.

Milestones:
- Local storage G6: **ACCEPTED** on exact reviewed snapshot `d71a42e...`;
- OneDrive Exchange G8: **OFFLINE COMPLETE** at code milestone `f896f15...`;
- ADR 0045: **ACCEPTED DESIGN / RUNTIME CONTRACT REQUIRED**.

G8 proves storage/Exchange machinery. It does not authorize automatic authoritative promotion of a
changed Working DOCX.

## 4. Canonical document lifecycle

### 4.1 Template authoring

```text
Immutable Template Source
→ Structural Analysis
→ Template IR
→ TemplateMappingCandidate
→ Human Mapping Review
→ CompiledTemplateManifest
→ Test Fill
→ Structural / Visual Validation
→ explicit activation
→ ACTIVE Template Version
```

AI may create mapping candidates. AI does not activate templates.

### 4.2 Production generation

```text
ACTIVE Template Version
+ CompiledTemplateManifest
+ authoritative DataSnapshot
+ FillEngineVersion
→ RenderJob
→ GeneratedDocumentCandidate
→ structural/visual verification
→ explicit Generate / Accept Version command
→ immutable DocumentRevision N+1
→ CurrentHead
```

Hard rule:

```text
RenderJob complete != accepted DocumentRevision
```

### 4.3 Working Word

ADR 0045 governs external Word edits:

```text
Authoritative Revision N
→ Working copy
→ user edits + Save
→ provider signal / focus / freshness trigger
→ Auto Revalidation
→ verified DOCX analysis
→ Managed Region diff
→ Old / V / W
→ DocumentChangeCandidate
→ rule/AI recommendation
→ Human Review / Conflict Decision
→ explicit accepted domain/revision command
→ immutable Revision N+1
```

Word Save, provider notification, revalidation and candidate creation are non-authoritative.

### 4.4 Release

```text
Accepted DocumentRevision(s)
→ ReleasePlan
→ Readiness
→ ReleaseExceptionDecision if needed
→ explicit Release Confirmation / idempotent Publish command [commit boundary]
→ ReleaseManifest binds exact accepted DocumentRevision IDs
→ immutable PUBLISHED projection
```

`DocumentRevision != Export != ReleaseManifest != Published`.

## 5. Candidate vocabulary

Do not collapse the following into one generic aggregate.

### TemplateMappingCandidate
Template-authoring question: which canonical field/ownership/region contract maps to this template area?

### GeneratedDocumentCandidate
Generation question: is this deterministic output safe and ready to become an accepted document revision?

### DocumentChangeCandidate
Working-runtime question: what changed in Word relative to authoritative VALORA facts and the accepted baseline?

## 6. Word ownership model

### MANAGED
VALORA owns authoritative business value. Word edits are proposals/observations and cannot silently
become domain truth.

### INITIAL_ONLY
VALORA fills initial content; later Word edits are preserved unless another explicit contract says otherwise.

### USER_OWNED
User narrative is Word-owned. VALORA does not silently overwrite it.

`REPEATING_COLLECTION`, `COMPUTED` and `CONDITIONAL` are semantic/render types, not separate
ownership authorities.

## 7. Template IR

Canonical relationship:

```text
Immutable Template Source + SHA-256
→ Template IR
  (VALORA-controlled normalized structural interpretation)
→ confirmed mapping
→ CompiledTemplateManifest
```

TIR does not replace immutable source evidence. Source/version change makes derived analysis/mapping
stale until re-analysis/transfer/confirmation.

## 8. Office intelligence boundary

OfficeCLI or another analyzer may be used behind an `OfficeStructureProvider` port.

Initial allowed scope:
- validate;
- read structure/view/query;
- read-only dump;
- HTML/PNG render.

Initial denied scope:
- production mutation;
- authoritative template mutation;
- automatic fill authority.

Pin version/binary hash and deny uncontrolled auto-update. Production dependence requires a bounded
read-only conformance gate first.

## 9. Excel boundary

Do not replace the existing safe Excel business-intake pipeline.

```text
XLSX
├─ Safe Business Intake → existing openpyxl staging / explicit Apply
└─ optional Office Intelligence → structural/layout analysis only
```

Office intelligence is not spreadsheet calculation authority.

## 10. Stage completion contract

A canonical stage is green only when all five axes are green:

1. durable Domain Fact;
2. Application/API;
3. Product Surface — conforms to current UI/UX Design Authority and Fluent 2 light baseline, applying Continuous Visual Integrity during OS-G2→OS-G5 and Final Visual Convergence in OS-G6;
4. OS Integration — Case State + Next Action + blocker/warning/stale + Resume;
5. Acceptance — tests/browser/E2E appropriate to the slice, including visual regression for authority-defined golden screens.

A model/table/API alone is not product completion.

### 10.1 Visual acceptance by phase — Product Owner decision, Issue #142

**OS-G2→OS-G5: functional correctness first + Continuous Visual Integrity.** Every new/materially changed frontend surface preserves Fluent 2 light, token and shared-component discipline, usable hierarchy, no broken layout, explicit loading/empty/error/stale/conflict/denied/uncertain states, basic keyboard/focus/accessibility and no serious IA contradiction. No feature-local visual system or architecture debt requiring a G6 rewrite is allowed.

Level 1 does not require product-wide pixel-perfect convergence. Controlled visual debt is allowed only with usability, IA and architecture intact and a recorded G6 disposition in the [Visual Debt Register](plan/VALORA_OS_G6_PRODUCT_COMPLETION_AND_VISUAL_CONVERGENCE_PLAN_V1.md#11-lightweight-visual-debt-register). Architecture violations and serious usability/IA issues must be fixed in their owning tasks. Existing task-required golden checks and document fidelity gates remain binding.

**Level 2: Final Visual Convergence in OS-G6** covers typography, spacing, density, surface hierarchy, borders/elevation, navigation, page headers, command bars, data grids, drawers, forms, dialogs, status semantics, loading/empty/error, desktop composition, cross-product consistency and golden screenshots. OS-G6 MUST NOT close without it. The [G6 plan](plan/VALORA_OS_G6_PRODUCT_COMPLETION_AND_VISUAL_CONVERGENCE_PLAN_V1.md) defines the detailed acceptance and the binding External Design Skill Advisory Policy; external heuristics never override current Valora authority or authorize implementation.

## 11. Unified roadmap

### OS-G0 — Authority, visual-system & branch reconciliation

**Historical milestone (2026-09-27):** F2-PR-001…008 and the Fluent 2 engineering closeout are merged to `main` by squash PR #32 at `51eab8648005186197d2fbb37a19bde4332aeaa5`; exact-head CI #485 SUCCESS. OS-G0 is closed. G1.0 is merged by PR #51 with exact-main CI #491 SUCCESS. ADR 0046 accepts the G1.1 design target; G1.1 runtime remains not started and requires an explicit Product Owner implementation task.

Execution contract: `docs/implementation/VALORA-FLUENT2-REMEDIATION-001.md`.
Code inventory: `docs/audits/2026-09-22__FRONTEND_ASTRYX_TO_FLUENT2_CODE_INVENTORY.md`.

- reconcile PR #32 title/body/scope;
- explicitly supersede old Astryx product-visual authority in engineering guidance; keep Astryx only as low-level primitive if fully remapped;
- freeze a Fluent 2 light implementation contract: light semantic tokens, typography, density, shell/navigation, table/grid, drawer, command bar, button, status and state patterns;
- remediate golden authority surfaces before adding broad new frontend capability: S10, S12, S13, NCCQ/NCC Selection and Không gian tài liệu/M365 Return;
- add screenshot/visual-regression acceptance so dark/cyan/glassmorphic drift cannot pass as compliant;
- keep G8 immutable storage/CAS/idempotency/recovery machinery;
- freeze `VALORA-DOCUMENT-CHANGE-OBSERVATION-001` implementation contract;
- remove active legacy Review Queue / Validation Dashboard / old S13 IA;
- use provider-neutral `Không gian tài liệu` / Document Workspace naming; Microsoft 365 is an integration, not the domain name;
- record that Part 2C `PR-00 → PR-13` sequencing is historical/superseded for ordering only;
- no automatic G9 live AppFolder;
- no broad Template/Office platform implementation yet.

### OS-G1 — Pre-case Product Closure

**Current disposition:** COMPLETE / CERTIFIED/CLOSED through G1.1K / PR #68 (CI #527 SUCCESS). G1.0 was the earlier exact-current-result milestone; subsequent bounded implementation certified the ADR 0046/0047 identity, current-batch, mapping and versioned-analysis/result journey. It preserves the same Project through Official Intake, permits an unbound Pre-case and requires explicit real Customer binding before the first commit. ADR acceptance alone never authorizes a new runtime task.

```text
Trang chủ
→ Quản lý yêu cầu sơ bộ
→ Tạo yêu cầu
→ Upload & Mapping Excel
→ Phân tích danh mục
→ Rà soát tích hợp
→ Tạo file kết quả sơ bộ
→ Chuyển sang thẩm định chính thức
→ Tổng quan hồ sơ
```

Certified closure covers facts → APIs → UI → Case State → Next Action → lineage → browser acceptance for this bounded Pre-case journey.

### OS-G2 — Appraisal Core

**Current disposition:** PARTIAL / INCOMPLETE. A14 / Issue #139 is CERTIFIED/CLOSED through PR #140 / exact-main CI #625; see §3 for the exact SHA and certification evidence. The certified product/runtime boundary is **SUPPLIER_QUOTES**, retaining server-authoritative coverage, completion, currentness, warnings, independence and permitted actions under A12/A13/A14 authority. After COMPLETE, `NO_AUTHORIZED_DOWNSTREAM_ACTION` remains product truth. **SUPPLIER_SELECTION and APPRAISAL_RESULT are UNAUTHORIZED**; roadmap direction below is not activation. Membership mutation, new RBAC and downstream runtime require separately assigned owning tasks.

Retained vertical order below is roadmap direction, not authorization to start the next stage:

```text
ASSET_REVIEW
→ ASSET_WORKBENCH
→ PRICE_EVIDENCE
→ SUPPLIER_QUOTES
→ SUPPLIER_SELECTION
→ APPRAISAL_RESULT
```

The final Appraisal Result must expose authoritative data that can feed a document `DataSnapshot`.

#### #252 target dependency order — 2026-11-28

1. [AUTH-02](https://github.com/Reguluspt/valora-engineering/pull/264#issuecomment-7238851456) is CERTIFIED for the accepted [Successor v1.2](plan/VALORA_252_SUCCESSOR_ADR_DRAFT_v1.2.md) documentation. [RT-A RO](https://github.com/Reguluspt/valora-engineering/issues/252#issuecomment-7239783032) is ACCEPTED_STATIC_WITH_ERRATA. D01-A/D02-A/D03-R1 are APPROVED. [Physical Contract R1](plan/VALORA_252_RT_A_PHYSICAL_CONTRACT_R1.md) is PROPOSED, R1 docs certification PENDING and technical proof NOT_RUN.
2. [#203 UAT disposition](https://github.com/Reguluspt/valora-engineering/issues/203#issuecomment-7238885579) is BLOCKED, business UAT NOT ACCEPTED, with only the B10 disposition prerequisite SATISFIED. [B01–B10](plan/VALORA_252_TECHNICAL_RECONCILIATION_AND_DOR_V1.md#open-blockers) stay OPEN and runtime DoR stays NOT READY. Keep #199/R2 protected and retain the SUPPLIER_QUOTES v1 cap. ADR0051 stays PROPOSED.
3. Under separate authorized tasks and proof, retain **RT-A → RT-B → DOC-Q → RT-C → RT-D**. RT-A covers policy/working-source proof and recovery, RT-B group/trio/draft grid and reuse, DOC-Q the smallest approved real quotation template and field/byte verification, RT-C actual sent/returned confirmation, exact coverage and KB candidate handoff, RT-D derived selection and one APPRAISAL_RESULT completion with independent evidence. DOC-Q needs separately granted DOC-G1–8 scope for these quotation artifacts only.
4. [OFFICIAL-CASE-PROFILE](design/VALORA_OFFICIAL_CASE_PROFILE_CONTRACT_V1.md) covers S09/S10 on the same Project, with B06 and its own runtime task. Complete only the approved fields/registry actually consumed by each authorized template before that consumer. Report/certificate and release readiness, #222 carry-forward and follow-on grid/product work retain their own scope. [#255 static audit](https://github.com/Reguluspt/valora-engineering/issues/255#issuecomment-7233060782).

### OS-G3 — Document Runtime

When the business loop reaches the document critical path:

#### DOC-G1 Office analyzer read-only proof
Use the first real report template as golden evidence. Prove source immutability, deterministic
structure extraction, tables/merge/header/footer/fields/images, bounded resources and reference-render comparison.

#### DOC-G2 Template IR + locator
Create TIR v1, normalizer, structural fingerprints and multi-signal locator.

#### DOC-G3 Golden structural baseline
Golden fixtures are evidence, never implementation authority.

#### DOC-G4 Data Model Registry
Stable canonical Field IDs, datatype/cardinality/sensitivity/allowed document roles/formatter contract.

#### DOC-G5 Compiler
Compile confirmed mappings into `CompiledTemplateManifest`. Initial mapping may be human-driven.

#### DOC-G6 Deterministic Fill Engine
Minimum DOCX features:
- scalar;
- repeating rows;
- ownership enforcement;
- deterministic formatters;
- bounded conditional/computed rules;
- immutable candidate output.

No runtime LLM.

#### DOC-G7 Verification
Minimum structural + visual acceptance before official generation.

#### DOC-G8 Generation / Revision boundary
`GeneratedDocumentCandidate → explicit accept → DocumentRevision`.

#### DOC-G9 Working Change Review
Implement ADR 0045:
notification/focus/freshness → revalidate → `DocumentChangeCandidate` → Old/V/W → review → human commit.

`DocumentChangeCandidate` is a domain/read-model inside existing `DOCUMENT_SYNC_REVIEW`; it does not create a new canonical stage or standalone business workflow screen.

### OS-G4 — Release / Publishing

Build real release domain:
- `ReleasePlan`;
- readiness;
- exception decisions;
- explicit idempotent Release Confirmation / publish command;
- exact-revision `ReleaseManifest` binding as the confirmed publish consequence;
- unknown-result recovery;
- immutable published projection.

Do not reuse legacy QC/reviewer workflow or `DocumentPackage` as a ReleaseManifest shortcut.
Accepted `DocumentRevision` is already immutable document authority; do not add a standalone `Khóa phiên bản` stage/screen. Publishing binds exact accepted revisions into the ReleaseManifest.

Supporting Phiếu KSCL as a document type does not create a KSCL workflow stage.

### OS-G5 — Template Intelligence / Fidelity expansion

After minimum deterministic document runtime exists:
- AI Template Mapper;
- advanced visual QA;
- Template Family + structural diff + mapping transfer;
- generic adaptation to new company templates;
- extended document set;
- package-part/relationship/style/numbering/media fidelity;
- dual-render conformance.

AI mapping remains proposal-only.

**OS-G5 / OS-G7 boundary:** OS-G5 may freeze AI-assisted template UX/task contracts, provider-neutral interfaces and deterministic/rule-based candidate mapping needed for template intelligence. Any LLM/external-provider execution, `AITaskRun` runtime, model routing or provider fallback is OS-G7 runtime and remains gated by the AI Master Plan unless an explicit Product Owner decision authorizes a narrower exception.

### OS-G6 — Product Completion

The [Product Completion and Visual Convergence Plan v1](plan/VALORA_OS_G6_PRODUCT_COMPLETION_AND_VISUAL_CONVERGENCE_PLAN_V1.md) formalizes the following sequence after required OS-G2→OS-G5 functional closure:

| Gate | Required purpose |
| --- | --- |
| OS-G6.0 | Product Scope Freeze / Rebaseline |
| OS-G6.1 | Functional North-star E2E Candidate |
| OS-G6.2 | VALORA Internal Business Trial |
| OS-G6.3 | UX Reconciliation |
| OS-G6.4 | Design-System Hardening |
| OS-G6.5 | Visual Convergence |
| OS-G6.6 | Accessibility + Visual Regression |
| OS-G6.7 | Exact-SHA Product Completion Certification |

G6.1 proves the authorized Pre-case → Appraisal Core → PRICE_EVIDENCE → SUPPLIER_QUOTES → SUPPLIER_SELECTION → APPRAISAL_RESULT → Document → Release journey; final polish is not required at that candidate step. It retains unified contextual lineage, cross-product states, Resume context, template/document fidelity and negative/tenant/provider-uncertain paths. Listing future stages grants no current activation.

G6.2 is an Internal Business Trial, not Formal UAT. G6.3 routes presentation findings to G6, interaction/UX findings without authority change to a Product Owner UX decision then G6, and domain/workflow semantics back to the owning domain gate. Final baseline = approved UI/UX authority + trial findings + current authoritative workflow; current semantics win over obsolete mockup semantics.

G6.7 requires Domain, API, Case State, North-star E2E, trial findings resolved/adjudicated, Design System, Visual Convergence, Accessibility, Visual Regression and exact-main CI all PASS. Only Gate Owner certification on the exact accepted SHA establishes **OS-G6 PRODUCT COMPLETION — CERTIFIED / Software Completion**. This governance plan starts none of those implementation gates.

### Windows Preview / Formal UAT — after OS-G6 Software Completion

Formal Windows Preview/UAT follows certified Software Completion, including Final Visual Convergence. It cannot compensate for incomplete product runtime. Separately authorized architecture/foundation work remains subject to ADR 0050 and does not reorder this acceptance gate.

### OS-G7 — Valora Intelligence Platform & Assistant

OS-G7 follows Windows Preview / Formal UAT in this roadmap; runtime activation remains **after stable OS-G6 Product Completion and closure of the authoritative operating loop**, under explicit task/provider gates. Architecture/design may be frozen earlier so OS-G1→OS-G6 remain AI-readable-by-design without activating AI. Future Assistant UI should reuse hardened Valora presentation components rather than introduce a separate visual language.

Master architecture: `docs/architecture/VALORA_AI_MASTER_PLAN_V1.md`.

#### OS-G7.0 — AI Authority & Contract Freeze
Master Plan, ADR 0033/0034 reconciliation, risk taxonomy, Assistant authority, AI-readable domain contract and initial task catalog. Documentation/design only; no provider calls.

#### OS-G7.1 — AI Runtime Provenance Foundation
`AITaskRun`, append-only `AITaskAttempt`, `AIContextManifest`, `DecisionEpisode`, `RetrievalIndexRelease`; reuse compatible `LearningFeedbackEvent`; bind to existing durable `TaskJob`/worker, no second AI queue.

#### OS-G7.2 — Task Registry, Model Policy & Provider Gateway
Versioned task/input/output/prompt/schema registry, model policy, provider-neutral gateway, deterministic/mock path first, redaction/data-policy and explicit evaluated fallback.

#### OS-G7.3 — Context & Retrieval Engine
Task-specific Context Assembler, reproducible `AIContextManifest`, structured/SQL/full-text/domain retrieval first, optional embeddings as derived projections, claim-to-source citation contract and versioned retrieval releases.

#### OS-G7.4 — Valuation Knowledge v1
First bounded pack: Machinery & Equipment + Comparison Approach + Vietnam + Vietnamese; versioned methodology, evidence semantics, comparable criteria, adjustment reasoning and professional control rules.

#### OS-G7.5 — Typed Tool Registry
Tenant-safe read tools over Case State, assets, evidence, quotes, knowledge, dossiers, pricing and documents; no generic SQL/database mutation tool.

#### OS-G7.6 — Appraisal Intelligence Task Pack v1
Start with bounded R0/R1 tasks such as case summary, next-action/blocker explanation, historical asset search, evidence summary/missing detection and price-deviation explanation. AI may draft/propose; it does not approve final price.

#### OS-G7.7 — Valora Assistant
Project/case/stage/asset-aware, Vietnamese-first, Fluent 2 light, tool-enabled and citation-grounded. Conversation history is UX context, not business truth. Provider failure must leave normal VALORA workflow usable.

#### OS-G7.8 — Evaluation, Shadow & Release
Versioned evaluation corpus with leakage controls; shadow execution and independent human comparison; model/prompt/retriever regression, latency/cost and unsupported-claim/citation metrics; capability-specific release, rollback and kill switch.

#### OS-G7.9 — Controlled Automation
Promotion lifecycle: shadow → review-only → active suggestion → narrowly evaluated reversible R2. Deny-by-default `ExecutionPolicy`. R3 official mutation remains authenticated human command; R4 final price/professional approval/signature/release remains human-only.

AI never compensates for missing domain facts or missing authoritative commands.

**Cross-cutting prerequisite effective now:** every OS-G1→OS-G6 vertical slice must expose durable facts, Case State/Next Action, blocker/warning/stale semantics, evidence/lineage references and authoritative version tokens so later AI does not reverse-engineer UI state.

## 11.1 Deployment/client v1 integration — Issue #89

[ADR 0050](adr/0050-linux-server-windows-native-client.md) records the accepted architecture before formal Preview: Linux single-node Server / Docker Engine + Compose, HTTPS LAN, WinUI 3 + WebView2 Evergreen, server-hosted React/Fluent 2 light, typed allowlisted native bridge and MSIX. Server retains all business/auth/tenant/document/worker authority; Windows and React are presentation/OS integration surfaces. No local LLM/model weights/GPU or AI dependency for core workflow; provider-backed AI stays OS-G7 gated.

This does not reorder OS-G0→OS-G7 or open ASSET_WORKBENCH+. The [Windows Client plan](plan/VALORA_WINDOWS_CLIENT_V1_PLAN.md) defines WIN-0 solution/CI → WIN-1 shell → WIN-2 auth/reconnect → WIN-3 bridge → WIN-4 integration → WIN-5 MSIX → WIN-6 formal UAT. Only explicit Product Owner architecture/skeleton tasks may start before Software Completion; plans alone never authorize runtime. WIN-6 / [Windows Preview](implementation/VALORA_WINDOWS_PREVIEW_TASK_BRIEF.md) remains after OS-G0 through OS-G6 Software Completion on an exact accepted SHA and cannot fill missing product runtime.

The [Linux Server plan](plan/VALORA_LINUX_SERVER_V1_PLAN.md) separately covers TLS/private networks, secrets, persistent data, migrations/readiness, encrypted backup/restore and operations. Linux Deployment Pilot is a separate explicit owner gate; Windows UAT does not certify server operations or automatically grant cloud staging/production. Existing dated status snapshots above are not live-state certification; broader product-status reconciliation is deferred to Issue #90.

## 12. Mapping from the Template/Fill technical proposal

| Technical workstream | Unified placement |
|---|---|
| OfficeCLI read-only spike | OS-G3 / DOC-G1 |
| Template IR | OS-G3 / DOC-G2 |
| first report golden structural baseline | OS-G3 / DOC-G3 |
| Data Model Registry | OS-G3 / DOC-G4 |
| Template Compiler | OS-G3 / DOC-G5 |
| DOCX Fill Engine | OS-G3 / DOC-G6 |
| minimum visual QA | OS-G3 / DOC-G7 |
| AI Template Mapper | OS-G5 |
| advanced Visual QA | OS-G5 |
| Template Family / Adaptation | OS-G5 |
| OfficeCLI production mutation | future separate conformance decision; not authorized |

## 13. Immediate sequence

1. Authority + Fluent 2 light visual-system + branch closeout.
2. Pre-case product closure.
3. Appraisal Core vertical slices.
4. Start Document Runtime only when it becomes the real business critical path or a concrete earlier
   blocker proves the need.
5. Release/Publishing.
6. Template intelligence/fidelity expansion.
7. OS-G6.0→OS-G6.7 Product Completion, including Internal Business Trial, UX reconciliation, Final Visual Convergence and exact-SHA certification.
8. Windows Preview / Formal UAT after Software Completion.
9. Valora Intelligence Platform & Assistant — execute OS-G7.0→OS-G7.9 only under explicit gates after stable Product Completion; provider/runtime activation remains downstream of authoritative-loop completion.

## 14. Governing principles

> VALORA must complete the business operating loop before optimizing platform sophistication.

> DocumentRevision means that VALORA has officially accepted a document version.

> AI, Office tools, Word and OneDrive may observe, analyze, render or recommend, but authoritative
> mutation always passes a domain-controlled, human-confirmed boundary.

> Template intelligence serves Appraisal OS; Appraisal OS must not become an Office-platform project.

> UI/UX Handoff v2.3 defines product semantics and visual authority; this roadmap sequences implementation and must not silently redesign the product.

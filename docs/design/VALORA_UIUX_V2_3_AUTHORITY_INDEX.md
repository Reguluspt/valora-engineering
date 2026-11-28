# VALORA UI/UX v2.3 — Authority Index

**Status:** Canonical UI/UX reading order for v2.3
**Consolidation:** 21/09/2026 — `Working Change Observation / DocumentChangeCandidate / Human Commit Contract v1`.
**Visual-governance reconciliation:** 2026-10-07 — Product Owner decision [Issue #142](https://github.com/Reguluspt/valora-engineering/issues/142).
**Authority roles:** `VALORA_UIUX_HANDOFF_v2.3.md` + this index + applicable addenda govern product semantics, workflow, IA, interaction and **Microsoft Fluent 2 light** visual baseline. `docs/VALORA_APPRAISAL_OS_UNIFIED_ROADMAP_V2_3.md` governs development sequencing / architecture integration. `docs/architecture/VALORA_AI_MASTER_PLAN_V1.md` details OS-G7 architecture only; it does not override this UI/UX authority or authorize provider AI by itself.

## Deployment/client architecture scope — 2026-10-03

[ADR 0050](../adr/0050-linux-server-windows-native-client.md) records Issue #89's accepted Linux Server + HTTPS LAN + WinUI 3/WebView2 + server-hosted React/Fluent 2 light + typed native bridge + MSIX decision. Native shell/web frontend are not business authority; current UX/semantic contracts remain unchanged and React is not rewritten to WinUI. Server v1 has no local LLM/GPU dependency; OS-G7 remains gated. Architecture/skeleton needs an explicit owner task; formal Windows Preview/UAT stays after Software Completion and Linux Deployment Pilot is separate. See the [Windows plan](../plan/VALORA_WINDOWS_CLIENT_V1_PLAN.md) and [Preview brief](../implementation/VALORA_WINDOWS_PREVIEW_TASK_BRIEF.md).

## Frontend implementation architecture — 2026-10-04

The Product Owner-approved [Frontend Architecture Rule](../architecture/VALORA_FRONTEND_ARCHITECTURE_RULE.md) governs how approved UI/UX is implemented: presentation layering, dependency direction, reusable components, incremental migration and applicable frontend PR acceptance checks. The UI/UX master and current addenda continue to govern product semantics, workflow UX, interaction, visual baseline and Microsoft Fluent 2 light product language.

**Product/UI authority → Frontend implementation architecture → rendered presentation.** The implementation rule does not replace UI/UX authority; existing product/semantic authority wins if visual/example wording conflicts. Server/domain remains business authority, and the Windows native shell retains only bounded OS/native capabilities under ADR 0050.

## 0. Visual authority

Current product visual language is **Microsoft Fluent 2 light, desktop-first, Vietnamese-first, data-heavy/table-first**. Approved visual baselines/mockups are authority. Astryx is historical/low-level reference only; retained Astryx primitives must be fully remapped and must not introduce dark/cyan/glassmorphic language.

Mockups govern visual grammar, layout, hierarchy, density, Fluent 2, drawer/table composition and navigation patterns. **Current authoritative workflow/domain semantics always win over obsolete mockup semantics**; do not blindly pixel-clone historical references. Final OS-G6 baseline reconciles approved UI/UX authority + VALORA Internal Business Trial findings + current authoritative workflow, with explicit Product Owner UX decisions where needed. Preserve historical evidence.

Part 2C `PR-00 → PR-13` remains historical implementation-closure evidence; its sequencing is superseded by the Unified Roadmap v2.3, while still-current UX/business contracts remain valid.

### 0.1 Visual acceptance and OS-G6 completion

The [G6 Product Completion and Visual Convergence Plan](../plan/VALORA_OS_G6_PRODUCT_COMPLETION_AND_VISUAL_CONVERGENCE_PLAN_V1.md) is the current detailed planning reference under the Unified Roadmap; it does not replace the UI/UX master or open implementation.

**Level 1 — Continuous Visual Integrity, OS-G2→OS-G5:** functional correctness first, while every new/materially changed surface preserves Fluent 2 light, tokens, shared components, usable hierarchy, no broken layout, explicit loading/empty/error/stale/conflict/denied/uncertain states, basic keyboard/focus/accessibility and no serious IA contradiction. No product-wide pixel-perfect requirement, feature-local visual system or architecture debt requiring G6 rewrite. Existing task-specific golden checks remain required.

Only controlled presentation deviations preserving usability, IA and architecture may be recorded for G6 in the [Visual Debt Register](../plan/VALORA_OS_G6_PRODUCT_COMPLETION_AND_VISUAL_CONVERGENCE_PLAN_V1.md#11-lightweight-visual-debt-register). Architecture violations and serious usability/IA issues must be fixed in their owning tasks.

**Level 2 — Final Visual Convergence, OS-G6:** typography, spacing, density, surface hierarchy, borders/elevation, navigation, page headers, command bars, grids, drawers, forms, dialogs, status semantics, loading/empty/error, desktop composition, cross-product consistency and golden screenshots. OS-G6 MUST NOT close without this, accessibility, visual regression and exact-SHA Product Completion acceptance.

OS-G6.0→G6.7: Scope Freeze / Rebaseline → Functional North-star E2E Candidate → VALORA Internal Business Trial → UX Reconciliation → Design-System Hardening → Visual Convergence → Accessibility + Visual Regression → Exact-SHA Certification. Final polish is not required at G6.1. The Internal Business Trial is not Formal UAT; presentation-only findings resolve in G6, interaction/UX without authority change requires a Product Owner UX decision then G6, and domain/workflow semantics return to the owning domain gate.

Formal Windows Preview/UAT remains after OS-G6 Software Completion; OS-G7 follows stable Product Completion and the roadmap's Preview/UAT gate. Future Assistant should reuse hardened presentation components. This reconciliation grants no Visual Convergence, Windows or AI implementation authority.

### 0.2 External Design Skill Advisory Policy

External design skills are **ADVISORY ONLY** under the binding [Product Owner policy and pinned upstream evidence](../plan/VALORA_OS_G6_PRODUCT_COMPLETION_AND_VISUAL_CONVERGENCE_PLAN_V1.md#12-external-design-skill-advisory-policy): explicit current Product Owner / Valora UIUX authority > current domain/workflow/server truth > Valora Frontend Architecture + Fluent 2 + tokens + shared components > approved visual baselines + Internal Business Trial findings > external heuristics. This precedence never elevates obsolete image semantics above current business truth.

During OS-G2→OS-G5 use primarily visual audit/advice, preferring `redesign-existing-projects` where relevant. `gpt-taste` is not default authority for core Valora UI; other styles such as `minimalist-ui` contribute isolated compatible heuristics, never a full design system. G6.3→G6.5 may use stronger visual auditing after business authority is correct. `image-to-code` may analyze approved references; current semantics still win. External visual review supplements and never replaces required security/domain/high-risk reviewers.

Record exact revision/version when used; do not pull moving main into gated work or add Taste Skill as project/runtime dependency. The reviewed revision is `b482f7a970abb98c4108d4a9f761e458c64cefc8` (MIT), with experimental default v2 excluding dashboards, tables and multi-step product UI. Advisory dials (variance 2–3, motion 1–2, density 7–8) are not tokens/domain rules. Future internal `valora-ui-visual-quality` needs a separate bounded task.

### 0.3 Current certified product boundary — dated verification, 2026-10-07

[A14 / Issue #139](https://github.com/Reguluspt/valora-engineering/issues/139#issuecomment-6041091878) is CERTIFIED/CLOSED at main `dbcc4f5ca39803dffa360e4eddba064156335dd3`, [exact-main CI #625 / run 37639051093](https://github.com/Reguluspt/valora-engineering/actions/runs/37639051093) SUCCESS. Certified product/runtime boundary = **SUPPLIER_QUOTES**. After COMPLETE, `NO_AUTHORIZED_DOWNSTREAM_ACTION` remains product truth; **SUPPLIER_SELECTION and APPRAISAL_RESULT are UNAUTHORIZED, full OS-G2 PARTIAL / INCOMPLETE**. Future stage descriptions and visual references below are target authority, not runtime activation. Re-fetch live main before any task; this is dated evidence.

## 1. Thứ tự đọc hiện hành
1. `VALORA_UIUX_HANDOFF_v2.3.md` — canonical master.
2. `VALORA_UIUX_HANDOFF_v2.3_WORKING_CHANGE_OBSERVATION_REVIEW_CONTRACT_ADDENDUM.md` — **Baseline `Working Change Observation / DocumentChangeCandidate / Human Commit Contract v1`**; semantic authority mới hơn cho Working-copy re-import/review và Document Revision commit boundary.
3. `VALORA_UIUX_HANDOFF_v2.3_AUDIT_LINEAGE_ENTRYPOINT_BASELINE_ADDENDUM.md` — **Baseline `Audit / Lineage Entry-point Consistency Contract v1` + visual `Audit & Lineage Entry-point Pattern Board — Iteration 1`**.
4. `VALORA_UIUX_HANDOFF_v2.3_M365_RETURN_REVALIDATION_VISUAL_BASELINE_ADDENDUM.md` — **Baseline visual `M365 Return & Revalidation — Iteration 1`**.
5. `VALORA_UIUX_HANDOFF_v2.3_M365_RETURN_REVALIDATION_CONTRACT_ADDENDUM.md` — **Baseline `Microsoft 365 Return / Revalidation Contract v1`**; semantic authority thắng nếu visual wording minh họa khác contract.
6. `VALORA_UIUX_HANDOFF_v2.3_CROSS_PRODUCT_STATE_PATTERN_BASELINE_ADDENDUM.md` — Baseline `Cross-product Empty / Loading / Error / Retry Contract v1` + `Cross-product State Pattern Board — Iteration 1`.
7. `VALORA_UIUX_HANDOFF_v2.3_POST_PUBLISH_SUCCESS_BASELINE_ADDENDUM.md` — Baseline `Đã phát hành — Iteration 1`.
8. `VALORA_UIUX_HANDOFF_v2.3_CASE_OVERVIEW_ORCHESTRATION_BASELINE_ADDENDUM.md` — Baseline `Tổng quan hồ sơ — Orchestration Hub — Iteration 2`.
9. `VALORA_UIUX_HANDOFF_v2.3_NCC_SELECTION_BASELINE_ADDENDUM.md` — Baseline `Chọn NCC đã xác nhận giá — Iteration 1`.
10. `VALORA_UIUX_HANDOFF_v2.3_KNOWLEDGE_LINEAGE_HISTORY_BASELINE_ADDENDUM.md` — Baseline `Lịch sử & nguồn gốc — Iteration 1`.
11. `VALORA_UIUX_HANDOFF_v2.3_HISTORICAL_DOSSIER_BASELINE_ADDENDUM.md` — Baseline `Hồ sơ cũ — Iteration 1`.
12. `VALORA_UIUX_HANDOFF_v2.3_KNOWLEDGE_REVIEW_BASELINE_ADDENDUM.md` — Baseline `Cần rà soát tri thức — Iteration 1`.
13. `VALORA_UIUX_HANDOFF_v2.3_KNOWLEDGE_MANAGEMENT_BASELINE_ADDENDUM.md` — Baseline `Quản lý Kho tri thức — Iteration 1`.
14. `VALORA_UIUX_HANDOFF_v2.3_RELEASE_CONFIRMATION_BASELINE_ADDENDUM.md` — Baseline Xác nhận phát hành.
15. `VALORA_UIUX_HANDOFF_v2.3_RELEASE_EXCEPTION_REVIEW_BASELINE_ADDENDUM.md` — Baseline Xem lại & xử lý ngoại lệ.
16. `VALORA_UIUX_HANDOFF_v2.3_RELEASE_PREPARATION_BASELINE_ADDENDUM.md` — Baseline Chuẩn bị bộ phát hành.
17. Các addendum Bulk Sync, Custom Template, Document Set, Generation/Sync, Managed Regions, Sync-Version và Fill Engine. Với NCCQ/NCC Selection/Result, áp dụng đối chiếu authority ngay bên dưới.
18. `VALORA_USER_FLOW_MINDMAP_v2.3.md` — support flow; không override master.

### NCCQ Iteration 7 — target authority (2026-11-28)

[quyết định PO #252](https://github.com/Reguluspt/valora-engineering/issues/252#issuecomment-7232992154) chi phối phạm vi thiết kế NCCQ được cập nhật. [Baseline Iteration 7 / Prototype 04](assets/VALORA_NCCQ_BASELINE_v2.3.md) thay Iteration 6 về giao diện NCCQ đích. [Workflow v2](VALORA_NCCQ_WORKFLOW_CONTRACT_V2.md) quy định thứ tự xác nhận nguồn/giá, ba NCC theo nhóm, phạm vi giá đề xuất, xác nhận thật và dữ liệu báo cáo. [Editable Data Grid v1](VALORA_EDITABLE_DATA_GRID_CONTRACT_V1.md) và [Knowledge Reuse v1](VALORA_NCCQ_KNOWLEDGE_REUSE_CONTRACT_V1.md) mô tả tương tác và tái sử dụng đã duyệt; hợp đồng vật lý nằm trong DoR.

[Bổ sung của PO về Kho tri thức NCC](https://github.com/Reguluspt/valora-engineering/issues/252#issuecomment-7233544880) giới hạn chức năng ở tái sử dụng dữ liệu NCC và lịch sử giá thực tế đã xác nhận. Hồ sơ tiếp tục quản lý ngày/hạn, chứng từ và xác nhận báo giá.

Áp dụng [Successor #252 v1.2](../plan/VALORA_252_SUCCESSOR_ADR_DRAFT_v1.2.md) và [bảng supersession theo điều khoản](../plan/VALORA_252_TECHNICAL_RECONCILIATION_AND_DOR_V1.md#clause-specific-supersession) cho sáu quyết định PO đã duyệt. Giữ S17 Iteration 3 cho chi tiết, ngoại lệ và lineage. NCC Selection Iteration 1, ADR 0039, ADR 0051 (PROPOSED) và v1.1 giữ vai trò hồ sơ trước đó. Thiết kế đích giữ checkpoint từ exact group-slot proof, chốt một lần tại APPRAISAL_RESULT và giữ [Profile S09/S10](VALORA_OFFICIAL_CASE_PROFILE_CONTRACT_V1.md). [AUTH-02 đã được chứng nhận](https://github.com/Reguluspt/valora-engineering/pull/264#issuecomment-7238851456). Mỗi gói triển khai cần được cấp quyền riêng. [CODEX](../../CODEX.md#price-evidence-and-supplier-quotes-certified-scope-vs-approved-design) giữ A9–A14 là runtime v1.

**RT-A R1 — 2026-11-28.** Áp dụng [D03-R1 đã duyệt](https://github.com/Reguluspt/valora-engineering/issues/252#issuecomment-7240299141) và [bổ sung Nguồn giá & Chứng cứ](VALORA_UIUX_HANDOFF_v2.3_PRICE_EVIDENCE_AUTHORITY_ADDENDUM.md#d03-r1--tái-sử-dụng-nguồn-giá-tham-khảo-v2) cho nguồn tham khảo độc lập v2. Người thẩm định chọn nguồn trong bước làm việc hiện có, không có thao tác gia hạn hoặc hạn rà soát bắt buộc. [Hợp đồng vật lý RT-A R1](../plan/VALORA_252_RT_A_PHYSICAL_CONTRACT_R1.md) ở trạng thái PROPOSED, chứng nhận tài liệu PENDING và kiểm chứng kỹ thuật NOT_RUN.

## 2. Audit / Lineage entry-point authority
`Audit / Lineage Entry-point Consistency Contract v1` + `Audit & Lineage Entry-point Pattern Board — Iteration 1` là cross-product traceability/navigation authority. Đây không phải workflow checkpoint, không tạo màn `Audit toàn hệ thống` và không tạo audit subsystem mới.

5 entry point chuẩn:
- `Xem lịch sử thay đổi` — ai làm gì, khi nào, thay đổi gì.
- `Xem nguồn gốc` — dữ liệu/giá trị đến từ đâu.
- `Xem quyết định` — ai xác nhận/chọn/xử lý và vì sao.
- `Xem phiên bản` / `Xem chuỗi phiên bản` — version/snapshot lineage.
- `Xem Release Manifest` — release bind chính xác những Document Revision nào.

Context-first rule: entry point đặt gần business object cần truy vết; chỉ hiện capability có ý nghĩa. Không dùng generic `Xem Audit` trên toàn sản phẩm. `AuditEvent`, `UserActionLog`, `KnowledgeLineage`, `IdentityDecisionLog` và các persistence primitives khác không phải primary UI labels.

Deep-link phải giữ context + `return_target` để quay lại đúng asset line/document/knowledge item/quote/release. Missing/broken link phải hiển thị `Chưa được ghi nhận`, `Không khả dụng` hoặc `Không còn quyền truy cập` theo tình trạng thật; không suy diễn lineage, tự bind source thay thế hoặc che lỗi thành Empty.

Domain histories vẫn độc lập: case/price history, Knowledge lineage, Document lineage và Release history có thể deep-link qua lại nhưng không duplicate thành một timeline toàn cục. Visual board là pattern authority cho decision tree, cross-product entry-point map, context contract, lineage mental models, missing-link behavior, UX/access rules và Do/Don't.

Nếu visual wording mâu thuẫn semantic contract/domain authority, semantic/domain authority thắng.

## 3. Microsoft 365 Return / Revalidation authority
Semantic contract + visual baseline hiện đã khóa.

Canonical flow:
`Mở trong Word → ghi nhận handoff context → return/focus/explicit refresh/action cần freshness → BACKGROUND_REFRESH → revalidate M365 state → classify → derive sync/readiness → continue/review/conflict/recovery`.

Canonical classifications:
`NO_CHANGE | EXTERNAL_CHANGE_OUTSIDE_MANAGED | EXTERNAL_CHANGE_IN_MANAGED | FILE_REPLACED_OR_MOVED | ACCESS_UNAVAILABLE`.

Visual baseline `M365 Return & Revalidation — Iteration 1` gồm high-level return flow, 5 outcome cards, state UI examples, three-way comparison, conflict decision surface, background revalidation indicator và mandatory principles. Đây là integration/state pattern, không phải workflow checkpoint.

Hard semantics: quay lại không đồng nghĩa Word đã đổi; M365 version mới không tự tạo Document Revision; ngoài Managed Region không mặc định conflict; user edit trong Managed Region không silent overwrite; conflict dùng three-way semantics `Old snapshot | VALORA current | Word current`; không fake sync/publish readiness khi freshness chưa xác minh; published revision/release immutable; reconnect phải revalidate trước mutation phụ thuộc freshness.

Revalidation feed vào document/release readiness và Global Case State stale/blocking/next-action. Frontend không dựng workflow truth riêng. Nếu wording minh họa của visual mâu thuẫn semantic contract, contract thắng.

## 3.1 Working Change Observation / DocumentChangeCandidate authority

Product Owner đã chốt `Working Change Observation / DocumentChangeCandidate / Human Commit Contract v1`.

Canonical flow:

```text
VALORA Revision N
→ Working copy
→ Word Save
→ notification/focus/freshness trigger
→ AUTO REVALIDATION
→ verified DOCX read khi cần
→ Managed Region diff
→ Old / V / W
→ DocumentChangeCandidate + recommendation
→ user review/confirmation
→ approved revision command
→ Revision N+1
```

Hard semantics:
- notification chỉ là stale/wake-up signal, không phải business authority;
- automatic revalidation/analysis được phép đọc, diff và đề xuất nhưng không mutate business truth;
- DocumentChangeCandidate không phải Document Revision;
- Word Save / M365 version / revalidation không tự tạo Revision;
- Word-only Managed Region edit là proposal/review, không phải synthetic three-way conflict;
- true conflict dùng `Old | VALORA | Word` và explicit human decision;
- candidate stale/superseded phải re-review;
- `DOCUMENT_SYNC_REVIEW` không tạo stage thứ 17; user-facing ưu tiên `Rà soát thay đổi tài liệu`;
- safety revalidation bắt buộc trước Revision / Sync / Publishing mutation phụ thuộc freshness.

Preferred UX: `Đã phát hiện thay đổi từ Word → Xem & xác nhận thay đổi`; fallback `Kiểm tra thay đổi`. Nếu còn label `Nhập thay đổi`, nó chỉ bắt đầu review pipeline, không đồng nghĩa immediate `NEXT_REVISION`.

ADR 0045 là architecture authority cho subscription/delta observation, DocumentChangeCandidate và human-confirmed revision boundary.

## 4. Cross-product state authority
`Cross-product Empty / Loading / Error / Retry Contract v1` là state-presentation và recovery authority dùng chung toàn VALORA. Nó không thay Error Registry; Error Registry vẫn là message authority, còn State Contract phân loại state, scope, surface, recovery action và preserve/replace behavior.

Canonical states:
`INITIAL_LOADING | SECTION_LOADING | BACKGROUND_REFRESH | PROCESSING | EMPTY_FIRST_USE | EMPTY_NO_RESULTS | EMPTY_NOT_APPLICABLE | EMPTY_COMPLETED | INLINE_ERROR | SECTION_ERROR | PAGE_ERROR | FATAL_ERROR | STALE_DATA | VERSION_CONFLICT | OFFLINE | RECONNECTING | PARTIAL_SUCCESS`.

Hard invariants: Empty không che Error; Loading khác Processing; usable data không blank khi refresh; retry phải thật/đúng scope; mutation không blind retry khi commit chưa xác định; 409 không last-write-wins; partial failure giữ phần thành công; Warning không tự thành Blocking; Offline không fake success; local draft không đồng nghĩa persisted; technical detail không phải primary copy; search error không là No Results; không spinner vô hạn cho durable job; frontend không dựng fallback business state machine khi API/projection authority lỗi; một primary recovery CTA/context.

## 5. Post-Publish Success authority
`Đã phát hành` là success/read-only result state sau `Xác nhận phát hành` commit thành công, không phải bước thứ 4 của Publishing. UI chỉ hiển thị khi Release Manifest final commit hợp lệ. Published release/revisions immutable; muốn thay đổi phải tạo revision/release mới.

## 6. Tổng quan hồ sơ / orchestration authority
`Tổng quan hồ sơ` là project-level orchestration hub. Case State dựa trên business facts và sở hữu primary Next Action. [OFFICIAL-CASE-PROFILE](VALORA_OFFICIAL_CASE_PROFILE_CONTRACT_V1.md) bổ sung thao tác xem/bổ sung metadata theo quyền, với field bắt buộc kiểm tại consumer thực sự dùng. Resume vẫn theo blocker/stale hiện hành.

## 7. NCC Selection authority
Trong v2 đích, server suy ra `SUPPLIER_SELECTION` sau SUPPLIER_QUOTES từ đúng ba slot có xác nhận thật hiện hành cho từng dòng của mỗi nhóm. Thao tác của người dùng là thiết lập nhóm và xác nhận báo giá thật. [Addendum Selection](VALORA_UIUX_HANDOFF_v2.3_NCC_SELECTION_BASELINE_ADDENDUM.md) lưu thiết kế Iteration 1 lịch sử. [Addendum Kết quả](VALORA_UIUX_HANDOFF_v2.3_FINAL_RESULT_BASELINE_ADDENDUM.md) quy định một lần chốt tại APPRAISAL_RESULT.

## 8. Knowledge Management authority
Supporting workspace: `Tài sản chuẩn | Cần rà soát | Hồ sơ cũ | Lịch sử & nguồn gốc`. Structured KTKT là business data; historical dossier là candidate pipeline; knowledge review cần explicit human decision; history/lineage read-only.

## 9. Publishing routing authority — complete
`Chuẩn bị bộ phát hành → Xem lại & xử lý ngoại lệ → Xác nhận phát hành [commit boundary] → Release Manifest bind exact accepted Document Revision + audit [system consequence] → Đã phát hành [success/read-only result]`. Accepted `DocumentRevision` đã immutable trước Publishing; không có lock mutation/stage riêng.
Không UI khóa riêng. Không Export PDF.

## 10. Guardrails
- Single-user.
- Vietnamese-first, Fluent 2, desktop-first, data-heavy/table-first.
- AI advisory; human-confirmed official decisions.
- Automatic Working-copy observation/analysis được phép; authoritative business mutation và Document Revision creation bắt buộc human-confirmed business write boundary.
- Không silent bypass/publish/overwrite/knowledge activation/state transition/stale reconciliation.
- Không silent retry mutation khi commit status chưa xác định.
- Không revive KSCL/QC/multi-level approval từ legacy workflow commands.
- Không fake Word/Excel editor; không export PDF.
- Published revision/release immutable.
- Một primary CTA/recovery CTA mỗi context.
- Traceability entry point phải context-first, giữ return target và không dựng `Audit toàn hệ thống`.

## 11. ADR
Global Case State projection/resume persistence; cross-product durable processing/job identity; post-publish projection; Release Manifest transaction/locking/idempotency/recovery; NCC-selection persistence/revision/stale; DossierBundle/extraction/row-alignment; knowledge activation/versioning/lineage; Managed Region merge semantics; M365 file identity/version binding, webhook/change notification, managed-region fingerprint/diff, freshness policy và revalidation audit persistence cần ADR nếu implementation thay đổi persistence/architecture. Working-copy subscription/delta observation, DocumentChangeCandidate và human-confirmed revision boundary phải tuân ADR 0045.

Audit/Lineage pattern ưu tiên reuse primitives hiện hữu. Nếu cần unified traceability projection, generic cross-domain reference persistence, lineage graph persistence hoặc thay đổi semantics của audit/lineage primitives thì phải đánh giá ADR trước khi thay đổi architecture.

## Historical handoff versions

`VALORA_UIUX_HANDOFF_v1.8.md` through `VALORA_UIUX_HANDOFF_v2.2.md` are design history. They are not current authority where v2.3 master/addenda or the Unified Roadmap provide a newer explicit decision.

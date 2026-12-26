# VALORA PM Operating Playbook v1

**Lifecycle/status:** CURRENT SUPPORTING PM OPERATING TOOLING — 2026-10-07 (PM-OPS-002 / Issue #141).
**Authority role:** Process and delivery tooling only. This document creates no product, domain, runtime, deployment, provider, RBAC, security-policy, migration or downstream-gate authority.

This playbook operationalizes the current repository process for the Project Manager / Gate Owner. It is subordinate to live Product Owner decisions, `CODEX.md`, `ENGINEERING_GUARDRAILS.md`, accepted scoped authority and the current task contract.

## Canonical references

- `CODEX.md`
- `ENGINEERING_GUARDRAILS.md`
- `docs/plan/VALORA_AGENT_OPERATING_PROTOCOL_V2.md`
- `docs/plan/VALORA_COMPACT_TASK_CONTRACT_TEMPLATE.md`
- `.agents/skills/valora-live-authority-bootstrap/SKILL.md`
- `.agents/skills/valora-session-bootstrap/SKILL.md`
- `.agents/skills/valora-dev-handoff/SKILL.md`
- `.agents/skills/valora-high-risk-gate-review/SKILL.md`
- `.agents/skills/valora-integration-closeout/SKILL.md`
- `.agents/skills/valora-worktree-resume/SKILL.md`
- `docs/architecture/VALORA_FRONTEND_ARCHITECTURE_RULE.md` when frontend scope applies.

GitHub is the source of truth for review, CI, integration and certification. Local state, chat, memory, handoff prose and historical documents cannot certify live repository state.

## 1. Operating model

Every bounded delivery slice follows:

```text
AUTHORITY READY (rebaseline + Definition of Ready + recorded delivery)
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
→ Exact-main CI
→ Certification / closure
→ Rebaseline
→ Next already-authorized slice OR stop for authority
```

A task is not complete because development is finished, a Draft PR is green or a PR has merged. Certification requires the exact post-merge `main` SHA to pass the required exact-main CI.

## 2. Responsibility model

### Product Owner

Owns product/domain decisions, scope and risk exceptions, new spend, integration and release approvals. Roadmap order does not substitute for Product Owner authority.

### PM / Architect / Gate Owner

Codex holds these roles and owns:

- live authority bootstrap and rebaseline;
- task decomposition and risk tier;
- the Compact Task Contract;
- direct assignment or real handoff, and the local Gate Board;
- architecture and QA within the accepted scope, and Gate Review;
- authorized Draft → Ready transition;
- expected-head guarded integration;
- exact-main certification and Issue closure;
- release of the next already-authorized bounded slice.

Escalate missing decisions on domain behavior, scope, invariant, risk exceptions, spending or integration authority to PO. Use existing authorization for routine in-scope decisions. Release a later product gate only under a separate accepted task.

### Dev / Codex

Owns bounded implementation, local-first verification, candidate evidence, Draft PR, frozen HEAD, reviewer packet/adjudication when required and exact-head CI evidence. Apply [V4.1](VALORA_AGENT_OPERATING_PROTOCOL_V4_1.md) for one chat per task, bounded OpenCode implementation and verified cross-task handoff. Apply automated OpenCode wake only after the separate Automation delivery is accepted and certified on exact main.

Unless the task explicitly delegates integration, Dev/Codex does not Mark Ready, merge or certify.

### Independent reviewer

Reviews one exact frozen candidate without changing official source or release state. The independent reviewer has freedom to choose necessary authorized tools under [CODEX §10.1](../../CODEX.md#101-responsibilities). Required reviewers must inspect the same HEAD independently. A changed HEAD invalidates prior candidate review evidence.

## 3. Gate Owner session startup

At a fresh session or material change, rebaseline in this order. Reuse the resulting record across roles in the same session while its facts still apply.

```text
live repository
→ main SHA
→ CODEX blob
→ exact-main CI head/completion/SUCCESS
→ current Product Gate
→ active Issue / PR / task branch
→ applicable named authority
→ conflicts
→ next authorized action
```

Return:

```text
PROJECT AUTHORITY READY: YES | NO
```

Rebaseline after at least:

- merge;
- exact-main CI result;
- Product Gate close;
- ADR acceptance;
- material blocker or scope change;
- resume where live state may have changed.

A baseline mismatch or missing prerequisite is a stop condition. Do not silently replace the task baseline and continue.

### 3.1. PM Context-First, Handoff Continuity and Continuous Learning

PO-approved operating practice (15 Dec 2026): [Context-First receipt](https://github.com/Reguluspt/valora-engineering/issues/252#issuecomment-7730705004) and [handoff clarifications](https://github.com/Reguluspt/valora-engineering/issues/252#issuecomment-7731078217). This section governs PM continuity, not new product authority, gates, tools or approval rounds.

**Resume and route.** Every PM handoff carries this stable Playbook section by path/heading, the current compact [TASK_STATE](VALORA_COMPACT_TASK_CONTRACT_TEMPLATE.md#task_state), binding task/PO references, next authorized action and STOP. Preserve that pointer across task/Issue changes. Discover live main, read this section and applicable [live-authority-bootstrap skill](../../.agents/skills/valora-live-authority-bootstrap/SKILL.md) at the verified ref, then reconcile current authority and evidence under §3. Read a needed repository skill's exact `SKILL.md` via GitHub when native discovery is unavailable; report instructions read/applied, not native invocation, and distinguish unobserved local checks. Use [C0–C3](VALORA_AGENT_OPERATING_PROTOCOL_V2.md#reference-first-context): C0/C1 first; C2/C3 only for a named dependency or justified investigation. A prior handoff is navigation, not authority or a bulk-reading checklist.

**Verify before deciding.** Route each material action to its current governing clause and actual evidence: task preparation → DoR/dependencies/acceptance; Dev handoff → authority/scope/model/resources; blocker → demonstrated cause and smallest supported remedy; UI → approved baseline/shared components; CI → exact SHA/run/attempt and required evidence; review → independent verdicts/findings; integration → PO approval/expected HEAD/tree/base; certification → exact-main CI and required evidence. Complete the existing gate, not an added gate. In TASK_STATE distinguish pending evidence from an evidenced blocker affecting a named action; missing evidence cannot pass a gate but does not prove Dev has stopped. Update at material checkpoints/interruption (target 150–250 tokens, retain essential identifiers). Do not repeat a failed approach without materially changed evidence.

**Learn continuously.** At a material finding, correction, closeout or handoff, retain only useful lessons: situation/trigger; demonstrated cause or explicitly unresolved hypothesis; actionable lesson and applicability; evidence reference; validation status and invalidation condition. Use the existing Issue/evidence for unresolved findings and candidate lessons. At closeout or handoff, identify any unincorporated reusable lesson by reference, not copied history. Promote validated lessons to the owning existing Playbook clause or skill (process), ADR/accepted contract (architecture/domain), regression test/source (engineering), or optional [OpenViking profile](VALORA_OPENVIKING_OPERATING_PROFILE_V1.md#persistence-and-privacy) under its existing privacy, budget and certification rules. Keep stable operating rules authoritative only through their approved source; memory is non-authoritative. Record and apply in-scope lessons under existing authority; obtain the required approval for changes to official rules, business semantics, scope or protected source. Consolidate duplicates and superseded lessons rather than appending permanent policy for every incident.

**Continuity check.** Before delivering a handoff, verify the stable Playbook pointer, current TASK_STATE, active authority and any unincorporated material decisions/lessons are preserved. Until an approved amendment is certified in main, retain its exact receipt/pinned source reference as an applicable overlay. At the next matching action, retrieve the relevant clause/lesson and verify current applicability, not the entire history. No automatic memory capture, new learning framework, standalone experiment or governance task per lesson. Observe §19 metrics during normal delivery.

### 3.2. Task start and decision stops

Áp dụng P01–P13 cho từng task. Dùng báo cáo ngắn ngay trong lượt làm việc. Khi đã đủ quyền, tiếp tục sau báo cáo đầu việc mà không xin duyệt lại. Luôn giữ giới hạn của [CODEX §10.1](../../CODEX.md#101-responsibilities) và hợp đồng hiện hành.

#### Before implementation

**P07 — Báo cáo skill.** Sau bootstrap và trước triển khai, báo mục tiêu, phạm vi, rủi ro, baseline, quyền, tiêu chí nghiệm thu và điểm dừng. Với mỗi skill, nêu tên, mục đích, giai đoạn và tình trạng khả dụng. Phân biệt dự kiến dùng với đã đọc và áp dụng. Nêu thiếu hụt, cách xử lý và bước bị ảnh hưởng. Thông báo bổ sung trước khi dùng skill ngoài kế hoạch.

**P13 — Chọn phương pháp Matt Pocock.** Đối chiếu bảng sau cho mọi task. Tự chọn, đọc và áp dụng skill phù hợp ở bước tương ứng. Ghi lý do cụ thể nếu bỏ qua một skill phù hợp hoặc không có skill phù hợp. Chỉ nạp tài liệu cần cho bước hiện tại. Áp dụng [quy tắc khả dụng và phương án thay thế](VALORA_AGENT_OPERATING_PROTOCOL_V2.md#task-scoped-codex-skill-routing-po-decision-2026-11-03).

| Khi thực hiện | Skill và kết quả cần có |
| --- | --- |
| Làm rõ yêu cầu, phản biện phương án | `grilling` để kiểm tra giả định còn mở, tránh hỏi lại điều đã chốt |
| Chuẩn hóa thuật ngữ, bất biến nghiệp vụ hoặc ADR | `domain-modeling` để thống nhất khái niệm và ràng buộc |
| Thiết kế hoặc thay đổi ranh giới module | `codebase-design` để kiểm tra giao diện, phụ thuộc và khả năng kiểm thử |
| Nghiên cứu hoặc thử nghiệm | `research` để đối chiếu nguồn gốc, `prototype` để thử riêng một phương án khi cần |
| Thêm tính năng, sửa lỗi, chống hồi quy | `tdd` để chứng minh hành vi trước và sau sửa. Khi điều tra lỗi dùng `diagnosing-bugs` để kiểm tra nguyên nhân |
| Tự soát trước Local Saturation | `code-review` để so chuẩn dự án và yêu cầu. Nếu thiếu quyền chạy subagent, Codex tự soát hai mặt, ghi rõ phương pháp thay thế. Giữ review độc lập theo Gate |
| Soạn nội dung PR | `pr` để trình bày thay đổi và kiểm chứng |
| Viết tài liệu mà agent sử dụng hoặc sửa skill | `writing-for-agents` để làm rõ điều kiện áp dụng và đường dẫn |

**P08 — Phân công.** Báo OpenCode `USE` khi giao phần Dev phù hợp, `PARTIAL` khi chia việc theo phạm vi, hoặc `NO` kèm lý do. Ghi phần Codex giữ, phần giao, model, quyền ghi và cách nghiệm thu. Codex chịu trách nhiệm kiến trúc, rủi ro cao, kiểm tra diff, Git và Gate. Ưu tiên script cho việc xác định sẵn. OpenCode Go mặc định dùng `opencode-go/deepseek-v4.1-flash` cho Dev. Chỉ dùng `opencode-go/hy4-flash` cho việc cơ học có tiêu chí rõ. Dùng bảng model [V4.1](VALORA_AGENT_OPERATING_PROTOCOL_V4_1.md) và kiểm model thực tế.

**P09 — Chủ động giao OpenCode.** Với USE hoặc PARTIAL đã được duyệt và đủ điều kiện, Codex chủ động giao một worker theo [V4.1 bước 2](VALORA_AGENT_OPERATING_PROTOCOL_V4_1.md#bước-2--giao-việc-và-kết-thúc-lượt). Không chờ PO nhắc lại. Kiểm tra quyền, model, quota, ngân sách và trạng thái cho phép của tuyến chạy. Gắn yêu cầu kỹ thuật từ skill vào hợp đồng, giới hạn tệp, tài nguyên, đầu ra, test, thời hạn và STOP. Không để hai bên cùng ghi một phạm vi.

Chỉ tự động dispatch và wake khi đã xác minh chứng nhận và quyền bật cơ chế đó. [Chứng nhận #287](https://github.com/Reguluspt/valora-engineering/pull/287#issuecomment-7948527980) ghi Automation vẫn tắt tại mốc chứng nhận. Khi chưa đủ điều kiện, báo lý do, dùng tuyến được phép hoặc dừng phần phụ thuộc. Ghi checkpoint trước khi kết thúc lượt giao. Bộ điều phối được phép chỉ khởi chạy sau khi lượt giao kết thúc, ghi biên nhận khởi chạy thật và phiên native. Khi tiếp nhận, đối chiếu biên nhận, model, tệp, diff và kiểm thử. Codex giữ quyền quyết định Gate và giao review độc lập cho Antigravity theo thẩm quyền. Không suy ra đã chạy từ kế hoạch giao.

#### Local PostgreSQL

**P01 — Chạy bằng script độc lập.** Trước khi áp dụng chính thức quy trình thông báo, xác minh lượt thử có hộp thông báo hiển thị cho PO và đối chiếu với biên nhận. Khi được phép kiểm thử PostgreSQL local, kiểm tra lượt đang chờ trước khi chạy. Dùng script tồn tại sau khi lượt Codex kết thúc. Ưu tiên tuần tự nếu dùng chung tài nguyên hoặc có nguy cơ xung đột. Dùng dữ liệu tổng hợp và [quy tắc chứng minh PostgreSQL](../../.agents/skills/valora-postgresql-proof/SKILL.md). Script chờ tiến trình kết thúc bằng tín hiệu thoát. Không chạy trùng, đọc log liên tục, polling, vòng sleep hoặc tạo watcher.

**P02 — Thông báo Windows.** Sau khi dọn tài nguyên của lượt chạy, script lưu biên nhận rồi hiện hộp thông báo cho PO cả khi lỗi. Hiện task, mã lượt, trạng thái và lời nhắc báo Codex. Phân biệt ba kết quả bằng chữ.

- **Hoàn tất sơ bộ** khi tiến trình thành công và đủ bằng chứng dự kiến.
- **Kiểm thử thất bại** khi có bằng chứng test thất bại.
- **Lỗi hoặc thiếu bằng chứng** nếu không khởi chạy được, tiến trình bị gián đoạn, có test bắt buộc bị bỏ qua hoặc thiếu báo cáo. Nếu không thể hiển thị, lưu lỗi khi có thể và báo giới hạn ở lần tiếp nhận.

**P03 — PO theo dõi.** Codex kiểm biên nhận khởi chạy một lần, lưu checkpoint, bàn giao PO rồi kết thúc lượt. Sau tín hiệu PO, kiểm một lần đúng lượt, mã thoát, hash, ca và pha, lỗi, skip và dọn tài nguyên. Khi chưa xong, trả trạng thái chờ cho PO. Thiếu chứng cứ thì ghi phần chưa xác minh, chỉ phân loại lỗi khi có căn cứ. Không tự chạy lại hay đánh thức Codex. Giữ luồng [GOV-01 cho CI và reviewer](VALORA_AGENT_OPERATING_PROTOCOL_V2.md#async-ci-and-failure-classification) riêng.

**P04 — Checkpoint chạy dài.** Lưu task, mã lượt, HEAD/tree, hash tệp đang sửa và đầu vào, script, PID kèm thời điểm bắt đầu, danh tính tài nguyên, số ca và pha dự kiến, điều kiện đạt, đường dẫn log, báo cáo và biên nhận, người theo dõi, bước sau và STOP. Khi tiếp nhận lại, xác minh đúng lượt và trạng thái trước khi quyết định. Nếu PID bị tái sử dụng hoặc thiếu tín hiệu kết thúc, giữ nguyên bằng chứng và đối chiếu trước khi cấp lượt khác. Không ghi bí mật.

#### Evidence and findings

**P05 — Phân loại độc lập.** Giữ nguyên verdict và từng finding gốc. Gate Owner đối chiếu hợp đồng, mã nguồn và tác động, tái hiện cô lập khi khả thi. Tách phần đã quan sát khỏi giả thuyết. Ghi lý do, bằng chứng, giới hạn, phân loại và việc cần sửa theo [Gate checklist](../templates/VALORA_GATE_REVIEW_CHECKLIST.md). Reviewer PASS vẫn có thể dẫn đến PASS WITH REQUIRED FIXES. Chỉ Gate PASS khi không còn finding trọng yếu chưa xử lý và đủ các điều kiện khác.

**P06 — Bằng chứng theo phiên bản.** Đối chiếu base, HEAD/tree, diff, manifest và hash nguồn, gói bằng chứng trước và sau review. Khi chưa commit, ghi cả hash tệp đang sửa. Phân biệt kiểm thử trực tiếp với kết quả đọc từ biên nhận. Đánh dấu ảnh, log, CI và review cũ là lịch sử. Khi đầu vào thay đổi, xác định kiểm tra cần làm lại. Đổi HEAD phải xác minh lại CI và review theo quy định.

#### Decision stops

Mỗi khi dừng để chờ PO quyết định, kể cả sau khi giao theo dõi, ghi ba mục sau vào báo cáo và checkpoint được phép. Với công việc đang chờ, nêu hành động kế tiếp có điều kiện.

**P10 — Mức suy luận.** Đánh giá độ khó và rủi ro của bước kế tiếp. Đề xuất model, reasoning, lý do giữ, tăng hoặc giảm để PO điều chỉnh trước lượt sau. Tách cấu hình đề xuất khỏi cấu hình quan sát được. Ghi UNKNOWN nếu thiếu telemetry. Theo V4.1, dùng Sol Medium cho điều phối và kiểm tra thường, High cho thiết kế hoặc chẩn đoán khó, XHigh cho migration, quyền, giao dịch rủi ro cao và Gate chính thức. Giữ XHigh xuyên suốt cùng vấn đề rủi ro cao. Astra Medium/High chỉ khi có quyền riêng.

**P11 — Sức chứa ngữ cảnh.** Chỉ báo tỷ lệ khi có số đo. Nếu thiếu, ghi UNKNOWN và đánh giá định tính. Xét số lần compact quan sát được, thay đổi phạm vi, mật độ quyết định, nguy cơ lẫn HEAD hoặc bằng chứng và khối lượng tài liệu cần đọc tiếp.

| Context đã dùng | Hướng xử lý mặc định |
| --- | --- |
| Dưới 50% | Tiếp tục cùng task |
| Từ 50% đến dưới 70% | Tiếp tục nếu cùng phạm vi và còn đủ chỗ |
| Từ 70% đến 85% | Chuẩn bị bàn giao, cân nhắc phiên khác |
| Trên 85% | Ưu tiên phiên mới trước phần việc lớn |

**P12 — Chọn phiên.** Chọn một trong `CONTINUE_CURRENT_SESSION`, `PREPARE_HANDOFF`, `RECOMMEND_NEW_SESSION` và giải thích. Ưu tiên một UUID chính cho mỗi task. Đổi task hoặc áp lực ngữ cảnh gây rủi ro cụ thể thì đề xuất chuyển phiên. Tỷ lệ chỉ hỗ trợ quyết định. Không mở phiên chỉ để đổi reasoning. Khi đề xuất chuyển, lưu và kiểm lại hash, trạng thái, việc chờ, quyền, UUID và đích wake cũ nếu có. Cung cấp lệnh tiếp nhận kèm đường dẫn tuyệt đối và model/effort đề xuất. Nếu không thể lưu, báo rõ và bàn giao trong chat.

#### Report templates

```text
TASK START — <task>
Mục tiêu, phạm vi, rủi ro, baseline, quyền và PROJECT AUTHORITY READY
Skill theo giai đoạn, mục đích, khả dụng, lựa chọn Matt Pocock và ngoại lệ
Codex giữ phần nào, OpenCode USE | PARTIAL | NO, lý do, model và phạm vi
Model và reasoning đề xuất, nghiệm thu, STOP

TASK CHECKPOINT — <task>
Đã xong, bằng chứng, phần chờ, blocker và trạng thái worker, CI, reviewer
Checkpoint, đường dẫn và kết quả kiểm hash
Bước kế, độ khó, rủi ro, model, reasoning, lý do và OpenCode
Context đo được hoặc UNKNOWN, rủi ro, lựa chọn phiên và lý do
Nếu chuyển phiên, dùng $valora-session-handoff tiếp nhận từ <đường dẫn tuyệt đối>
Quyết định cần PO và STOP
```

## 4. Forming a bounded task

Do not issue a generic task such as “continue Valora”. A valid task has one coherent authority/capability outcome and a Compact Task Contract containing:

- task ID;
- objective;
- exact baseline + exact CI;
- risk tier;
- named authority;
- task-specific references;
- frontend architecture applicability;
- allowed scope;
- forbidden scope, especially later product gates;
- local-first work package;
- parallel ownership/integration serialization;
- acceptance;
- tests/evidence;
- stop conditions;
- closeout requirements.

Use `.github/ISSUE_TEMPLATE/valora_bounded_implementation_task.md` for new bounded implementation tasks.

Before handoff, satisfy the [Definition of Ready](VALORA_AGENT_OPERATING_PROTOCOL_V2.md#definition-of-ready-and-stage-contracts): predecessor certified, authority accepted, COMPLETE predicate, mutation commands, RBAC disposition, currentness/stale rule, downstream hold, sufficient API/read-model or bounded gap, written E2E acceptance matrix and forbidden scope. Missing a critical item means **NO CODING — return to authority/design track**. Docs/tooling may map these to process acceptance with reasoned N/A dispositions; unresolved governing decisions remain blockers.

Use `Authority → Runtime → Product Closure` only where those slices are needed. Authority must answer Business COMPLETE fact, prerequisite, currentness, human confirmation, mutation authority, CAS, audit, RBAC, Next Action and downstream hold. Do not force three separate PRs for a bounded task.

## 5. Risk and review

| Risk | Default evidence model |
| --- | --- |
| Low | Codex verification + required CI |
| Medium | One independent reviewer only when materially useful and named in the contract |
| High / Product / Security | Freeze one HEAD + one independent reviewer (unless a stricter active contract applies) + Gate Owner review + applicable E2E/CI |

Risk classification controls evidence depth; it does not grant integration authority.

### Reviewer A/B tool autonomy (PO decision 2026-11-23 and reaffirmation 2026-11-24)

Apply [CODEX §10.1](../../CODEX.md#101-responsibilities) to each required independent reviewer. The PO has authorized necessary review tools, including terminal, PowerShell, Git inspection, web, MCP, document/source reading, static analyzers and disposable synthetic tests. Do not mistake read-only product responsibility for a prohibition on these tools. PM/Codex must not invent extra denial rules, require negative tool-denial canaries as routine review admission, or send the PO repeated routine approvals that are already covered by the granted review scope. The [23 Nov PO clarification](https://github.com/Reguluspt/valora-engineering/pull/258#issuecomment-7105810824) and the 24 Nov reaffirmation supersede conflicting historical runner instructions. Preserve official source, release boundaries, independent findings and genuine platform permission requirements.

### Native reviewer permission preflight (PO decision 2026-12-02)

Apply this check to each independent reviewer required by [CODEX §10.3](../../CODEX.md#103-proportional-verification) and the active contract. Follow the [PO authority and PM-A36 lesson](https://github.com/Reguluspt/valora-engineering/issues/252#issuecomment-7349178937) and the [PO simplification](https://github.com/Reguluspt/valora-engineering/issues/252#issuecomment-7414614639). Preserve equal autonomy and independent whole-candidate assessment.

- Confirm actual provider/version, exact model/effort and effective supported native permission route. Prefer native Auto or session/capability-scoped approval within task authority; verify representative routine review operations work without repeated Allow once requests. Configuration readback alone is insufficient.
- Use assigned separate reviewer workspaces and the responsibility prompt below. No extra PM-imposed sandbox, ACL engineering, artificial tool restriction or negative canary. Honor native platform prerequisites, actual mandatory consent and existing access controls; never bypass consent, change global permissions or silently expand access. If a scoped route is unavailable, report the concrete limitation and supported alternative before a long approval loop.
- Provide an indexed frozen-source/evidence packet under the protocol's reference-first rule; keep raw evidence accessible and let each reviewer choose necessary authorized tools. Record actual route, integrity, consent and usage metrics; do not rerun completed unchanged-HEAD work to test permissions.
- Dispatch and hand monitoring back to PO under [the operating protocol](VALORA_AGENT_OPERATING_PROTOCOL_V2.md#async-ci-and-failure-classification). End the turn once the pending native-session checkpoint is recorded.

Use this compact reviewer responsibility instruction with the task's exact identity, scope and evidence references:

> You are an independent reviewer, not an implementation agent. Use all necessary authorized tools, including terminal, Python, Git, web, MCP and tests. Do not modify official source, protected worktrees, Git refs, PR state, credentials, production data or original evidence. Create analysis scripts, temporary files and synthetic fixtures only within your assigned workspace and authorized scope; do not provision unapproved databases, services or infrastructure. Report concrete evidence and an independent PASS, FAIL or INCOMPLETE verdict.

PM-A36 recorded 32 native permission requests (A: 1, B: 31) and 910.69 seconds of combined permission wait. These are historical measurements, not a promise of savings. Apply this preflight prospectively; do not rerun an accepted unchanged-HEAD review merely to test a permission mode.

### AGY 1.5.3 Reviewer B preflight and dispatch

Apply this checklist to the Antigravity reviewer under CODEX §10.1. The Reviewer B label is historical. The [AGY 1.5.3 runbook](https://github.com/Reguluspt/valora-engineering/issues/221#issuecomment-6722863585) is historical configuration-specific evidence, not a requirement to use its restrictive permission profile or canary matrix.

1. Verify live task authority, exact frozen HEAD, effective authenticated AGY identity/version and model availability using the supported CLI or session route. Confirm the current default independent reviewer model and effective effort in [CODEX §10.1](../../CODEX.md#101-responsibilities), or an explicitly PO-approved task-specific override; use supported version selection/pinning where needed. Stop with `REVIEW_INCOMPLETE` if identity or required model cannot be verified. No silent model substitution.
2. Provide complete relevant frozen source, authority, diff, manifest and indexed test evidence. Verify source/evidence integrity and use the assigned separate workspace and responsibility prompt above. Permit authorized disposable analysis/test artifacts without additional PM sandbox requirements.
3. Apply the [Native reviewer permission preflight](#native-reviewer-permission-preflight-po-decision-2026-12-02). Prefer the supported native route that can run independently with effective scoped approval or Auto; ACP is an option when actually supported. Honor native prerequisites and consent; report a genuine limitation rather than silently reverting to a per-command approval loop.
4. Dispatch one whole-candidate independent assessment against the exact HEAD with indexed evidence and the native verdict contract, without disclosing Developer conclusions or findings from any other reviewer. Let Antigravity choose authorized tools. Record accepted native dispatch, then hand monitoring to PO and end the turn. Resume on PO notification under the operating protocol. Preserve any other valid review on the same HEAD.
5. Require a substantive, unedited native final. CLI exit 0 or `SUCCESS` with an empty response is `REVIEW_INCOMPLETE`, not PASS. Record actual access/permission failures, missing evidence, model/identity, manifest drift or integrity failures. Stop on unauthorized access or source mutation; escalate a real gap, not authorized tool use. No blind retries or silent model substitution.

### Selecting skills and QA methods

1. Identify the question that needs a method and use the [protocol skill routing](VALORA_AGENT_OPERATING_PROTOCOL_V2.md#task-scoped-codex-skill-routing-po-decision-2026-11-03). Record what was selected, discovered, used and verified. Keep optional advice subordinate to the design and engineering authority.
2. Review the diff and map each acceptance item to observable evidence. For a UI change test relevant normal, loading, empty, error, permission, long-label, focus, overflow and viewport states. Compare screenshots taken in comparable states with the authorized design baseline. Record viewport, implementation HEAD/tree, fixture and console evidence. Mark an unobserved state explicitly.
3. Use Software Workshop methods for the QA checklist, visual critique and finding consolidation in this workflow. Preserve each independently obtained final. Group findings about the same cause after collection, link each original and disposition the cause once.
4. If a check is blocked, record the observed blocker and the affected decision. Missing evidence stays pending or INCOMPLETE. Refer optional read-only delegation and cost decisions to the [protocol policy](VALORA_AGENT_OPERATING_PROTOCOL_V2.md#model-subagent-and-cost-policy).

## 6. Dev/Codex handoff

Use the [Dev handoff skill](../../.agents/skills/valora-dev-handoff/SKILL.md) to validate direct delivery or prepare a complete transfer prompt. Apply session bootstrap and reference-first Compact Task Contract on both paths.

The [model and cost policy](VALORA_AGENT_OPERATING_PROTOCOL_V2.md#model-subagent-and-cost-policy) governs selection and escalation. Record requested and observed model/effort. Historical model declarations remain as evidence for their original sessions.

The handoff must name:

- exact baseline/CI;
- risk;
- authority references;
- allowed/forbidden scope;
- dedicated worktree/package;
- acceptance and verification tiers;
- stop conditions;
- Draft/Ready/merge ownership;
- OpenViking compact policy block;
- frontend architecture rule when applicable.

Permanent policy stays in repository references. Do not paste full history into every prompt.

Record delivery under the [protocol transition evidence](VALORA_AGENT_OPERATING_PROTOCOL_V2.md#direct-devcodex-handoff-states). Same-session execution uses the acknowledged contract. A new assignment to another session or recipient requires real delivery and receipt. If interrupted, use [session handoff](../../.agents/skills/valora-session-handoff/SKILL.md) to verify the latest authorized checkpoint and resume from actual live evidence.

## 7. Candidate evidence rules

Evidence belongs to an exact SHA.

A candidate packet should include:

```text
base SHA
frozen HEAD
changed paths / manifest
scope statement
raw checks
limitations / skips
review evidence when required
exact-head CI run + head SHA + completion + conclusion
Draft PR
READY FOR GATE REVIEW: YES | NO
```

Rules:

1. Skips are skips, never PASS.
2. Parent/earlier green CI cannot certify a changed HEAD.
3. Any changed reviewed HEAD creates a new candidate; renew required reviews and exact-head CI.
4. `READY FOR GATE REVIEW: YES` means the candidate is ready for Gate Owner inspection, not that the task is certified.

Before first push, require the [Local Saturation Gate](VALORA_AGENT_OPERATING_PROTOCOL_V2.md#local-saturation-gate): bounded implementation complete, T0/T1/T2 PASS, required T3 PASS, local final diff reviewed, changed paths bounded, no debug/secrets/unwanted generated artifacts and worktree clean except expected changes. An edit/push/CI-fail loop is not normal delivery. Record the [Early Push Exception](VALORA_AGENT_OPERATING_PROTOCOL_V2.md#early-push-exception) only for mandatory remote-only evidence, using all four fields; “Push thử để xem CI nói gì” is invalid. It waives no mandatory evidence or gate.

Before freeze, fetch origin, reconcile live main under the task's rebaseline authority, validate references and docs/skill/template shape where available, run `git diff --check`, inspect bounded paths and commit to a clean worktree. #141 and #142 use separate worktrees; if #142 is merged/certified first, rebaseline #141 before freeze. No required review or exact-head CI survives a source HEAD change.

## 8. Gate Review

Use `docs/templates/VALORA_GATE_REVIEW_CHECKLIST.md`.

Minimum Gate Owner checks:

- live task is still authorized;
- PR base and candidate HEAD are correct;
- live PR HEAD equals frozen reviewed HEAD;
- exact changed paths fit allowed scope;
- forbidden/downstream behavior is absent;
- required reviews exist on the same HEAD;
- material findings are resolved/adjudicated, with corroborating reports grouped by cause after independent finals are collected;
- exact-head CI matches the candidate SHA and is completed SUCCESS;
- task-specific acceptance is evidenced;
- Local Saturation proof or a valid Early Push Exception and subsequently completed mandatory evidence are recorded;
- no newer merge/authority change made evidence stale.

For Direct Independent Review, retain the unedited substantive native final and transcript, dispatch record and actual required permission or integrity evidence. Bind them to the frozen HEAD with the report hash, role/model/effort, binary/settings fingerprints where available, invocation count, snapshot seal and before/after source and configuration integrity. Verify recorded hashes and distinguish a successful CLI exit from the reviewer's substantive verdict. Do not require routine negative tool-denial canaries or rerun a valid completed reviewer solely because the other review is incomplete.

PM / Gate Owner adjudicates the findings against the frozen evidence and Codex's dispositions. Record any corrections or unverified claims separately from the original report. A missing or unusable native final leaves the required review incomplete. Resolve material findings within task authority and renew required review and exact-head CI for any changed candidate.

A reusable skill or checklist never creates permission to Mark Ready or merge.

## 9. Integration

Immediately before integration:

```text
fetch/reverify live PR
→ compare live PR HEAD with expected frozen HEAD
→ mismatch? STOP
→ authorized Ready
→ expected-head guarded SQUASH
→ capture merge SHA
```

If the HEAD changed, stop and renew candidate evidence. Never merge by branch name alone when exact-head evidence is the gate.

## 10. Post-merge certification

Merge success is `MERGED / UNCERTIFIED`.

Certification requires:

```text
main == captured merge SHA
AND
exact-main CI head SHA == captured merge SHA
AND
CI status == completed
AND
CI conclusion == success
```

Only then post the certification record using `docs/templates/VALORA_CERTIFICATION_COMMENT_TEMPLATE.md` and close the task as completed.

If GitHub auto-closes an Issue before exact-main certification, reopen it when necessary so repository state remains truthful.

## 11. Async CI and failure handling

Apply [PO-owned monitoring and resume](VALORA_AGENT_OPERATING_PROTOCOL_V2.md#async-ci-and-failure-classification) to exact-head CI, exact-main CI and native reviewers. Record the dispatch checkpoint and hand pending monitoring to PO; end the turn. On PO notification, verify actual terminal exact-identity evidence before advancing the gate. Pending evidence returns to PO; failures use the taxonomy below. No default scheduled watcher or polling loop.

Use the [CI failure taxonomy](VALORA_AGENT_OPERATING_PROTOCOL_V2.md#ci-failure-taxonomy):

```text
CODE_TEST_FAILURE
SECURITY_VULNERABILITY
DEPENDENCY_FEED_FAILURE
INFRASTRUCTURE_TRANSIENT
ENVIRONMENT_MISMATCH
FLAKY_TEST
UNKNOWN
```

Record run/SHA/job, log-backed classification, blocker, authorized remedy and rerun justification. Rerun only when classification and current policy justify it; no blind rerun. UNKNOWN remains blocked pending diagnosis. Preserve failed attempts/flaky counts; never waive security/dependency thresholds or skip tests. After merge retain MERGED / UNCERTIFIED; green candidate CI does not waive exact-main CI. A source change renews the applicable exact-SHA evidence.

## 12. Downstream task rule

After exact-main SUCCESS:

- if the next bounded slice is already authorized and prerequisites are satisfied, rebaseline and open/resume it;
- if the next step requires a new Product Owner/authority decision, stop.

Do not infer authority from roadmap ordering, UI navigation, a successful upstream task or an AI recommendation.

## 13. Operational task states

Canonical assignment/handoff states:

```text
AUTHORIZED
→ HANDOFF PREPARED
→ HANDOFF DELIVERED
→ IN DEVELOPMENT
→ CANDIDATE READY
→ GATE REVIEW
```

Use the [protocol transition evidence](VALORA_AGENT_OPERATING_PROTOCOL_V2.md#direct-devcodex-handoff-states). Candidate freeze, review progress and CI run state are evidence fields rather than substitutes for delivered handoff. CANDIDATE READY requires the frozen candidate's mandatory checks, reviews/adjudication and exact-head CI SUCCESS.

Additional authority/integration dispositions remain:

```text
PROPOSED / AUTHORITY REQUIRED
GATE BLOCKED
MERGED / UNCERTIFIED
CERTIFIED / CLOSED
```

Avoid a generic `DONE` state because it hides the distinction between implementation, integration and certification.

## 14. PM Gate Board

Keep one task-private Gate Board in the authorized local store. Update it at material transitions and link to raw evidence. Use the GitHub record where required for authority, candidate, integration and certification. For each active task track:

| Field | Meaning |
| --- | --- |
| Task | Stable task ID |
| Product Gate | Current authority boundary |
| Objective | One bounded outcome |
| Risk | Low / Medium / High-Product-Security |
| Baseline | Exact SHA |
| Baseline CI | Exact run on baseline |
| Authority | Named references/decision |
| Track / WIP | A implementation, B next authority/design, C optional read-only discovery |
| Delivery state | Mode, source authority, contract version, receipt and execution evidence, plus required GitHub references |
| Branch | Task branch |
| Candidate HEAD | Frozen SHA |
| PR | Draft/Ready/merged |
| Reviews | Required/received, native session and exact-HEAD integrity evidence |
| Material findings | Unresolved count |
| Exact-head CI | pending/pass/fail |
| PO monitoring handoff | Pending CI run/URL/SHA/attempt or native session/window/HEAD/tree, evidence/result paths, state and resume action; failure classification if any |
| First-push evidence | Local Saturation result, Early Push Exception if any and First Push Maturity |
| Gate Review | Pending, PASS, PASS WITH REQUIRED FIXES, FAIL or INCOMPLETE |
| Merge SHA | Captured integration SHA |
| Exact-main CI | pending/pass/fail |
| Certification | open/closed |
| Pending evidence / blocker | Evidence still due, observed blocker, affected decision and recovery action |
| Next authorized action | Exactly one immediate authorized action |

The `Next authorized action` field is more important than a long unprioritized todo list.

## 15. Open does not mean active

Historical or stale Issues/PRs may remain open. Treat an object as active only when it matches current authority, current gate and current live baseline. File presence, Issue state or PR state alone does not establish authority.

## 16. Dual-track delivery / WIP

Hard WIP: **1 implementation stage + 1 next authority/design stage + 1 optional read-only discovery stage**.

| Track | Allowed work | Authority barrier |
| --- | --- | --- |
| A — Stage N | Implementation/delivery within accepted authority | One implementation stage; all quality/integration gates apply. |
| B — Stage N+1 | Inventory, proposal, PO decision table, rejected alternatives, risk/trade-off, preliminary acceptance matrix | No migration, runtime implementation, public API activation, new RBAC grant, stage-cap advancement or UI activation. No N+1 runtime before accepted authority and implementation prerequisites. |
| C — Stage N+2 (optional) | Read-only discovery | No mutation or runtime authority. |

Separable tasks within this WIP may proceed in separate dedicated worktrees with owned paths/dependencies. This does not permit parallel implementation stages. Be cautious around shared boundaries such as:

- `.github/workflows/**`;
- CODEX/process authority;
- migrations/schema;
- shared API contracts;
- RBAC;
- shared selectors;
- root dependencies/config.

Even when implementation can run in parallel, final freeze/review/CI/integration may need serialization. Rebaseline a dependent candidate if another merge can stale its evidence.

## 17. Stop conditions

Stop dependent work on any of the following until resolved:

- baseline drift;
- missing/conflicting authority;
- unapproved scope expansion;
- unmet prerequisite;
- security/tenant/RBAC/audit/idempotency ambiguity;
- migration/schema/shared-API collision;
- required review missing;
- reviewed HEAD changed;
- exact-head CI not completed SUCCESS;
- merge HEAD mismatch;
- exact-main CI not completed SUCCESS;
- downstream gate not authorized.

A stop is a control, not a delivery failure.

## 18. Definition of certified

A Valora task is `CERTIFIED / CLOSED` only when the current task requires integration and all applicable conditions are satisfied:

```text
authority satisfied
scope satisfied
acceptance satisfied
required verification satisfied
required reviews satisfied
zero unresolved material findings
exact-head CI SUCCESS
integration explicitly authorized
expected-head guard satisfied
merge SHA captured
exact-main CI SUCCESS on that merge SHA
certification recorded
Issue closed
no unauthorized downstream authority implied
```

If any applicable condition is missing, report the truthful intermediate state instead.

## 19. Delivery metrics

Record timestamps and evidence links per task. Use one reporting window and retain failed attempts.
Use the [model and cost policy](VALORA_AGENT_OPERATING_PROTOCOL_V2.md#model-subagent-and-cost-policy) for native usage and the local ledger. Track main-session, advisory, verification, reviewer and retry usage with unique run/parent IDs, accounting for inclusive provider totals once. Separate provider cost, quota, infrastructure, total elapsed time and PO waiting time. Count GitHub coordination writes separately from mandatory reads, pushes, PRs, CI and certification. Compare similar risk and scope before reporting savings. A candidate renewal is a changed source HEAD after first remote push; record each distinct replacement SHA. Do not count read-only PR-body/evidence updates as source renewals.

| Metric | Per-task record / target |
| --- | --- |
| PO authorization → first local candidate | Authorization timestamp → first bounded local candidate timestamp; elapsed time, no invented savings. |
| First push → frozen candidate | First remote push timestamp → final frozen candidate timestamp; elapsed time. |
| Post-first-push candidate renewals | Count distinct replacement source HEADs; target median <=1 across implementation tasks. |
| Exact-head CI attempts | Record every run/rerun attempt and SHA across the task, including superseded candidates; target 1. |
| Exact-main CI attempts | Record every run/rerun attempt on merge SHA; target 1. |
| Material findings after freeze | Count material VALID findings after first freeze, with disposition. |
| E2E flaky failures | Count failures classified FLAKY_TEST with evidence, including rerun successes. |
| Certified issue reopen | Count reopens after certification; target 0. |
| Escaped security findings | Count security findings discovered after certification; target 0. |
| Baseline-drift stops | Count BASELINE_DRIFT stops with observed/task SHA and reason. |
| CI/reviewer monitoring | Dispatch/checkpoint and verified terminal timestamps, PO notification/resume, native session and run identity. Distinguish elapsed duration from combined reviewer wait. |
| Native reviewer effort | Per lane/attempt: actual effective permission mode, requests/approvals/wait, native input/output/thought/cache/total fields as reported, UNKNOWN if unavailable; preserve incomplete attempts. |
| First Push Maturity (primary) | YES only if the candidate passed required local T0/T1/T2/T3 before first remote push; target >=90% of implementation tasks = YES. |

First Push Maturity reporting = YES implementation tasks / all implementation tasks first pushed in the window. An Early Push Exception with an unmet required local tier is NO; absent evidence is UNKNOWN and is not credited as YES. Record explicit task-backed N/A tiers and docs/tooling task type; do not silently exclude exceptions or change the denominator. Targets are improvement goals, never permission to suppress findings, rerun history or gates. **Do not claim time/token savings or lead-time reduction without measured data.** Keep provider usage semantics separate; do not add cached reads to totals that already include them or infer billing from reported context tokens. RT-A.3's [delivery receipt](https://github.com/Reguluspt/valora-engineering/pull/270#issuecomment-7431055185) is historical evidence, not a guaranteed future saving.

## 20. Deferred incremental tooling

PM-OPS-002 documents but does not implement `scripts/valora_candidate_preflight.py`, `scripts/valora_candidate_evidence.py`, reusable CaseFactory, structured security-artifact automation or CI workflow changes. Schedule them only as later bounded engineering slices after governance integration, with their own authority/acceptance. Browser/live-stack E2E, real PostgreSQL proof when applicable, risk-based independent review, exact-head CI, expected-head guarded merge, exact-main CI, security/dependency thresholds, Gate Owner certification, server-authoritative truth and human professional decisions remain required.

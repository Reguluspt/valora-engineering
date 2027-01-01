---
name: valora-session-handoff
description: Lưu checkpoint, bàn giao, xác minh hoặc tiếp tục một phiên Codex của Project Valora từ hồ sơ local, kể cả sau gián đoạn. Dùng khi PO tạm dừng, chuyển phiên hoặc nói “Tiếp tục công việc Valora”. Giao nhiệm vụ Dev mới thuộc valora-dev-handoff.
---

# Valora Session Handoff

Chỉ dùng trong Project Valora. Xưng em, gọi PO là anh. Đọc local trước để định vị công việc. Mọi quyền và điều kiện Gate vẫn theo nguồn hiện hành. Một checkpoint không cho phép đổi phạm vi, gọi agent, cài đặt, chạy CI hay tích hợp.

## Chọn đúng chế độ

- **CHECKPOINT** khi hoàn tất phần việc quan trọng, có lỗi mới, subagent trả kết quả, trước push hoặc sau dispatch. Ghi phần thay đổi trong vùng được phép. Tiếp tục nếu hợp đồng còn cho phép. Khi CI hoặc reviewer đang chạy, bàn giao PO theo GOV-01 và kết thúc lượt.
- **HANDOFF** khi PO tạm ngưng hoặc chuyển phiên. Dừng mở việc mới. Ghi checkpoint đầy đủ, kiểm lại bản đã lưu và báo vị trí cùng việc còn chờ. Nếu không được phép ghi, xuất tóm tắt trong chat và ghi rõ chưa lưu.
- **RESUME** khi PO muốn tiếp nhận hoặc tiếp tục công việc. Tìm hồ sơ, kiểm tra và đối chiếu như bên dưới. Nếu chỉ tiếp nhận, kết thúc ở báo cáo. Nếu yêu cầu tiếp tục, chuyển lại bước còn thiếu trong luồng đã được phép.
- **VERIFY** khi PO chỉ muốn kiểm tra. Chỉ đọc, nêu phần quan sát được, phần chưa xác minh, chênh lệch và ảnh hưởng. Không tự phục hồi hay sửa hồ sơ.

## Đọc local và đối chiếu

1. Dùng kho PO chỉ định hoặc kho task đã được xác minh cho workspace. Chỉ dùng kho chính thức sau quyết định chuyển hiệu lực và xác minh quyền truy cập. Khi nhiều nguồn cạnh tranh, đối chiếu task ID, root và Git common dir trước khi chọn.
2. Đọc `Management/Handoffs/CURRENT.md`, kiểm phiên bản và hash theo [quy cách lưu và khôi phục](references/continuity.md). Sau đó đọc ACTIVE_TASK, TASK_STATE và các con trỏ liên quan. Đối chiếu task, quyết định, đường dẫn, nhánh, Git common dir, HEAD/tree, status, diff và tài nguyên thực tế ở chế độ chỉ đọc. Xử lý cây dở dang qua valora-worktree-resume. Nếu mâu thuẫn, giữ nguyên cả hai bản và báo cụ thể.
3. Xác định hành động cần làm rồi gọi valora-session-bootstrap và valora-live-authority-bootstrap đúng mốc, dùng chung một kết quả. Giữ điểm vào [Playbook §3.1](../../../docs/plan/VALORA_PM_OPERATING_PLAYBOOK_V1.md#31-pm-context-first-handoff-continuity-and-continuous-learning) và phần chuyển tiếp trong [tài liệu phụ](references/continuity.md). Kiểm tra main, CODEX, baseline, CI, Issue/PR và quyền theo hợp đồng. Chỉ đọc chi tiết cần cho quyết định đó.
4. Nếu offline, chỉ mô tả điều đã kiểm local và lưu trạng thái khi được phép. Báo `PROJECT AUTHORITY READY: NO` cho hành động phụ thuộc xác minh live. Không suy ra PASS hay tự nhận quyền. Nếu HEAD đổi, giữ review và CI cũ làm lịch sử. PO báo xong chỉ là tín hiệu để xác minh kết quả thật.

## V4.1 — Tính liên tục giữa task

Đọc [quy trình V4.1](../../../docs/plan/VALORA_AGENT_OPERATING_PROTOCOL_V4_1.md) để đối chiếu mục tiêu, quyết định, roadmap, feature và task. Tách định danh có cấu trúc khỏi tóm tắt. Kiểm các trường bắt buộc theo hợp đồng và nguồn live; LOCAL_MATCH không xác nhận authority. Phân biệt bằng chứng local ngoài commit. Một chat cho mỗi task, giữ UUID khi chờ và đổi reasoning.

## Lưu và báo cáo

[Khi chờ PO quyết định, ghi và báo P10–P12](../../../docs/plan/VALORA_PM_OPERATING_PLAYBOOK_V1.md#decision-stops). Nêu bước kế, rủi ro, model và reasoning đề xuất, OpenCode, context đo được hoặc UNKNOWN, lựa chọn phiên và lý do. Khi chuyển phiên, kiểm lại hồ sơ, gửi lệnh tiếp nhận và giữ đúng việc chờ. Với PostgreSQL local áp dụng [P04](../../../docs/plan/VALORA_PM_OPERATING_PLAYBOOK_V1.md#local-postgresql) trước khi cấp lượt chạy.

Đọc [trường bắt buộc và công cụ](references/continuity.md) trước lần lưu. Chỉ dùng helper khi có quyền, đúng phiên bản đã duyệt và đầu vào đã lọc. Giữ kết quả thất bại, quyết định, bài học và chi phí chưa biết. Phân biệt pending evidence với blocker có căn cứ. Không đưa secrets, dữ liệu khách hàng, chat hoặc transcript gốc vào hồ sơ.

Báo ngắn theo hành động gồm mốc kiểm tra, nguồn, phần đã xong, chênh lệch, trạng thái agent và CI/review, bước kế, quyền còn thiếu và STOP. Giữ đường dẫn khi chuyển phiên. Không giả định phiên sau có ID agent hoạt động hay tự nạp skill. Khi giao Dev thật vẫn dùng valora-dev-handoff.

After verifying Engineering authority, an authorized task may consult procedure `valora-session-handoff` under the [Operations contract](../../../docs/plan/VALORA_OPERATIONS_CONTRACT.md#select-an-exact-release). Use this Engineering entrypoint when the pinned procedure cannot be verified.

<!-- GOV-01 isolated routing canary: skill -->

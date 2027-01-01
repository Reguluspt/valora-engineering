# Nguồn chuyển tiếp và mẫu bàn giao

## Xác minh đúng phiên bản

Dùng [Playbook §3.1](../../../../docs/plan/VALORA_PM_OPERATING_PLAYBOOK_V1.md#31-pm-context-first-handoff-continuity-and-continuous-learning) tại main đã xác minh. Bản hợp nhất ở fa0c84d có [chứng nhận PR #274](https://github.com/Reguluspt/valora-engineering/pull/274#issuecomment-7840722503). Chỉ chuyển tiếp điều khoản còn hiệu lực chưa được hợp nhất hoặc thay thế, kèm nguồn và phạm vi. Xác minh trạng thái task từ hồ sơ local và nguồn live.

## Cơ chế local

Root chứa `Management/ACTIVE_TASK.json` với trường task_id, `Tasks/<task_id>/TASK_STATE.json` và `Management/COST_LEDGER.csv`. ID bắt đầu bằng VALORA_ hoặc VALORA- và chỉ chứa chữ ASCII, số, gạch ngang, gạch dưới. Cập nhật bộ đầu vào khi có quyền, tránh ghi đè thay đổi đồng thời. Giữ con trỏ tới quyết định, bài học và policy trong hồ sơ. Không lưu log hay dữ liệu nhạy cảm. Các tệp được snapshot phải là tệp thông thường trong root được phép, tối đa 8 MiB mỗi tệp.

TASK_STATE dùng JSON UTF-8 với task_id trùng ACTIVE_TASK, checked_at có múi giờ, contract, authority, git, evidence, pending, blocker, agents, lessons, next, stop. Dùng danh sách trống nếu không có phần tử, chuỗi chỉ rõ chưa xác minh nếu thiếu bằng chứng.

Ledger dùng UTF-8 CSV, bắt buộc có task_id, run_id, parent_id, include_in_total, currency, cost. ID duy nhất theo task và lượt, không có khoảng trắng ở đầu hoặc cuối. Để parent_id trống ở cấp gốc. YES để tính; NO cho dòng đã gộp. Chỉ tính tổng hoặc các con của nó. Helper kiểm tra mọi dòng, gồm dòng NO và dòng thuộc task khác. Mã tiền nếu có phải gồm ba chữ hoa và là bắt buộc với chi phí thập phân. Khi thiếu số đo, dùng cost trống, UNKNOWN hoặc N/A. Kết quả chỉ cộng dòng YES của task đang mở.

Kiểm tra độc lập hóa đơn, ý nghĩa ID và phần trùng giữa các provider. Tệp ledger theo dự án lưu riêng tư. Nếu phạm vi task không được phép lưu cả sổ, không chạy helper trên sổ đó.

## Cách dùng helper

Dùng Python 3.12+ với [scripts/checkpoint.py](../scripts/checkpoint.py) trong thư mục skill. Preflight kiểm root, cấp quyền, hash và đầu vào. Dùng lệnh sau với đường dẫn tuyệt đối đã kiểm tra trong $root. Một writer duy nhất cập nhật đầu vào và snapshot. Tác vụ song song có root riêng. Kho diễn tập và kho chính thức luôn dùng root khác nhau.

```powershell
python scripts/checkpoint.py verify --root $root
python scripts/checkpoint.py resume --root $root
python scripts/checkpoint.py checkpoint --root $root --previous $version
python scripts/checkpoint.py handoff --root $root --previous $version
python scripts/checkpoint.py verify --root $root --version $version --sha256 $trustedHash
```

Hai lệnh đầu chỉ đọc. Ở kho mới được phép khởi tạo, dùng INIT cho --previous đúng một lần. Lần sau lấy version đã kiểm từ CURRENT. Lưu bản riêng dưới Handoffs/Archive, kiểm hash rồi thay CURRENT bằng thao tác đổi tên cùng thư mục. Ghi lại version và digest ở nơi độc lập. Không phải dịch vụ chạy nền. Không bảo đảm dữ liệu chưa lưu khi crash.

- LOCAL_MATCH chỉ xác nhận snapshot trùng các đầu vào. Không chứng minh Git hiện tại, authority, chi phí đầy đủ hay CI.
- INPUT_DRIFT hoặc UNVERIFIED yêu cầu đối chiếu trước khi lưu. Khi đầu vào được thay đổi có chủ đích, kiểm diff với bản lưu và nguồn thực tế rồi mới lưu phiên bản mới. Bản thân helper không ngăn ghi đè thay đổi nghiệp vụ nếu người gọi chưa kiểm.
- Nếu CURRENT hỏng hoặc mất, chỉ kiểm một phiên bản cụ thể với hash tin cậy lưu riêng. ARCHIVE_ONLY chưa chuyển bản đang dùng. Không tự sửa pointer, xóa khóa .writer, reset worktree hay mở lại công việc. Chỉ phục hồi khi có quyền và đã kiểm tra không còn tiến trình ghi. Giữ nguyên bản lỗi để đối chiếu. Khi dùng Git bundle, xác minh ở đích riêng trước. Với backup được cấp quyền, dùng đích thứ hai có kiểm soát truy cập và loại credentials, dữ liệu thật, transcript, browser profile, data directory. Kiểm hash và Git identity ở đích riêng trước khi dựa vào bản sao.
- Nếu không có công cụ, giữ bản tóm tắt được phép và ghi rõ chưa xác minh snapshot. Không hạ gate.

## V4.1 structured identifiers

The contract declares required exact values and source references. Validate them before snapshot and resume; distinguish candidate evidence from uncommitted pilots. Preserve the product, ADR/decision, roadmap, feature and task references and check next-task prerequisites. See [V4.1](../../../../docs/plan/VALORA_AGENT_OPERATING_PROTOCOL_V4_1.md).

## Ghi một lần, dùng lại khi chuyển phiên

Dùng các trường tương ứng trong Compact Task Contract và TASK_STATE hiện có. Tóm tắt khoảng 150–250 token, cho phép dài hơn để giữ định danh cần thiết. Dẫn tới hợp đồng và evidence thay vì sao chép log. Ghi N/A kèm lý do hoặc chưa xác minh nếu thiếu dữ liệu.

| Mục | Dữ liệu tối thiểu |
| --- | --- |
| Nguồn | Thời gian và múi giờ, task, vai trò, Playbook §3.1, quyết định PO, phiên bản hợp đồng, nội dung chưa hợp nhất và giới hạn quyền |
| Git và môi trường | Main, CODEX blob, CI run/attempt/SHA và kết luận đã kiểm, baseline riêng nếu có. Issue/PR, branch, worktree, common dir, HEAD/tree local và remote, diff đang dở, phạm vi tài nguyên |
| Kết quả | Việc đã xong, lịch sử thất bại, điều đã thử và căn cứ, bằng chứng cùng hash nếu có. Ghi nguồn và thời điểm cuối được kiểm |
| Đang chờ | CI run/URL/attempt/SHA hoặc reviewer, cửa sổ, session, model, HEAD/tree, nơi lấy final, trạng thái, PO theo dõi. Tách dữ liệu thiếu khỏi blocker có hành động và nguyên nhân |
| Subagent | Nếu có, lưu ID thật, mục tiêu, model/effort yêu cầu và xác nhận, tình trạng, link kết quả, phần đã được Codex kiểm, usage thực đo hoặc chưa biết. Khi không thể nối phiên, xác minh artifact trước khi quyết định làm lại |
| Quyết định và bài học | Nguồn, trigger, căn cứ, đã quan sát hay giả thuyết, trạng thái xác nhận và khi nào hết hiệu lực. Thiếu nơi lưu thì giữ ghi chú ngắn PENDING RECORD. Chỉ đưa vào nguồn chính thức với quyền thích hợp |
| Kết thúc | Bước kế được phép, điều kiện để bắt đầu, STOP, việc đòi PO quyết định, vị trí bản bàn giao và hồ sơ gốc |

## Câu mở phiên

“Dùng $valora-session-handoff tiếp nhận hồ sơ tại đường dẫn anh gửi. Kiểm lại căn cứ, báo sai khác, việc đang chờ và điểm dừng. Chỉ tiếp tục phần được phép nếu anh yêu cầu tiếp tục.”

Nếu skill chưa được nhận diện, cung cấp đường dẫn đến bản đã kiểm tra để phiên mới đọc. Câu mở phiên giúp định vị. Không thay bằng chứng giao Dev hoặc quyết định PO.

## Báo cáo tiếp nhận

Báo `PROJECT AUTHORITY READY: YES/NO` cho hành động cụ thể, nguồn vừa kiểm, checkpoint gần nhất và sai khác. Tách pending evidence khỏi blocker đã biết. Kết thúc bằng bước được phép, điều kiện còn thiếu và STOP. Một reviewer có final hợp lệ vẫn được giữ khi bên kia chưa xong trên cùng HEAD. Không tuyên bố PASS hoặc đã lưu bài học chỉ từ lời của phiên trước.

<!-- GOV-01 isolated routing canary: continuity -->

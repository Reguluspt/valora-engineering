# VALORA — Quy trình vận hành agent V4.1

PO duyệt V4.1 ngày 20/12/2026. Phần quản trị có hiệu lực theo [chứng nhận #286 trên main `4811f6d`](https://github.com/Reguluspt/valora-engineering/pull/286#issuecomment-7933424481). Chỉ tự động giao việc và đánh thức phiên khi Automation đã được nghiệm thu riêng, chứng nhận trên đúng SHA của main và được phép bật.

Mục tiêu là giảm chi phí điều phối Codex đồng thời giữ khả năng truy vết từng quyết định, thay đổi và kết quả kiểm thử.

## 1. Các quyết định đã duyệt

| Nội dung | Quy tắc V4.1 |
|---|---|
| Phiên làm việc | Một nhiệm vụ có một chat Codex chính. Giữ UUID qua các lượt giao việc, sửa lỗi, nghiệm thu và chốt kết quả. |
| Model | Mặc định GPT-6.2 Sol Medium. Đổi mức suy luận giữa các lượt theo rủi ro. Ghi nhận cấu hình thực tế. |
| Triển khai | Codex chịu trách nhiệm cuối cùng. Codex có thể giao một worker OpenCode Go viết code và test trong phạm vi hợp đồng đã duyệt. Mỗi phạm vi có một bên ghi tại một thời điểm. |
| Chờ | Codex kết thúc lượt giao việc. Script khởi chạy OpenCode, kiểm tra bàn giao và đánh thức cùng UUID đúng một lần cho mỗi lần giao. |
| Nghiệm thu | Lượt được đánh thức đọc diff, kiểm tra nguồn, chạy lại test cần thiết và quyết định bước tiếp theo. Bỏ lượt chỉ xác nhận đã nhận. |
| Review | Khi cần review độc lập, dùng một reviewer Antigravity và giữ yêu cầu chặt hơn của hợp đồng nếu có. Codex chịu trách nhiệm nghiệm thu nội bộ. |
| CI và tích hợp | Kiểm thử tại local trước khi push, đóng băng một SHA, Draft PR, review và CI đúng SHA. PO theo dõi CI và reviewer theo GOV-01. Merge cần PO phê duyệt. |

**Thẩm quyền hiện hành.** Khi giao việc hoặc chọn reviewer, đối chiếu [CODEX §10.1](../../CODEX.md#101-responsibilities) trên main đã xác minh và hợp đồng đang có hiệu lực. V4.1 bổ sung V2. Mỗi ngoại lệ chỉ áp dụng trong phạm vi đã duyệt.

**Lịch sử trước V4.1.** Tại [mốc `209e39b`](https://github.com/Reguluspt/valora-engineering/blob/209e39b5d7a72f2b13022a056e234c4b85868131/CODEX.md#101-responsibilities), chỉ Codex được triển khai và nhóm High/Product/Security cần hai reviewer độc lập.

## 2. Mô hình và quyền quyết định

| Nhiệm vụ | Người hoặc công cụ thực hiện | Quyền và điều kiện |
|---|---|---|
| Phạm vi, nghiệp vụ, ngoại lệ quan trọng, merge | PO | Phê duyệt kết quả nghiệp vụ, thay đổi thẩm quyền, chi phí mới và tích hợp trên SHA cụ thể. |
| PM, điều phối, hợp đồng, kiểm tra kết quả thông thường | Codex `gpt-6.2-sol` Medium | Một đầu mối giữ bối cảnh, quyết định kỹ thuật trong phạm vi cho phép, chịu trách nhiệm về diff và bằng chứng. |
| Kiến trúc, chẩn đoán khó, xử lý phụ thuộc phức tạp | Cùng Sol High | Tăng mức trước bước cần phân tích sâu. |
| Migration, phân quyền, tenant isolation, giao dịch có rủi ro cao, Gate chính thức | Cùng Sol XHigh | Giữ mức bảo vệ qua các lần sửa và bàn giao của cùng vấn đề. Gate chính thức tách khỏi kiểm tra local thông thường. |
| Lập trình, test và sửa lỗi có hợp đồng rõ | OpenCode Go `opencode-go/deepseek-v4.1-flash` | Developer mặc định cho phạm vi phù hợp. Chỉ sửa tệp và dùng tài nguyên được giao. |
| Thao tác đơn giản, lặp lại | Script trước, sau đó OpenCode Go `opencode-go/hy4-flash` nếu cần | Ưu tiên lệnh xác định được kết quả. |
| Câu hỏi độc lập về bằng chứng hoặc giao diện | Tùy chọn `gpt-6-luna` Low hoặc `gpt-6.1-terra` Medium | Chỉ khi hợp đồng cho phép và chi phí bàn giao hợp lý. |
| Phản biện kiến trúc đặc biệt phức tạp | `gpt-6.3-astra` Medium/High | Cần thẩm quyền riêng cho model và mức suy luận. |
| Review độc lập | Antigravity, dự kiến `gemini-4-hydrogen-high` High | Xác minh quyền truy cập, quota khả dụng và model native khi giao. Reviewer không tham gia viết ứng viên. |

### Chuyển mức suy luận

1. Kiểm tra danh mục của tài khoản, hợp đồng và lựa chọn thực tế. Ưu tiên yêu cầu model cụ thể của nhiệm vụ. Nếu có xung đột với mức bảo vệ bắt buộc, dừng phần liên quan và báo Gate Owner.
2. Mặc định tự làm việc nhỏ ở Medium. Khi cần High hoặc XHigh, kết thúc bước hiện tại, lưu checkpoint, chọn mức mới trong cùng chat trước lượt tiếp theo. Ghi model và reasoning yêu cầu, thực tế và lý do chuyển.
3. Queue gửi văn bản vào chat đang có. Bộ chọn model của Desktop quyết định cấu hình. Khi cần đổi mức trước khi thức dậy, chọn và xác minh trước lúc gửi tín hiệu. Nếu công cụ chưa hỗ trợ đổi mức đáng tin cậy, dùng bộ chọn thủ công. Nếu cấu hình thực tế sai, dừng trước thao tác cần mức đó.
4. Chỉ giảm về Medium sau khi phần việc rủi ro cao đã được xử lý và bước sau độc lập. Không đổi model chỉ vì hết quota. Không tự chuyển giữa các họ model, dùng alias hoặc bật Max, Ultra hay Persistent.
5. W04 đã xác minh chuyển Medium → High → Medium trên cùng UUID. Tự chuyển theo luật, XHigh và chuyển giữa các họ model cần kiểm chứng riêng.

### Subagent và phiên mới

- Mặc định dùng **0 subagent Codex**. Không tạo agent giám sát, một phiên phụ để nhận tín hiệu hoặc một chat mới chỉ để đổi reasoning.
- Ngoại lệ cho một câu hỏi chỉ đọc, tách biệt, đã được phép, có ngân sách và tiêu chí trả lời. Giao tối thiểu dữ liệu, dùng cơ chế chờ native khi phù hợp, tính cả usage con và chi phí kiểm tra. Không giao tiếp xuống cấp khác, không sửa ứng viên, không thay reviewer.
- Trước mỗi lần chờ PO quyết định, áp dụng [P10–P12](VALORA_PM_OPERATING_PLAYBOOK_V1.md#decision-stops). Mở chat mới khi chuyển task, cần khôi phục hoặc khi ngữ cảnh tích lũy gây rủi ro cụ thể cho bước tiếp theo. Khi khôi phục, đối chiếu checkpoint, UUID mới, worktree, HEAD và trạng thái lần giao trước. Vô hiệu hóa đích đánh thức cũ trước khi nối lại.

## 3. Vòng đời một nhiệm vụ

### Bước 1 — Xác minh và lập hợp đồng

Codex đọc quy định đang có hiệu lực, xác minh main, SHA/tree, CODEX blob, CI nền, worktree, nhánh, WIP, quyền, model và công cụ. Chỉ đọc phần liên quan. Giữ bằng chứng hợp lệ và ghi rõ phụ thuộc. Khi lệch baseline có ảnh hưởng, xử lý theo quyền rebaseline của task.

Hợp đồng ghi mục tiêu, AC dương và âm, phạm vi tệp, rủi ro, bên thực hiện, tài nguyên, hành động bị cấm, runtime, lệnh test, ngân sách, thời hạn, mức sửa lại, vị trí bằng chứng và điểm dừng. Ghi rõ quyền đối với commit, push, PR và tích hợp. Task frontend áp dụng quy tắc kiến trúc frontend. Task dữ liệu có rủi ro áp dụng quy tắc chứng minh PostgreSQL và môi trường thật.

Trước triển khai, báo [lựa chọn skill và phân công P07–P09, P13](VALORA_PM_OPERATING_PLAYBOOK_V1.md#before-implementation). Với USE hoặc PARTIAL đủ quyền, chủ động giao theo bước 2. Với NO, nêu lý do và tiếp tục phần Codex được giao. Giữ [luồng PostgreSQL local](VALORA_PM_OPERATING_PLAYBOOK_V1.md#local-postgresql) tách khỏi cơ chế đánh thức worker.

### Bước 2 — Giao việc và kết thúc lượt

1. Codex xác minh baseline và điều kiện tái hiện. Nếu là lỗi, lưu bằng chứng RED trước khi sửa khi khả thi. Chạy kiểm tra nền cần thiết.
2. Tạo hợp đồng giao việc gắn `task_id`, `run_id`, UUID chat, SHA/tree, worktree, model, đường dẫn biên nhận riêng của lần chạy và thời hạn. Ghi hash của hợp đồng. Xác nhận đúng một bên đang có quyền ghi.
3. Gửi lệnh giao bằng thông điệp cuối có mã lần chạy. Script chỉ khởi chạy OpenCode sau khi xác nhận lượt giao đã thực sự hoàn thành đúng mã. Nếu có lỗi tiền điều kiện, không khởi chạy.
4. Trong lúc OpenCode làm việc, phiên Codex đã kết thúc lượt. Chỉ script theo dõi tiến trình, sự kiện và biên nhận. Mục tiêu là 0 sự kiện usage Codex do giám sát.

### Bước 3 — Xác thực bàn giao và đánh thức

- Script ghi phiên OpenCode, model, thời điểm bắt đầu và kết thúc, exit code và vị trí báo cáo native. Với TUI mở lâu, dùng trạng thái nhiệm vụ native hoặc biên nhận hoàn tất đã xác minh. Cửa sổ tương tác theo yêu cầu PO được giữ mở.
- Biên nhận gồm mã task/lần chạy, SHA gốc, trạng thái, file đã sửa, test và kết quả, vấn đề còn lại. Script đối chiếu với trạng thái Git, phạm vi, hash và dữ liệu lần chạy. Nội dung worker là dữ liệu để kiểm chứng. Chỉ dùng mẫu thông điệp cố định và giá trị đã kiểm tra khi đánh thức.
- Sau khi worker kết thúc, gửi một thông điệp nghiệm thu qua `codex queue --thread <UUID> --resume --message <thông điệp>`. Dùng đúng UUID đã lưu. Ghi mã queue, thời điểm và cảnh báo CLI.
- Thành công cần một lượt mới trên đúng UUID, ID lượt khác lượt giao, nguồn kích hoạt queue, đúng task/lần chạy và model/effort. Lưu kết quả cuối của lượt nghiệm thu. Exit code 0 của CLI chỉ xác nhận lệnh đã trả về.
- Điều kiện đã thử là Desktop đang mở, đúng chat và máy có thể nhận queue. CLI từng báo lỗi resume qua daemon trong khi Desktop vẫn nhận hàng đợi. Trường hợp đóng Desktop, khởi động lại máy và mất kết nối cần kiểm chứng riêng.

| Sự kiện | Script và Codex xử lý |
|---|---|
| Bàn giao hợp lệ | Đánh thức một lần để nghiệm thu trực tiếp. |
| Worker thoát nhưng thiếu hoặc sai định dạng biên nhận | Phát hiện khi thoát, đối chiếu báo cáo native. Cho hoàn thiện biên nhận tối đa một lần nếu có đủ bằng chứng. |
| Sai task, SHA, hash, phạm vi hoặc phiên | Cách ly kết quả, đánh dấu HOLD, báo vấn đề cho đúng phiên điều phối. |
| Tín hiệu trùng | Đối chiếu task, run, UUID và trạng thái đã gửi. Không tạo lượt mới nếu đã gửi hoặc đã tiếp nhận. |
| Timeout, lỗi, hết quota, thiếu quyền | Ghi trạng thái cụ thể và đánh thức một lần để xử lý nếu có thể. Kiểm tra quyền ghi đã được trả lại trước khi giao lại. |
| Đã queue mà chưa thấy lượt mới trước hạn | Ghi trạng thái chờ xác minh, kiểm tra hàng đợi và nhật ký. Báo PO kèm UUID và checkpoint. Không gửi lặp mù. |
| PO đã tiếp tục xử lý hoặc một lượt khác đang chạy | Gộp vào checkpoint và đối chiếu trước khi gửi để tránh hai lần xử lý. |

Đề xuất dùng sổ giao việc lưu bền để chống trùng sau khởi động lại. W06 mới xác minh hai tín hiệu trùng trong một tiến trình. Đây là yêu cầu cần triển khai và thử thêm trước khi tuyên bố hỗ trợ khôi phục sau sự cố.

### Bước 4 — Nghiệm thu local và sửa lỗi

Lượt được đánh thức tự đọc biên nhận, kiểm tra HEAD, diff, file ngoài phạm vi, dữ liệu được bảo vệ và kết quả gốc. Chạy lại kiểm tra cần thiết. Yêu cầu một quyết định có bằng chứng ngay trong lượt này.

| Kết quả | Hành động |
|---|---|
| PASS | Đạt bước hiện tại. Tiếp tục trong phạm vi được cấp hoặc dừng nếu hợp đồng chỉ cho phép local. |
| FAIL có lỗi thông thường của OpenCode | Gửi một lần sửa có mục tiêu kèm bằng chứng. Mỗi lần giao có mã riêng. |
| Lỗi lặp lại hoặc vấn đề kiến trúc | Thu hồi quyền ghi của worker, Codex tiếp quản ở High hoặc XHigh theo rủi ro, kèm lịch sử các lần thất bại. |
| BLOCKED / INCOMPLETE | Ghi bằng chứng, quyền hoặc điều kiện còn thiếu. Chỉ làm phần có thể tiếp tục độc lập. |
| HOLD / lỗi nghiêm trọng chưa giải quyết | Trình Gate Owner hoặc PO. Kết quả do Sol thực hiện thất bại Gate chính thức thì dừng tự thử lại. |

Lỗi trong vòng phát triển được xử lý theo test và AC. Giữ mọi lần thất bại và bằng chứng sửa. Không hạ tiêu chí để đạt PASS. Nếu dùng Terra có phép và bị từ chối nghiệm thu hai lần liên tiếp, chuyển Sol XHigh kèm hai bộ bằng chứng đã loại dữ liệu nhạy cảm.

### Bước 5 — Kiểm thử, đóng băng và Draft PR

| Cấp | Yêu cầu |
|---|---|
| T0 | Test tập trung vào thay đổi, gồm ca thành công và ca từ chối phù hợp. |
| T1 | Regression của chức năng và phụ thuộc chịu ảnh hưởng. |
| T2 | Kiểm tra tĩnh, lint, type, build, bảo mật, tài liệu hoặc skill theo phạm vi. |
| T3 | Kiểm chứng E2E, PostgreSQL, storage hoặc runtime thật theo rủi ro và hợp đồng. Ghi căn cứ khi N/A. |
| T4 | CI trên HEAD của PR và CI trên SHA mới của main sau merge theo Gate. |

- Hoàn thành T0–T3 bắt buộc ở local trước lần push đầu. Thiếu kiểm tra bắt buộc vẫn là INCOMPLETE. Ngoại lệ đẩy sớm chỉ áp dụng cho bằng chứng từ xa đã được duyệt, ghi lý do, bằng chứng chỉ có thể chạy từ xa, việc local đã xong và nguyên nhân không thể tiếp tục local. Nếu còn thiếu kiểm tra local bắt buộc, ghi First Push Maturity = NO.
- Trước khi đóng băng, kiểm tra main hiện hành, diff, tệp thay đổi, `git diff --check`, worktree và quyền commit. Ghi một HEAD sạch, tree, manifest và checksum. Khi được phép, push và mở hoặc cập nhật cùng Draft PR. Xác minh HEAD thực tế trước khi giao review và nhận CI.
- Tái sử dụng kiểm chứng local theo đúng hash nguồn, phụ thuộc, runtime và cấu hình. Đổi HEAD cần làm mới review bắt buộc và CI của ứng viên. Nếu các ứng viên phụ thuộc nhau, tuần tự hóa đóng băng, review và CI để tránh dùng bằng chứng đã lỗi thời.

### Bước 6 — CI và review độc lập

**CI Light.** Main đã có cơ chế phân luồng. Ở baseline đã kiểm tra, chỉ bốn đường dẫn sau có thể được xét, còn phụ thuộc cấu hình bật, dạng thay đổi và kiểm tra của bộ phân loại tin cậy.

- `docs/index.md`
- `.agents/skills/valora-session-handoff/SKILL.md`
- `.agents/skills/valora-session-handoff/agents/openai.yaml`
- `.agents/skills/valora-session-handoff/references/continuity.md`

PR ngoài danh sách, hỗn hợp, thay đổi code, CI, script thực thi, quyền, guard hoặc chưa xác định chắc chắn phải đi luồng Full. Bản cập nhật quy trình V4.1 liên quan nhiều tệp nên dự kiến chạy Full. Việc mở rộng danh sách cần được xét riêng.

**Review theo rủi ro** ([CODEX §10.3](../../CODEX.md#103-proportional-verification))

| Rủi ro | Bằng chứng review |
|---|---|
| Thấp | Codex xác minh và CI bắt buộc. |
| Trung bình | Một reviewer độc lập khi việc review mang lại giá trị rõ ràng và được ghi trong hợp đồng. |
| High / Product / Security | Đóng băng một HEAD. Yêu cầu một reviewer Antigravity độc lập, Gate chính thức do Gate Owner quyết định và các kiểm chứng runtime, CI/E2E áp dụng. Giữ yêu cầu chặt hơn của hợp đồng nếu có. |

- Antigravity nhận một gói đầy đủ gắn với ứng viên đóng băng. Gồm AC, SHA/tree, diff, manifest, nguồn liên quan, test và bằng chứng gốc. Xác minh session ID, model, quyền đọc bằng chứng và cửa sổ tương tác trước khi bàn giao. Reviewer được thực hiện phân tích và thử nghiệm phù hợp trên tài nguyên được phép, giữ ứng viên chính thức ở chế độ chỉ đọc.
- Thiếu reviewer bắt buộc thì ghi REVIEW_INCOMPLETE. Nếu cần thay thế, trình PO chọn tuyến độc lập được cấp phép. Codex phân loại phát hiện, lưu quyết định và kiểm chứng lại sau khi sửa.
- **GOV-01.** Với CI và review chính thức, Codex xác minh đã khởi chạy thực sự, lưu checkpoint, bàn giao PO theo dõi và kết thúc lượt. Sau khi PO thông báo, Codex xác minh kết quả native, SHA và quyết định Gate. Chỉ áp dụng cơ chế tự đánh thức OpenCode ở local sau khi phần Automation được nghiệm thu riêng và chứng nhận trên đúng SHA của main. Tự động theo dõi CI hoặc Antigravity cần quyết định riêng.

### Bước 7 — Gate và tích hợp

Codex kiểm tra từng AC, bằng chứng T0–T4 áp dụng, review, phát hiện còn mở, ngoại lệ và phạm vi. Ghi verdict cùng SHA. Dừng đúng ranh giới local, Draft hoặc Gate mà nhiệm vụ yêu cầu.

Khi PO duyệt tích hợp trên SHA cụ thể, kiểm tra lại live PR HEAD và main, chuyển Ready theo quyền, squash merge có bảo vệ expected HEAD, xác minh CI thành công trên commit thực tế của main. Chỉ sau đó mới chứng nhận, cập nhật checkpoint và Issue theo yêu cầu, giải phóng nhiệm vụ phụ thuộc và dọn tài nguyên được phép.

## 4. Checkpoint, ngữ cảnh và ngân sách

- Mỗi task lưu một chỉ mục bằng chứng cục bộ và nhật ký các lần chạy. Ghi Issue, PR, quyền, AC, rủi ro, baseline, WIP, HEAD/tree, UUID, ID lượt, worker, model/effort yêu cầu và thực tế, bên có quyền ghi, lệnh test, exit code, kết quả, đường dẫn, hash, thời gian, quota, verdict và bước tiếp theo. Giữ dữ liệu thất bại trước đó.
- Chỉ gửi tham chiếu, diff cần thiết và phần log liên quan. Loại bỏ bí mật và thông tin nhạy cảm khỏi gói bàn giao. OpenViking dùng tùy chọn sau khi đối chiếu repo. Tắt tự động recall, capture và injection. Giới hạn ngữ cảnh 300 token thông thường, 600 khi resume/debug, tối đa 1.000 khi có lý do trước truy xuất. Chỉ lưu bài học bền vững đã chứng nhận.
- Xác định giới hạn trước khi chạy. Đến 80% dừng mở rộng tùy chọn, đến 100% dừng chi vượt thẩm quyền. Nếu thiếu số đo, ghi UNKNOWN. Ưu tiên quota Codex. Không bắt buộc đo quota OpenCode Go.
- Ghi token input, phần cached, input chưa cache, output, reasoning và total theo bộ đếm native. Không cộng kép cache, reasoning hoặc agent con. Ghi quota 5 giờ và tuần ở đầu, sau giao, sau worker và sau nghiệm thu. Tách thời gian chuẩn bị, thực hiện, chờ, độ trễ đánh thức và tổng thời gian. Ghi cả lần lỗi và số lần sửa.

### Duy trì ngữ cảnh qua các phiên và các task

Một task là một đơn vị công việc có mục tiêu, phạm vi và AC có thể nghiệm thu độc lập. Giữ một UUID từ khi khởi tạo đến closeout, kể cả khi sửa lỗi, đổi reasoning, chờ worker, review, CI hoặc chờ phê duyệt. Khi task tiếp theo có hợp đồng độc lập, mở chat mới. Chỉ chuyển giữa chừng khi cần khôi phục sự cố hoặc ngữ cảnh tích lũy gây trở ngại, có checkpoint và kiểm tra phiên cũ trước khi giao lại quyền.

Dùng các nguồn chính thức đang có hiệu lực, bổ sung hồ sơ có cấu trúc theo năm tầng.

| Tầng | Nội dung cần giữ | Nguồn ưu tiên |
| --- | --- | --- |
| 1. Sản phẩm | Mục đích, đối tượng, luồng nghiệp vụ, giới hạn và quyết định PO | Main, đặc tả sản phẩm, quyết định PO còn hiệu lực |
| 2. Kiến trúc và quyết định | ADR, nguyên tắc bảo mật, phương án được chọn và bị loại bỏ, căn cứ và điều kiện xem xét lại | ADR, CODEX, Issue/PR và hợp đồng có thẩm quyền |
| 3. Roadmap | Giai đoạn, tiến độ chứng nhận, thứ tự phụ thuộc, HOLD và phạm vi đã duyệt | Roadmap và tracker hiện hành |
| 4. Epic/Feature | Mục tiêu, AC, các thành phần đã có, khoảng trống và prerequisite | Feature contract, Issue, PR |
| 5. Task | Danh tính mã nguồn, trạng thái thực tế, WIP, kết quả, bước tiếp theo và STOP | Checkpoint TASK_STATE và chỉ mục bằng chứng |

PM/Codex cập nhật các tầng liên quan tại closeout theo thẩm quyền. Một quyết định chỉ có hiệu lực trong phạm vi được cấp. Đưa ý tưởng mới ra backlog có tham chiếu, giữ thứ tự roadmap và kiểm soát phạm vi đang thực hiện. Không cần một phiên PM chạy thường trực.

**Cơ chế chuyển giao**

1. Phiên bàn giao chọn đúng chế độ CHECKPOINT/HANDOFF, tổng hợp kết quả và giới hạn. Kiểm tra task tiếp theo thuộc roadmap, đóng góp vào mục tiêu sản phẩm, có prerequisite, phù hợp quyết định trước và phạm vi được cấp.
2. Dùng kho được phép với `Management/ACTIVE_TASK.json`, `Tasks/<task_id>/TASK_STATE.json`, `Management/COST_LEDGER.csv`, `Management/Handoffs/CURRENT.md` và archive theo skill valora-session-handoff hiện có. Một writer cập nhật kho tại một thời điểm. Kho pilot và kho chính thức tách riêng. Tạo snapshot có version, manifest checksum và lưu hash tham chiếu độc lập. Tránh copy transcript, log lớn, dữ liệu thật và bí mật vào checkpoint.
3. Phiên mới mở từ workspace đã cấu hình hoặc root hồ sơ đã duyệt. Chỉ cần lời mở đầu ngắn như “Tiếp nhận Valora theo hồ sơ bàn giao gần nhất, xác minh căn cứ và tiếp tục phần được phép.” Tìm CURRENT và ACTIVE_TASK, kiểm tra version/hash bằng helper, đọc TASK_STATE và chỉ truy xuất các nguồn của năm tầng liên quan.
4. Xác minh live main, CODEX, Git common dir, branch, HEAD/tree, worktree/status/diff, PR và CI đúng SHA/attempt, quyền và prerequisite. Khoá liên kết giữa hồ sơ và bằng chứng. Bằng chứng pilot ngoài commit phải được đánh dấu riêng. Khuyến nghị từ phiên trước cần đối chiếu với điều kiện hiện hành.
5. Báo readiness của hành động cụ thể, sai khác, việc đã hoàn thành, việc đang chờ, bước kế và STOP. Khi checkpoint lỗi, giữ bản lỗi và giải quyết sai khác trước khi sử dụng cho hành động phụ thuộc. Nếu người dùng yêu cầu chỉ tiếp nhận, kết thúc ở báo cáo.

LOCAL_MATCH chỉ chứng minh snapshot và đầu vào trùng khớp. Checkpoint có checksum hợp lệ nhưng SHA lỗi thời có thể vẫn trả LOCAL_MATCH. Kiểm tra nguồn live là bắt buộc khi hành động phụ thuộc vào đó. Phiên mới không mặc nhiên có quyền tạo PR, chạy CI, merge, gọi agent hoặc phục hồi dữ liệu chỉ từ checkpoint.

### Kiểm tra định danh bắt buộc

Tách checkpoint thành trường có cấu trúc được kiểm tra bằng công cụ và phần tóm tắt nghiệp vụ do Codex viết.

| Nhóm | Trường bắt buộc khi áp dụng |
| --- | --- |
| Task và thẩm quyền | task_id, contract/version, quyền và quyết định còn hiệu lực, phạm vi, rủi ro, AC, STOP |
| Git và runtime | main, CODEX blob, baseline CI, HEAD/tree, branch, common dir/worktree, trạng thái WIP, runtime/resource ID có liên quan |
| Delivery | Issue/PR, CI run/attempt/SHA, verdict, review session/model/SHA, artifact index |
| Định danh nghiệp vụ | ID/mã đối tượng, template/version, content hash, snapshot/digest và nguồn theo hợp đồng |
| Bàn giao worker | run_id, UUID, model/effort, receipt, exit code, phạm vi/hash, trạng thái gửi/nhận tín hiệu |
| Tiến độ và quyết định | Việc đã chứng minh, điều còn thiếu, quyết định/nguồn, lý do, bài học, hành động tiếp theo được phép |

Mỗi hợp đồng xác định danh sách định danh cần bảo toàn. Script điền từ nguồn đã kiểm, kiểm kiểu/định dạng và so sánh giá trị chính xác với nguồn có thẩm quyền trước khi lưu và khi tiếp nhận. Thiếu trường bắt buộc, sai mã hoặc hash thì đánh dấu hồ sơ chưa đủ cho hành động liên quan, bổ sung và xác minh theo nguồn. Không cố định các trường riêng DOC-Q làm bắt buộc cho mọi task.

Ví dụ trong DOC-Q, `contract.template_identity` phải chứa company_code, fixture_sha256, fixture_path, source_commit và source_file. Pilot kiểm chính xác:
- Company code `DOCQ-PILOT-THIEN-THANH`.
- SHA-256 mẫu đã làm sạch `3775ef119f263dff405a94a9ec71e7773d3096c53fa856a56037aaa9791c61d2`.
- Phạm vi gốc `31c61c77a4a3ec6445a51e35447e0bf0c1e06a4d`, phân biệt 16 test ở worktree bổ sung chưa commit với bằng chứng PR chính thức.

Giữ nguyên ý nghĩa nghiệp vụ khi tóm tắt. DOC-Q xuất báo giá Word theo công ty để gửi xác nhận, ký và đóng dấu. Ghi rõ phương án phiếu đề nghị báo giá đã bị PO bác bỏ. Chỉ chuyển sang feature mới khi hợp đồng và các phụ thuộc cho phép.


## 5. Kết quả pilot và tiêu chí áp dụng

Cùng bài DOC-Q trên `31c61c77a4a3ec6445a51e35447e0bf0c1e06a4d`. OpenCode Go DeepSeek V4.1 Flash bổ sung một test cho mẫu đúng nhà cung cấp nhưng sai mã công ty. DOC-Q trả HTTP 409 với `docq_template_company_mismatch` trước khi đọc byte mẫu, render hoặc ghi dữ liệu. Cả hai lượt đều đạt 16/16 test local.

| Chỉ số | Lượt trước | Một phiên Sol Medium |
|---|---:|---:|
| Phiên Codex thực hiện trong khoảng đo | 2 | 1 |
| Tổng token Codex thực hiện | 4.165.693 | 326.368 |
| Input chưa cache | 120.684 | 8.091 |
| Token Codex trong lúc OpenCode chạy | 1.739.987 | 0 |
| Thời gian thực hiện | 217,88 giây | 220,47 giây |
| Từ khi worker xong đến khi lượt mới bắt đầu | 10,24 giây | 9,12 giây |

Phiên mới có hai lượt. Giao việc dùng 123.519 token, nghiệm thu dùng 202.849 token. Quota tài khoản 5 giờ lần lượt là 41%, 42%, 42%, 43%. Quota tuần là 22%, 22%, 22%, 23%. Trong khoảng worker chạy, không có sự kiện usage ở chat pilot hoặc phiên chuẩn bị bên ngoài.

Tổng token trong khoảng thực hiện giảm 92,2%. Khi cộng 864.846 token chuẩn bị thử nghiệm bên ngoài, tổng là 1.191.214 token, thấp hơn 71,4% so với lượt trước và mất 309,84 giây. Hai lần có kích thước ngữ cảnh và cách chuẩn bị khác nhau. Một bài thử chưa tách được hiệu quả riêng của từng thay đổi, chưa chứng minh mức giảm quota tương ứng hoặc tăng tốc toàn bộ quy trình. Pilot chỉ nghiệm thu local.

**Đánh giá sau 10 nhiệm vụ tương đương.** Theo dõi tỷ lệ bàn giao đúng UUID, số lượt thừa, chi phí chuẩn bị, token và quota thực tế, độ trễ, thời gian hoàn tất, số lần sửa, phát hiện sau review và First Push Maturity. Mục tiêu vận hành gồm 0 lượt polling bằng LLM, 0 đánh thức trùng, 100% bằng chứng đúng nguồn, 100% review bắt buộc và First Push Maturity ≥ 90%. Mục tiêu thử nghiệm giảm ≥ 25% token và ≥ 20% thời gian được đánh giá riêng. Chất lượng và thẩm quyền luôn ưu tiên.

### Pilot cơ chế chờ, chuyển reasoning và tiếp nhận liên phiên

| Kiểm chứng | Kết quả quan sát được |
| --- | --- |
| W01–W08 | Native wait, process wait qua script, queue, thiếu biên nhận và loại trùng trong cùng tiến trình đã được kiểm. W04 thành công khi Desktop đang mở. |
| W04 đổi reasoning | Giữ UUID, Medium → High → Medium theo nhật ký. Lượt High trả đúng nội dung, 16.099 token, 7,08 giây, quota hiển thị 87%/14% trước và sau. Đây là câu xác nhận ngắn, chưa đo được lợi ích của reasoning cao cho công việc thực tế. |
| DOC-Q một phiên | 2 lượt Sol Medium, 0 sự kiện usage khi OpenCode chạy, 16/16 ca đạt. |
| H01–H10 ban đầu | Hai phiên Sol Medium độc lập. 57.366 token, 67,63 giây. H04/H10 thiếu company code và template hash. B phục hồi đúng nghiệp vụ, phân biệt test local với PR và bác checkpoint cũ dù LOCAL_MATCH. |
| H04/H10 lần sửa qua App Server | 69.838 token, 24,39 giây, quota 5 giờ 20→23%, tuần 19→19%. B lịch sử trống tự gọi 6 công cụ đọc giới hạn để tìm, xác minh và tiếp nhận hồ sơ. |
| H04/H10 lần sửa qua CLI, trước MXC | 120.896 token, 72,60 giây, quota 5 giờ 13→16%. Phiên trả STOP do provisioning không khả dụng. Giữ bằng chứng thất bại. |
| H04/H10 sau MXC | 303.097 token (287.794 cached input), 85,48 giây, quota 5 giờ 29→36%, tuần 20→21%. CLI tự tìm checkpoint từ lệnh ngắn, helper xác nhận LOCAL_MATCH, đối chiếu hai định danh, Git/PR/CI và STOP. |

Hai định danh bắt buộc đã được tra từ nguồn và ghi vào snapshot kế tiếp. Bản lưu mới có version `20261220T131659941954Z-cd5ecf89876b`, SHA-256 manifest `2ac6f6848b26af2bcc5f36bfc0c146671987caecd68e9f8e2d7e93bc89514976`. Bản cũ vẫn được lưu trong archive. Pilot đầu H01–H10 còn có 779.973 token từ phiên điều phối trong khoảng đo quota, tổng quan sát 837.339 token. Lần sửa qua CLI thất bại và App Server thành công cộng 190.734 token của các phiên thử. Lần CLI sau MXC được ghi riêng. Mọi quota là số cấp tài khoản, có hoạt động điều phối đồng thời và làm tròn theo phần trăm nguyên. Không suy diễn chi phí riêng từ chênh lệch này.

**Khắc phục đường thực thi CLI.** Nguyên nhân trực tiếp là Protected Core registration thiếu hoặc lỗi thời trong sandbox Windows elevated. Máy hỗ trợ MXC. Đã bật `[features] prefer_mxc = true` trong cấu hình Codex cá nhân và giữ elevated làm fallback. Đã sao lưu nguyên cấu hình, kiểm tra đọc thành công và từ chối ghi khi dùng profile read-only, sau đó CLI mặc định chạy được. Một truy vấn dùng đường dẫn theo LOCALAPPDATA trong sandbox lỗi do môi trường khác, phiên thử đã tiếp tục bằng đường dẫn phù hợp và hoàn thành. Lỗi đăng ký elevated chưa được sửa. Không suy rộng thành mọi máy đều hỗ trợ MXC. Khi bootstrap kiểm tra model, runtime và quyền thực tế; thực hiện probe đúng profile, ghi BLOCKED nếu công cụ bắt buộc không hoạt động.

Bộ pilot đã xác minh local workflow và tiếp nhận DOC-Q. Các trường hợp Desktop đóng, host reboot, chống trùng bền vững qua restart, tự động thay reasoning bằng công cụ và review/CI tự động vẫn cần nghiệm thu riêng trước khi bật. Pilot bàn giao chưa chứng minh thực tế duy trì roadmap qua nhiều feature dài hạn. Đánh giá tiếp trong 10 task đầu và theo dõi chi phí bàn giao riêng.

### Bằng chứng thử nghiệm lưu cục bộ

- `desktop-w04/single-docq/comparison.json` và `run.json` — đo pilot một phiên.
- `handoff-h01-h10-307252/audit.json` và `measurements.json` — H01–H10.
- `handoff-h01-h10-307252/H04-H10-repaired-checkpoint.json` — snapshot sau bổ sung.
- `handoff-h01-h10-307252/H04-H10-retest/dynamic-result.json` — phục hồi qua App Server.
- `handoff-h01-h10-307252/H04-H10-retest/mxc-response.txt`, `mxc-events.jsonl`, `mxc-timing.json`, `mxc-quota-before.json`, `mxc-quota-after.json` — tuyến CLI sau MXC.


## 6. Phạm vi ban hành và thứ tự tích hợp

1. **PR quản trị** cập nhật CODEX, Agent Operating Protocol, PM Playbook, hợp đồng và skill liên quan. Đồng bộ quyền ghi, số reviewer, xử lý rủi ro, điểm dừng, ma trận model, nguồn ngữ cảnh liên phiên và quy tắc checksum/định danh. Skill cá nhân được quản lý riêng với tài liệu trong repo.
2. **PR tự động hóa** đóng gói bộ điều phối, xác thực biên nhận, chống trùng bền vững, kiểm tra đúng UUID và reasoning, timeout, khôi phục sau sự cố, đo usage và kiểm thử tình huống lỗi. Bổ sung kiểm tra định danh bắt buộc theo hợp đồng, checkpoint nhiều tầng, khả năng khám phá từ phiên mới, probe runtime, và đo riêng việc bàn giao. Chỉ bật đường giao việc và tự đánh thức OpenCode sau khi phần Automation được nghiệm thu riêng và chứng nhận trên đúng SHA của main.
3. **Sau 10 nhiệm vụ** đối chiếu số liệu theo nhóm rủi ro, điều chỉnh ngưỡng và xem xét riêng khả năng tự đánh thức cho reviewer hoặc CI.

### Tài liệu đối chiếu

- [CODEX trước V4.1 tại `209e39b`](https://github.com/Reguluspt/valora-engineering/blob/209e39b5d7a72f2b13022a056e234c4b85868131/CODEX.md#101-responsibilities)
- [Agent Operating Protocol](https://github.com/Reguluspt/valora-engineering/blob/209e39b5d7a72f2b13022a056e234c4b85868131/docs/plan/VALORA_AGENT_OPERATING_PROTOCOL_V2.md)
- [Bộ phân loại CI Light](https://github.com/Reguluspt/valora-engineering/blob/209e39b5d7a72f2b13022a056e234c4b85868131/.github/scripts/ci-light/scope.py)
- [GOV-01 về theo dõi CI và review](https://github.com/Reguluspt/valora-engineering/issues/252#issuecomment-7431064848)


- [Hướng dẫn sandbox Windows và MXC](https://learn.chatgpt.com/docs/windows/windows-sandbox)

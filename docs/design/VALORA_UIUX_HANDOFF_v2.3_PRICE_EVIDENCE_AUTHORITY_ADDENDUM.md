# VALORA UI/UX Handoff v2.3 — Price & Evidence Authority Addendum

**Trạng thái:** `DESIGN AUTHORITY ADDENDUM`
**Phạm vi:** Nguồn giá & Chứng cứ → NCCQ → Kết quả thẩm định giá
**Nguyên tắc supersession:** Addendum này ưu tiên áp dụng nếu mâu thuẫn với mô tả cũ trong master handoff hoặc iteration trước.

> **2026-09-21 parent-surface amendment:** Current parent product surface is provider-neutral `Không gian tài liệu / Bộ tài liệu hồ sơ`. Microsoft 365/Word/OneDrive/SharePoint remain integration/editing surfaces only. Current product visual authority is Microsoft Fluent 2 light.
## A. Thứ tự ưu tiên nguồn giá & chứng cứ

Thứ tự nghiệp vụ được khóa:

1. **Giá khảo sát từ Internet**.
2. **Thuyết minh đơn giá**.
3. **Giá trong phần Kết quả thẩm định giá của hồ sơ cũ**.

`Tổng hợp căn cứ` chỉ là bề mặt tổng hợp, không phải loại căn cứ thứ tư.

`Kho tri thức` là cơ chế hỗ trợ tìm/gợi ý candidate và thông tin tham chiếu; không phải một nguồn giá ưu tiên độc lập ngang hàng với ba nguồn trên.

Người dùng là người quyết định `Đơn giá hiện hành` và `Đơn giá` trong Kết quả thẩm định giá. AI/Kho tri thức/rule engine/nguồn ngoài không tự ghi đè quyết định giá.

## B. Hồ sơ cũ / Giá lịch sử

Trong phạm vi xác định giá thẩm định, giá hồ sơ cũ được hiểu là **giá trong phần Kết quả thẩm định giá của hồ sơ cũ**, không phải mặc định là giá của các nhà cung cấp trong báo giá cũ.

Hồ sơ cũ vẫn là first-class evidence và phải giữ lineage tối thiểu tới:

```text
Tài sản hiện tại
→ Hồ sơ cũ
→ Tài sản cũ
→ Thời điểm thẩm định
→ Giá trong phần Kết quả
→ Tài liệu nguồn
```

Việc dùng hồ sơ cũ làm căn cứ không tự copy giá cũ thành `Đơn giá hiện hành`.

### D03-R1 — tái sử dụng nguồn giá tham khảo v2

Theo [D03-R1 đã được PO phê duyệt](https://github.com/Reguluspt/valora-engineering/issues/252#issuecomment-7240299141), mỗi lần thẩm định, người dùng tự đánh giá và quyết định giữ đúng nguồn cũ, chọn nguồn khác đã có hoặc ghi nhận nguồn mới. Có thể giữ nguồn và đổi đơn giá TĐG, hoặc đổi nguồn mà giữ đơn giá TĐG. Dùng ngay bước tra cứu và chọn nguồn hiện có. Nguồn giữ nguyên được liên kết với hồ sơ mới theo đúng phạm vi, với phiên bản và chứng cứ đủ điều kiện. Giữ dữ liệu gốc, nguồn gốc, ngày ghi nhận, ngày áp dụng thực tế, phần chứng cứ được dùng và lịch sử. Ba nguồn độc lập ở §A giữ nguyên thứ tự. Giá NCC không dùng làm căn cứ xác định giá thẩm định.

Giá thị trường quan sát ở thời điểm mới là một bản ghi riêng. Đính chính dữ liệu đã ghi sai tạo revision có liên kết với bản trước. Thu hồi nhắm đúng revision. Việc chọn lại nguồn cho hồ sơ khác chỉ tạo quyết định sử dụng trong hồ sơ đó. Quan sát mới không làm mất hiệu lực của hồ sơ trước đã dùng chứng cứ còn nguyên vẹn. Đính chính, thu hồi hoặc lỗi chứng cứ thật chỉ làm thay đổi trạng thái của các chứng cứ và xác nhận đang phụ thuộc vào chúng. Kết quả hồ sơ đã hoàn thành giữ nguyên.

V2 không yêu cầu `review_due_at` với nguồn tham khảo, không tự đặt mốc 30/90/365 ngày hay ngày thay thế và không tự loại nguồn chỉ vì đã cũ. Không thêm nút gia hạn, xác nhận hiệu lực định kỳ, bảng theo dõi hết hạn hoặc cấp phê duyệt. Hiển thị đúng giá lịch sử, ngày và điều kiện thực tế của nguồn. Điều kiện còn hiệu lực của báo giá NCC thực tế, phiên bảo mật và lưu giữ chứng cứ theo hợp đồng sở hữu tương ứng. Quy tắc hiện hành của v1 tiếp tục áp dụng cho v1.

Dùng trạng thái và quyền từng thao tác do server trả về. Giữ bản nháp khi cần khôi phục, hiển thị lý do và dùng biên nhận khi chưa biết kết quả lệnh. Giữ một lần xác nhận công việc nguồn giá và đơn giá TĐG trước NCCQ, rồi một lần xác nhận hoàn thành hồ sơ tại APPRAISAL_RESULT. Xem [RT-A Physical Contract R1](../plan/VALORA_252_RT_A_PHYSICAL_CONTRACT_R1.md#3-d03-r1-source-selection-and-currentness) cho thiết kế v2 và phạm vi áp dụng.

> **NCCQ Iteration 7 — 2026-11-28.** Theo [quyết định PO #252](https://github.com/Reguluspt/valora-engineering/issues/252#issuecomment-7232992154), §§C–G dưới đây lưu các quy tắc trước Iteration 7. Thiết kế đích chỉ dùng giá NCC cho thủ tục và Bảng 2, một bảng mỗi nhóm với đúng ba slot và revision thật đã xác nhận. Giá NCC không thuộc nguồn/chứng cứ thẩm định và không dùng làm ngưỡng, cảnh báo hoặc căn cứ chỉnh đơn giá TĐG. §§A–B tiếp tục chi phối nguồn độc lập và giá Kết quả thẩm định của hồ sơ cũ. Xác nhận công việc nguồn và đơn giá TĐG trước NCCQ, còn `Chấp nhận làm cơ sở` thuộc [xác nhận hoàn thành hồ sơ theo #222](https://github.com/Reguluspt/valora-engineering/issues/222#issuecomment-6527664352). Giữ routing và các hold hiện hành khi vị trí chốt hồ sơ và checkpoint lựa chọn còn mở. Xem [Workflow v2](VALORA_NCCQ_WORKFLOW_CONTRACT_V2.md).

## C. Vai trò của giá nhà cung cấp

Giá của các nhà cung cấp, bao gồm giá NCC lịch sử và giá NCC đã xác nhận trong báo giá hiện tại, **không phải nguồn chính để xác định Đơn giá thẩm định cuối cùng**.

Giá NCC phục vụ hai mục đích chính:

1. **Tạo/tái tạo báo giá NCC** trong NCCQ.
2. **Đối chiếu tính phù hợp của Đơn giá Kết quả định giá**.

NCCQ tiếp tục giữ semantic riêng:

- `Giá lịch sử`;
- `Giá đề nghị — chờ NCC xác nhận`;
- `Đơn giá NCC đã xác nhận`.

Các mức giá NCC không tự thay `Đơn giá hiện hành`.

## D. Rule kiểm tra Kết quả thẩm định giá

> **Phạm vi lịch sử.** So sánh mức giá NCC với đơn giá Kết quả bên dưới đã được thay thế trong thiết kế đích. Xem [NCCQ Workflow v2](VALORA_NCCQ_WORKFLOW_CONTRACT_V2.md#5-coverage-and-report).

Rule nghiệp vụ được khóa:

```text
Đơn giá Kết quả định giá <= Đơn giá trong báo giá NCC dùng để đối chiếu
→ Phù hợp
```

Nếu Đơn giá Kết quả định giá **không cao hơn** đơn giá trong các báo giá NCC thuộc tập đối chiếu áp dụng cho dòng tài sản đó thì được coi là phù hợp theo rule/tiêu chuẩn thẩm định giá đang áp dụng trong VALORA.

Nếu:

```text
Đơn giá Kết quả định giá > Đơn giá báo giá NCC thuộc tập đối chiếu bắt buộc
```

UI phải hiển thị validation phù hợp tại nơi phát sinh. Hệ thống **không tự sửa giá**.

Mức severity cụ thể (`Blocking` hay `Warning`) và cách xác định chính xác tập báo giá bắt buộc dùng để đối chiếu cần được đặc tả tại dependency triển khai; không tự suy diễn ngoài authority đã khóa.

## E. Semantic của CTA Chọn nhà cung cấp đã xác nhận giá

`Chọn nhà cung cấp đã xác nhận giá` **không có nghĩa** là lấy giá NCC làm Đơn giá thẩm định cuối cùng.

Selection giữ lineage:

```text
NCC
→ Báo giá
→ Dòng thiết bị
→ Đơn giá NCC đã xác nhận
→ File ký/đóng dấu
```

Selection này cung cấp lớp báo giá/evidence NCC cho bước Kết quả thẩm định giá và rule đối chiếu giá.

## F. Routing giữ nguyên

```text
Nguồn giá & Chứng cứ
→ Tạo & quản lý báo giá NCC
→ Hoàn tất từng báo giá NCC
→ Chọn nhà cung cấp đã xác nhận giá
→ Kết quả thẩm định giá
→ Không gian tài liệu / Bộ tài liệu hồ sơ
```

Không có màn NCCQ aggregate trung gian.

## G. Quan hệ với 03 bảng Kết quả thẩm định giá

### Bảng 1 — Đặc điểm kinh tế - kỹ thuật

Không thay đổi authority immutable layout.

### Bảng 2 — Tổng hợp giá nhà cung cấp

03 cột NCC là dữ liệu báo giá phục vụ đối chiếu/evidence. Không có cột Thành tiền NCC.

### Bảng 3 — Kết quả thẩm định giá

`Đơn giá` là quyết định nghiệp vụ cuối của người dùng dựa trên nguồn giá/chứng cứ ưu tiên và phải thỏa rule đối chiếu NCC nêu tại §D.

Ba bảng vẫn là biểu mẫu công ty có layout bất biến.

## H. Superseded semantics

Các mô tả cũ bị supersede nếu hiểu rằng:

- ba nhóm `Nguồn Internet / Hồ sơ cũ / Thuyết minh` là ngang hàng không có thứ tự ưu tiên;
- giá NCC lịch sử là nguồn chính để xác định đơn giá thẩm định;
- chọn NCC đã xác nhận giá đồng nghĩa lấy giá NCC làm giá thẩm định;
- giá NCC có thể tự ghi đè `Đơn giá hiện hành`;
- giá trong hồ sơ cũ dùng làm căn cứ mặc định là giá NCC thay vì giá ở phần Kết quả thẩm định giá của hồ sơ cũ.

## I. Guardrail

- Human decision remains authoritative.
- Mọi thay đổi `Đơn giá hiện hành` có history/lineage/audit.
- Giá NCC và giá thẩm định là hai semantic khác nhau.
- Không đưa dữ liệu khách hàng/NCC/hồ sơ thật vào public repository.
- Addendum này là authority nghiệp vụ; không suy diễn rằng product code đã implement.
import { useState } from "react";
import { Badge, Button, Card, CardHeader, Spinner, Tab, TabList, ToggleButton } from "@fluentui/react-components";
import { MessageBar } from "../../ui/MessageBar";
import { NccqGrid } from "./NccqGrid";
import { useNccqPreparation, type NccqTransport } from "./useNccqPreparation";
import { SupplierConfirmation } from "./SupplierConfirmation";
import type { SupplierSheet, SupplierTransport } from "./useSupplierConfirmation";
import "./nccq.css";

const holdReasons: Record<string, string> = {
  nccq_price_work_handoff_required: "Phần nguồn giá cần được xác nhận cùng lựa chọn lịch sử trước khi lập giá đề xuất.",
  nccq_group_currentness_required: "Hãy kiểm tra nhóm tài sản và ba nhà cung cấp đã chọn.",
  supplier_group_current_price_work_required: "Phần nguồn giá hiện chưa có xác nhận còn hiệu lực.",
  nccq_admission_required: "Hồ sơ chưa đủ điều kiện mở màn hình chuẩn bị báo giá.",
};

export function NccqPreparation({ scope, api, confirmations }: { scope: string; api: NccqTransport; confirmations?: Record<string, { sheet: SupplierSheet; api: SupplierTransport }> }) {
  const control = useNccqPreparation(scope, api);
  const [groupId, setGroupId] = useState<string>();
  const [modeByGroup, setModeByGroup] = useState<Record<string, "auto" | "manual">>({});
  const view = control.projection;
  const group = view?.groups.find(item => item.id === groupId) ?? view?.groups[0];
  const mode = group ? modeByGroup[group.id] ?? "auto" : "auto";
  const buffer = group ? control.buffer(group) : undefined;
  const edits = Object.values(buffer?.edits ?? {});
  const stale = edits.length > 0 && (buffer?.base !== control.base || buffer?.requiresReconcile);
  const disabled = !!control.pending || control.loading || control.busy || !!stale || control.conflict || !view?.token || !view.writable;
  const commandDisabled = disabled || edits.length > 0;

  return <section className="nccq-preparation" aria-busy={control.loading || control.busy} aria-label="Chuẩn bị báo giá nhà cung cấp">
    <header className="nccq-header">
      <div><h2>Chuẩn bị báo giá nhà cung cấp</h2>{view && <p>Bao phủ báo giá thực tế <strong>{view.actual_coverage}</strong></p>}</div>
      <Button disabled={control.loading || control.busy} onClick={() => void control.reload()}>Tải lại</Button>
    </header>
    {control.loading && <Spinner size="small" label="Đang kiểm tra dữ liệu hồ sơ" />}
    {control.notice && <MessageBar title="Trạng thái bản nháp" message={control.notice} tone={control.conflict ? "conflict" : "info"} />}
    {control.pending && <div className="nccq-actions">
      <MessageBar title="Đang giữ yêu cầu gốc" message="Kiểm tra biên nhận trước khi gửi lại." tone="warning" />
      <Button disabled={control.busy} onClick={() => void control.lookup()}>Kiểm tra biên nhận</Button>
      {control.retryAllowed && <Button disabled={control.busy} onClick={() => void control.retry()}>Gửi lại yêu cầu gốc</Button>}
    </div>}
    {view?.reason && <MessageBar title="Đang chờ điều kiện chuẩn bị" tone="warning"
      message={holdReasons[view.reason] ?? "Hãy kiểm tra lại nguồn giá và quyền thao tác trên hồ sơ."} />}
    {view?.token && !view.writable && <MessageBar title="Chế độ chỉ đọc" message="Tài khoản hiện tại chỉ có quyền xem giá đề xuất." />}
    {group && view && <>
      <TabList selectedValue={group.id} aria-label="Nhóm tài sản" onTabSelect={(_, data) => setGroupId(String(data.value))}>
        {view.groups.map(item => <Tab key={item.id} value={item.id} id={`nccq-tab-${item.id}`} aria-controls={`nccq-panel-${item.id}`}>
          {item.name} · {item.lines.length} dòng
        </Tab>)}
      </TabList>
      <section className="nccq-panel" role="tabpanel" id={`nccq-panel-${group.id}`} aria-labelledby={`nccq-tab-${group.id}`}>
        <div className="nccq-section-heading">
          <h3>Thông tin nhà cung cấp</h3>
          <Badge appearance="outline" color={view.readiness === "PREPARATION_READY" ? "success" : "warning"}>
            {view.readiness === "PREPARATION_READY" ? "Đủ điều kiện chuẩn bị" : "Đang chuẩn bị"}
          </Badge>
        </div>
        <div className="nccq-issuers">
          {group.slots.map(slot => <Card key={slot.id} size="small"><CardHeader header={<strong>{slot.name}</strong>}
            description="Nhà cung cấp của nhóm" />
            {confirmations?.[slot.id] && <SupplierConfirmation key={confirmations[slot.id].sheet.scope.join("/")}
              {...confirmations[slot.id]} />}
          </Card>)}
        </div>
        {group.slots.some(slot => !slot.display_name) && <MessageBar title="Thiếu tên ngắn nhà cung cấp"
          message="Tiêu đề cột tương ứng được để trống. Xem tên pháp lý trên thẻ nhà cung cấp theo cùng thứ tự." tone="warning" />}
        <div className="nccq-section-heading">
          <h3>Bảng tổng hợp giá đề xuất</h3>
          <div className="nccq-actions" role="group" aria-label="Chế độ nhập giá">
            <ToggleButton checked={mode === "auto"} onClick={() => setModeByGroup(previous => ({ ...previous, [group.id]: "auto" }))}>Tự động</ToggleButton>
            <ToggleButton checked={mode === "manual"} onClick={() => setModeByGroup(previous => ({ ...previous, [group.id]: "manual" }))}>Thủ công</ToggleButton>
          </div>
        </div>
        <NccqGrid key={group.id} group={group} disabled={disabled} fillDisabled={commandDisabled} automatic={mode === "auto"}
          edits={buffer?.edits ?? {}} undoAvailable={!!buffer?.undo.length} redoAvailable={!!buffer?.redo.length}
          onEdit={next => control.amend(group, next)} onUndo={() => control.history(group, "undo")}
          onRedo={() => control.history(group, "redo")}
          onFill={(targets, anchors) => { if (!commandDisabled) void control.submit({ operation: "fill", group_id: group.id, targets, anchors }); }} />
        <div className="nccq-actions nccq-save">
          <Button appearance="primary" disabled={disabled || !edits.length}
            onClick={() => void control.submit({ operation: "patch", group_id: group.id, edits })}>Lưu giá đề xuất</Button>
          <Button disabled={commandDisabled} onClick={() => void control.submit({ operation: "refresh" })}>Làm mới giá đề xuất</Button>
          {(stale || control.conflict) && edits.length > 0 && <Button disabled={control.loading || !!control.pending || control.needsReload || !view.writable} onClick={() => control.reconcile(group)}>Đối chiếu bản nháp</Button>}
          {edits.length > 0 && <Button disabled={!!control.pending} onClick={() => control.discard(group)}>Bỏ bản nháp nhóm</Button>}
        </div>
      </section>
    </>}
  </section>;
}

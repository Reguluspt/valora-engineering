import { Button, Input } from "@fluentui/react-components";
import { displayVnd } from "./b07Prices";
import { SupplierReferences } from "./SupplierReferences";
import { useSupplierConfirmation, type SupplierSheet, type SupplierTransport } from "./useSupplierConfirmation";

export function SupplierConfirmation({ sheet, api }: { sheet: SupplierSheet; api: SupplierTransport }) {
  const state = useSupplierConfirmation(sheet, api);
  const disabled = !sheet.writable || state.busy || !!state.receipt;
  return <section className="nccq-panel nccq-confirm" aria-label={sheet.name} aria-busy={state.busy}>
    <h2>{sheet.name}</h2>
    <p>Sửa các giá nhà cung cấp yêu cầu thay đổi. Xác nhận một lần cho cả bảng.</p>
    <div className="nccq-confirm-grid"><table><thead><tr><th>Vật tư</th><th>Đơn giá (VND)</th><th>Giá sẽ lưu</th></tr></thead>
      <tbody>{sheet.lines.map((line, i) => <tr key={line.id}>
        <th scope="row">{i + 1}. {line.name}</th>
        <td><Input aria-label={`Giá dòng ${i + 1}`} data-line={line.id} disabled={disabled || !!state.pending}
          aria-invalid={!state.prices[line.id]} inputMode="decimal" value={state.changes[line.id] ?? line.price}
          onChange={(_, data) => state.edit(line.id, data.value)} /></td>
        <td>{state.prices[line.id] ? displayVnd(state.prices[line.id]) : "Kiểm tra đơn giá"}</td>
      </tr>)}</tbody>
    </table></div>
    {state.notice && <p role="alert">{state.notice}</p>}
    {state.receipt ? <p role="status" data-receipt={state.receipt.receipt_id}>
      {state.receipt.withdrawn ? "Đã rút xác nhận" : `Đã xác nhận ${state.receipt.line_count} dòng`}
    </p> : <Button appearance="primary" disabled={disabled || !state.valid} onClick={() => void state.submit()}>
      {state.pending ? "Kiểm tra và thử lại" : "NCC đã xác nhận giá"}
    </Button>}
    <SupplierReferences api={api} lines={sheet.lines} />
  </section>;
}

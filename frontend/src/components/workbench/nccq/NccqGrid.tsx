import { useRef, useState, type ClipboardEvent, type KeyboardEvent } from "react";
import { Button, Input, Table, TableBody, TableCell, TableHeader, TableHeaderCell, TableRow } from "@fluentui/react-components";
import { MessageBar } from "../../ui/MessageBar";
import { mapPaste, parseTsv, parseVnd, parseWordTable } from "./nccqClipboard";
import { cellKey, type CellEdit, type CellKey, type NccqGroup } from "./useNccqPreparation";

const stateLabel = {
  EMPTY: "Trống", CLEARED: "Đã xóa", AUTO: "Tự động", HISTORY: "Lịch sử",
  MANUAL: "Thủ công", STALE: "Cần kiểm tra lại",
};

interface Point { row: number; column: number }
interface Props {
  group: NccqGroup;
  edits: Record<string, CellEdit>;
  disabled: boolean;
  fillDisabled?: boolean;
  automatic: boolean;
  undoAvailable: boolean;
  redoAvailable: boolean;
  onEdit: (edits: CellEdit[]) => void;
  onFill: (cells: CellKey[], anchors: { line_id: string; slot_id: string }[]) => void;
  onUndo: () => void;
  onRedo: () => void;
}

export function NccqGrid({ group, edits, disabled, fillDisabled = disabled, automatic, undoAvailable, redoAvailable,
  onEdit, onFill, onUndo, onRedo }: Props) {
  const [anchor, setAnchor] = useState<Point>({ row: 0, column: 0 });
  const [lead, setLead] = useState<Point>(anchor);
  const [editing, setEditing] = useState<{ point: Point; text: string }>();
  const endingEdit = useRef(false);
  const [notice, setNotice] = useState("");
  const nodes = useRef(new Map<string, HTMLElement>());
  const dialogInput = useRef<HTMLTextAreaElement>(null);
  const [pasteOpen, setPasteOpen] = useState(false);
  const [pasteText, setPasteText] = useState("");

  const rows = group.lines.map(line => group.slots.map(slot => {
    const cell = line.cells.find(candidate => candidate.slot_id === slot.id);
    if (cell === undefined) return null;
    const key: CellKey = { group_id: group.id, line_id: line.id, slot_id: slot.id, expected_cell_sha256: cell.sha256 };
    const local = edits[cellKey(key)];
    return { key, cell, value: local ? (local.action === "set" ? local.amount_vnd : null) : cell.amount_vnd,
      source: local ? (local.action === "set" ? "Chưa lưu" : "Chờ xóa") : stateLabel[cell.state] };
  }));
  const limits = { top: Math.min(anchor.row, lead.row), bottom: Math.max(anchor.row, lead.row),
    left: Math.min(anchor.column, lead.column), right: Math.max(anchor.column, lead.column) };
  const selection = rows.slice(limits.top, limits.bottom + 1).map(row => row.slice(limits.left, limits.right + 1));
  const selected = (point: Point) => point.row >= limits.top && point.row <= limits.bottom && point.column >= limits.left && point.column <= limits.right;

  function focus(point: Point, extend = false) {
    const next = { row: Math.max(0, Math.min(rows.length - 1, point.row)),
      column: Math.max(0, Math.min(group.slots.length - 1, point.column)) };
    if (!extend) setAnchor(next);
    setLead(next);
    nodes.current.get(`${next.row}:${next.column}`)?.focus();
  }

  function tabPosition(point: Point, reverse: boolean): Point | undefined {
    const width = group.slots.length;
    const position = point.row * width + point.column + (reverse ? -1 : 1);
    if (position < 0 || position >= rows.length * width) return;
    return { row: Math.floor(position / width), column: position % width };
  }

  function paste(text: string, html = "") {
    try {
      const rectangle = html ? parseWordTable(html) : parseTsv(text);
      const changes = mapPaste(rectangle, rows, limits.top, limits.left, cell => cell !== null && !disabled);
      onEdit(changes.flatMap(({ cell, amount }) => cell ? [{ ...cell.key, action: "set", amount_vnd: amount }] : []));
      setNotice(changes.length ? `Đã nhập ${changes.length} ô vào bản nháp.` : "Vùng dán không có giá trị.");
      return true;
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Không đọc được vùng dán.");
      return false;
    }
  }

  function pasteEvent(event: ClipboardEvent) {
    if (disabled || editing) return;
    const cell = event.target instanceof Element ? event.target.closest("[data-slot-id][data-row-id]") : null;
    if (!cell || cell.getAttribute("aria-readonly") === "true") return;
    event.preventDefault();
    const plain = event.clipboardData.getData("text/plain");
    const html = event.clipboardData.getData("text/html");
    // Both formats may be supplied. The table representation exposes merged cells and other invalid structure.
    paste(plain, html);
  }

  function copyText() {
    return selection.map(row => row.map(item => item?.value || "").join("\t")).join("\n");
  }

  function copyEvent(event: ClipboardEvent) {
    if (editing) return;
    event.preventDefault();
    event.clipboardData.setData("text/plain", copyText());
    setNotice("Đã sao chép vùng chọn.");
  }

  function clear() {
    if (disabled || selection.some(row => row.some(cell => cell === null))) return;
    onEdit(selection.flatMap(row => row.flatMap(cell => cell ? [{ ...cell.key, action: "clear" }] : [])));
  }

  function beginEdit(point: Point, text?: string) {
    const item = rows[point.row]?.[point.column];
    if (!disabled && item) {
      endingEdit.current = false;
      setEditing({ point, text: text ?? item.value ?? "" });
    }
  }

  function finishEdit(move?: Point) {
    if (!editing || endingEdit.current || disabled) return;
    const { point, text } = editing;
    const item = rows[point.row]?.[point.column];
    if (!item) return;
    try {
      const price = parseVnd(text);
      endingEdit.current = true;
      if (price !== item.value) onEdit([price === null ? { ...item.key, action: "clear" }
        : { ...item.key, action: "set", amount_vnd: price }]);
      setEditing(undefined);
      if (move) focus(move);
    } catch (error) { setNotice(error instanceof Error ? error.message : "Giá không hợp lệ."); }
  }

  function keyboard(event: KeyboardEvent, point: Point) {
    if (editing) return;
    const shift = event.shiftKey;
    const shortcut = event.ctrlKey || event.metaKey;
    if (event.key === "Tab") {
      const next = tabPosition(point, shift);
      if (next) { event.preventDefault(); focus(next); }
      return;
    }
    const movement: Record<string, Point> = {
      ArrowUp: { ...point, row: point.row - 1 }, ArrowDown: { ...point, row: point.row + 1 },
      ArrowLeft: { ...point, column: point.column - 1 }, ArrowRight: { ...point, column: point.column + 1 },
      Home: { row: shortcut ? 0 : point.row, column: 0 },
      End: { row: shortcut ? rows.length - 1 : point.row, column: group.slots.length - 1 },
    };
    if (movement[event.key]) {
      event.preventDefault();
      focus(movement[event.key], shift);
    } else if (shortcut && ["z", "y"].includes(event.key.toLowerCase()) && !disabled) {
      event.preventDefault();
      if (event.key.toLowerCase() === "y" || shift) onRedo();
      else onUndo();
    } else if (!disabled && (event.key === "Enter" || event.key === "F2")) {
      event.preventDefault();
      beginEdit(point);
    } else if (!disabled && (event.key === "Delete" || event.key === "Backspace")) {
      event.preventDefault();
      clear();
    } else if (!disabled && !shortcut && /^[0-9]$/.test(event.key)) {
      event.preventDefault();
      beginEdit(point, event.key);
    }
  }

  const fillable = rows.flatMap(row => row.flatMap(item => item?.cell.fillable && item.cell.state === "EMPTY" ? [item.key] : []));
  const selectedCleared = selection.flatMap(row => row.flatMap(item => item?.cell.fillable && item.cell.state === "CLEARED" ? [item.key] : []));
  function fillAnchor() {
    const item = rows[lead.row]?.[lead.column];
    if (item && fillable.some(cell => cell.line_id === item.key.line_id)) {
      onFill(fillable, [{ line_id: item.key.line_id, slot_id: item.key.slot_id }]);
    }
  }

  return <div className="nccq-grid">
    <div className="nccq-actions" role="group" aria-label="Công cụ bảng đề xuất">
      {automatic && <>
        <Button disabled={fillDisabled || !fillable.length} appearance="primary" onClick={() => onFill(fillable, [])}>Tự điền ô trống</Button>
        <Button disabled={fillDisabled || !rows[lead.row]?.[lead.column] || !fillable.some(cell => cell.line_id === rows[lead.row][lead.column]?.key.line_id)}
          onClick={fillAnchor}>Chọn NCC làm mốc dòng</Button>
        {selectedCleared.length > 0 && <Button disabled={fillDisabled} onClick={() => onFill(selectedCleared, [])}>Điền lại ô đã xóa</Button>}
      </>}
      <Button disabled={disabled} onClick={() => { setPasteOpen(true); queueMicrotask(() => dialogInput.current?.focus()); }}>Dán dữ liệu</Button>
      <Button onClick={() => void navigator.clipboard.writeText(copyText()).then(() => setNotice("Đã sao chép vùng chọn."), () => setNotice("Hãy sao chép bằng Ctrl+C."))}>Sao chép</Button>
      <Button disabled={disabled} onClick={clear}>Xóa vùng</Button>
      <Button disabled={disabled || !undoAvailable} onClick={onUndo}>Hoàn tác</Button>
      <Button disabled={disabled || !redoAvailable} onClick={onRedo}>Làm lại</Button>
    </div>
    {pasteOpen && <div className="nccq-paste">
      <label htmlFor="nccq-paste-text">Dán dữ liệu vào vùng đã chọn</label>
      <textarea id="nccq-paste-text" ref={dialogInput} value={pasteText} onChange={event => setPasteText(event.target.value)}
        onPaste={event => {
          if (!event.clipboardData.getData("text/html")) return;
          event.preventDefault();
          if (paste(event.clipboardData.getData("text/plain"), event.clipboardData.getData("text/html"))) {
            setPasteOpen(false); setPasteText(""); focus(lead);
          }
        }} />
      <div className="nccq-actions">
        <Button disabled={disabled} onClick={() => { if (paste(pasteText)) { setPasteOpen(false); setPasteText(""); focus(lead); } }}>Áp dụng</Button>
        <Button onClick={() => { setPasteOpen(false); setPasteText(""); focus(lead); }}>Đóng</Button>
      </div>
    </div>}
    <div className="nccq-scroll" onPaste={pasteEvent} onCopy={copyEvent}>
      <Table size="small" aria-label="Bảng giá đề xuất nhà cung cấp" role="grid" aria-multiselectable>
        <TableHeader><TableRow>
          <TableHeaderCell>STT</TableHeaderCell><TableHeaderCell>Tài sản</TableHeaderCell>
          <TableHeaderCell>Thông số</TableHeaderCell><TableHeaderCell>ĐVT</TableHeaderCell>
          <TableHeaderCell>Số lượng</TableHeaderCell><TableHeaderCell>Đơn giá TĐG</TableHeaderCell>
          {group.slots.map(slot => <TableHeaderCell key={slot.id} className="nccq-issuer-heading" title={slot.name}
            aria-label={slot.display_name || `${slot.name} (chưa có tên ngắn)`}>{slot.display_name}</TableHeaderCell>)}
        </TableRow></TableHeader>
        <TableBody>{group.lines.map((line, row) => <TableRow key={line.id}>
          {[row + 1, line.name, line.specification, line.unit, line.quantity, line.working_price].map((value, index) =>
            <TableCell key={index} aria-readonly="true">{value}</TableCell>)}
          {rows[row].map((item, column) => {
            const point = { row, column };
            const active = editing?.point.row === row && editing.point.column === column;
            const label = `${line.name}, ${group.slots[column].name}`;
            return <TableCell key={group.slots[column].id} role="gridcell" className="nccq-price"
              ref={node => { if (node) nodes.current.set(`${row}:${column}`, node); else nodes.current.delete(`${row}:${column}`); }}
              tabIndex={lead.row === row && lead.column === column && !active ? 0 : -1}
              aria-label={label} aria-readonly={disabled || item === null} aria-selected={selected(point)}
              data-row-id={line.id} data-slot-id={group.slots[column].id} onClick={event => { if (!editing) focus(point, event.shiftKey); }}
              onDoubleClick={() => beginEdit(point)} onKeyDown={event => keyboard(event, point)}>
              {active && editing ? <Input autoFocus inputMode="decimal" aria-label={`Sửa giá ${label}`} value={editing.text}
                onChange={(_, data) => setEditing({ point, text: data.value })}
                onBlur={() => finishEdit()} onKeyDown={event => {
                  if (event.key === "Escape") {
                    event.preventDefault();
                    endingEdit.current = true;
                    setEditing(undefined);
                    focus(point);
                  }
                  if (event.key === "Enter") { event.preventDefault(); finishEdit({ row: row + 1, column }); }
                  if (event.key === "Tab") {
                    const next = tabPosition(point, event.shiftKey);
                    if (next) { event.preventDefault(); finishEdit(next); }
                  }
                }} /> : <><span className="nccq-amount">{item?.value ?? "—"}</span><small>{item?.source ?? "Không khả dụng"}</small></>}
            </TableCell>;
          })}
        </TableRow>)}</TableBody>
      </Table>
    </div>
    <div className="nccq-grid-foot"><span>Vùng chọn {limits.bottom - limits.top + 1} dòng × {limits.right - limits.left + 1} cột</span>
      <span>ĐVT đồng · Đơn giá TĐG chỉ đọc</span></div>
    {notice && <MessageBar title="Nhập giá đề xuất" message={notice} />}
  </div>;
}

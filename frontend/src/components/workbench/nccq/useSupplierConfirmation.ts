import { useRef, useState } from "react";
import { gridHash, integerVnd } from "./b07Prices";

export interface SupplierSheet {
  name: string;
  scope: string[];
  writable: boolean;
  fields: Record<string, unknown>;
  lines: { id: string; name: string; price: string }[];
}

export interface Receipt { receipt_id: string; line_count: number; withdrawn: boolean }
export type Reference = { reference_id: string; line_id: string; unit_price_vnd: string; unit: string; label: string };
export interface SupplierTransport {
  confirm: (body: Record<string, unknown>) => Promise<Receipt>;
  lookup: (id: string) => Promise<Receipt | null>;
  references: () => Promise<Reference[]>;
}

export function useSupplierConfirmation(sheet: SupplierSheet, api: SupplierTransport) {
  const [changes, change] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [receipt, setReceipt] = useState<Receipt>();
  const [pending, setPending] = useState<Record<string, unknown>>();
  const locked = useRef(false);
  const prices: Record<string, string> = {};
  for (const line of sheet.lines) {
    const value = integerVnd(changes[line.id] ?? line.price);
    if (value) prices[line.id] = value;
  }

  const valid = sheet.lines.length > 0 && Object.keys(prices).length === sheet.lines.length;
  async function submit() {
    if (locked.current || !valid || !sheet.writable || receipt) return;
    locked.current = true;
    setBusy(true);
    setNotice("");
    try {
      const body = pending ?? { ...sheet.fields, command_id: crypto.randomUUID(), acknowledged: true,
        expected_grid_sha256: await gridHash(sheet.scope, prices),
        edits: Object.keys(changes).map(line_id => ({ line_id, unit_price_vnd: prices[line_id] })) };
      setPending(body);
      let prior: Receipt | null = null;
      if (pending) {
        try {
          prior = await api.lookup(String(body.command_id));
        } catch {
          // A rejected lookup says nothing about whether the original write committed.
          setNotice("Chưa tra được biên nhận. Kiểm tra quyền truy cập rồi thử lại.");
          return;
        }
      }
      const saved = prior ?? await api.confirm(body);
      setReceipt(saved);
      setPending(undefined);
    } catch (e) {
      if (e instanceof Error && e.name === "Rejected") {
        setPending(undefined);
        setNotice(e.message);
      } else setNotice("Chưa rõ kết quả lưu. Kiểm tra biên nhận trước khi gửi lại.");
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }
  return { busy, notice, receipt, pending, valid, prices, changes, submit,
    edit: (id: string, text: string) => change(current => ({ ...current, [id]: text })) };
}

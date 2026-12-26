import { useState } from "react";
import { Button } from "@fluentui/react-components";
import type { Reference, SupplierSheet, SupplierTransport } from "./useSupplierConfirmation";
import { displayVnd } from "./b07Prices";

export function SupplierReferences({ api, lines }: { api: SupplierTransport; lines: SupplierSheet["lines"] }) {
  const order = new Map(lines.map((line, i) => [line.id, { index: i, name: line.name }]));
  const [rows, setRows] = useState<Reference[]>();
  const [notice, setNotice] = useState("");
  async function refresh() {
    setRows(undefined);
    setNotice("Đang tra cứu…");
    try {
      const next = await api.references();
      if (next.some(row => !order.has(row.line_id))) throw new Error("Unknown reference line");
      setRows([...next].sort((a, b) => order.get(a.line_id)!.index - order.get(b.line_id)!.index));
      setNotice(next.length ? "" : "Chưa có giá phù hợp.");
    } catch { setNotice("Không thể tra cứu giá tham khảo."); }
  }
  return <section aria-label="Giá tham khảo">
    <Button onClick={() => void refresh()}>Tra cứu giá tham khảo</Button>
    <span role="status">{notice}</span>
    {rows?.map(row => <p key={row.reference_id + row.line_id} data-reference={row.line_id}>
      {order.get(row.line_id)!.index + 1}. {order.get(row.line_id)!.name} · {row.label} · <strong>{displayVnd(row.unit_price_vnd)} ₫</strong> / {row.unit}
    </p>)}
  </section>;
}

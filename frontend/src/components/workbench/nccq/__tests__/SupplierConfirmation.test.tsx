import { webcrypto } from "node:crypto";
import { act, create } from "react-test-renderer";
import { afterEach, expect, it, vi } from "vitest";
import { useSupplierConfirmation, type SupplierSheet } from "../useSupplierConfirmation";

afterEach(() => vi.unstubAllGlobals());

it("retains a single submission and checks its receipt after a lost response", async () => {
  vi.stubGlobal("crypto", webcrypto);
  const sheet: SupplierSheet = { name: "A", scope: ["org","project","group","slot","revision"],
    writable: true, fields: {}, lines: [{ id: "1", name: "A", price: "15" }, { id: "2", name: "B", price: "20" }] };
  const receipt = { receipt_id: "saved", withdrawn: false, line_count: 2 };
  const api = { confirm: vi.fn().mockRejectedValue(new Error()), lookup: vi.fn().mockResolvedValue(receipt),
    references: vi.fn() };
  let control!: ReturnType<typeof useSupplierConfirmation>;
  function Test() {
    control = useSupplierConfirmation(sheet, api);
    return null;
  }
  await act(async () => { create(<Test />); });
  await act(async () => control.edit("2", "15.500,5"));
  await act(async () => { await Promise.all([control.submit(), control.submit()]); });
  expect(api.confirm).toHaveBeenCalledTimes(1);
  expect(api.confirm.mock.calls[0][0].edits).toEqual([{ line_id: "2", unit_price_vnd: "15501" }]);
  await act(async () => control.submit());
  expect(api.lookup).toHaveBeenCalledWith(api.confirm.mock.calls[0][0].command_id);
  expect(api.confirm).toHaveBeenCalledTimes(1);
  expect(control.receipt).toEqual(receipt);
});

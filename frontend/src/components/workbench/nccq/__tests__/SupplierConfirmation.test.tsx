import { webcrypto } from "node:crypto";
import { NccqPreparation } from "../NccqPreparation";
import { SupplierConfirmation } from "../SupplierConfirmation";
import { act, create, type ReactTestRenderer } from "react-test-renderer";
import { afterEach, expect, it, vi } from "vitest";
import { useSupplierConfirmation, type SupplierSheet } from "../useSupplierConfirmation";

// Fluent tabs register DOM nodes on mount. This renderer has no DOM.
vi.mock("@fluentui/react-components", async importOriginal => ({
  ...await importOriginal<typeof import("@fluentui/react-components")>(),
  TabList: () => null,
}));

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

it.each([401, 403])("keeps the original submission after lookup returns %i", async status => {
  vi.stubGlobal("crypto", webcrypto);
  const sheet: SupplierSheet = { name: "A", scope: ["slot"], writable: true, fields: {},
    lines: [{ id: "1", name: "A", price: "15" }] };
  const receipt = { receipt_id: "saved", withdrawn: false, line_count: 1 };
  const api = {
    confirm: vi.fn().mockRejectedValueOnce(new Error("503")).mockResolvedValue(receipt),
    lookup: vi.fn().mockRejectedValueOnce(Object.assign(new Error(String(status)), { name: "Rejected" }))
      .mockResolvedValue(status === 401 ? receipt : null),
    references: vi.fn(),
  };
  let control!: ReturnType<typeof useSupplierConfirmation>;
  function Test() {
    control = useSupplierConfirmation(sheet, api);
    return null;
  }
  await act(async () => { create(<Test />); });
  await act(async () => control.edit("1", "20"));
  await act(async () => control.submit());
  const original = api.confirm.mock.calls[0][0];
  await act(async () => control.submit());
  expect(control.pending).toBe(original);
  expect(control.changes).toEqual({ "1": "20" });
  expect(control.notice).toContain("biên nhận");
  expect(api.confirm).toHaveBeenCalledTimes(1);
  await act(async () => control.submit());
  expect(api.lookup.mock.calls).toEqual([[original.command_id], [original.command_id]]);
  expect(api.confirm).toHaveBeenCalledTimes(status === 401 ? 1 : 2);
  if (status === 403) expect(api.confirm.mock.calls[1][0]).toBe(original);
  expect(control.receipt).toEqual(receipt);
  expect(control.pending).toBeUndefined();
});

it("keeps an edit with its supplier through a rejection and slot reorder", async () => {
  vi.stubGlobal("crypto", webcrypto);
  vi.stubGlobal("sessionStorage", { getItem: () => null, setItem: vi.fn() });
  const slots = ["A", "B", "C"].map(id => ({ id, issuer_id: id, name: id, display_name: id }));
  const confirmations = Object.fromEntries(slots.map(({ id }) => [id, {
    sheet: { name: id, scope: ["org", "project", "group", id, "revision"], writable: true,
      fields: { slot_id: id }, lines: [{ id: "same-line", name: "Item", price: "100" }] },
    api: { confirm: vi.fn().mockRejectedValue(Object.assign(new Error("Rejected edit"), { name: "Rejected" })),
      lookup: vi.fn(), references: vi.fn() },
  }]));
  const api = {
    load: async () => ({ readiness: "HOLD" as const, actual_coverage: 0, writable: true,
      groups: [{ id: "group", name: "Group", slots: [...slots], lines: [] }] }),
    execute: vi.fn(), receipt: vi.fn(),
  };
  let renderer!: ReactTestRenderer;
  await act(async () => {
    renderer = create(<NccqPreparation scope="test" api={api} confirmations={confirmations} />);
  });
  const card = (name: string) => renderer.root.findAllByType(SupplierConfirmation)
    .find(node => node.props.sheet.name === name)!;
  const input = (name: string) => card(name).findByType("input");
  await act(async () => input("B").props.onChange({ target: { value: "15.500,5" } }));
  await act(async () => card("B").findAllByType("button")[0].props.onClick({}));
  await vi.waitFor(() => expect(confirmations.B.api.confirm).toHaveBeenCalledTimes(1));
  expect(card("B").findByProps({ role: "alert" }).children).toContain("Rejected edit");
  expect(confirmations.B.api.confirm).toHaveBeenCalledWith(expect.objectContaining({ slot_id: "B" }));
  slots.push(slots.shift()!);
  await act(async () => renderer.root.findAllByType("button")[0].props.onClick({}));
  expect(renderer.root.findAllByType(SupplierConfirmation).map(node => node.props.sheet.name)).toEqual(["B", "C", "A"]);
  expect(input("A").props.value).toBe("100");
  expect(input("B").props.value).toBe("15.500,5");
  expect(input("C").props.value).toBe("100");
  expect(confirmations.A.api.confirm).not.toHaveBeenCalled();
  expect(confirmations.C.api.confirm).not.toHaveBeenCalled();
  await act(async () => renderer.unmount());
});

import { webcrypto } from "node:crypto";
import { act, create, type ReactTestRenderer } from "react-test-renderer";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../../../../api/client";
import { NccqGrid } from "../NccqGrid";
import { useNccqPreparation, type CellEdit, type NccqGroup, type NccqProjection } from "../useNccqPreparation";

function group(id: string): NccqGroup {
  const slots = ["first", "second", "third"].map(issuer => ({ id: `${id}-${issuer}`, issuer_id: issuer, name: issuer }));
  const line = { id: `${id}-line`, name: "Tài sản thử", specification: "Thông số", unit: "cái", quantity: "1", working_price: "100" };
  return { id, name: `Nhóm ${id}`, slots, lines: [{ ...line, cells: slots.map(slot => ({
    slot_id: slot.id, supplier_id: slot.issuer_id, state: "EMPTY", amount_vnd: null, sha256: `digest-${slot.id}`, fillable: true,
  })) }] };
}

function state(writable = true): NccqProjection {
  return { readiness: "HOLD", actual_coverage: 0, writable,
    token: { session_id: "workbench", proposal_revision: { id: null, number: 0 } }, groups: [group("a"), group("b")] };
}

const edit = (group: NccqGroup): CellEdit => ({ group_id: group.id, line_id: group.lines[0].id, slot_id: group.slots[0].id,
  expected_cell_sha256: group.lines[0].cells[0].sha256, action: "set", amount_vnd: "191" });

afterEach(() => vi.unstubAllGlobals());

describe("NCCQ preparation", () => {
  it("renders a readonly official price and three separate issuer positions for a viewer", async () => {
    let root: ReactTestRenderer;
    const [viewerGroup] = state(false).groups;
    await act(async () => {
      root = create(<NccqGrid group={viewerGroup} edits={{}} disabled automatic undoAvailable={false} redoAvailable={false}
        onEdit={vi.fn()} onFill={vi.fn()} onUndo={vi.fn()} onRedo={vi.fn()} />);
    });
    const grid = root!.root.findByType(NccqGrid);
    expect(grid.props.disabled).toBe(true);
    expect(grid.props.group.slots.map((slot: { id: string }) => slot.id)).toEqual(["a-first", "a-second", "a-third"]);
    expect(grid.props.group.lines[0].working_price).toBe("100");
    const hostCells = root!.root.findAllByType("td");
    expect(hostCells).toHaveLength(9);
    expect(hostCells.every(node => node.props["aria-readonly"] === true || node.props["aria-readonly"] === "true")).toBe(true);
    act(() => root!.unmount());
  });

  it("holds a lost request across reload and retries its exact UUID and payload after a receipt miss", async () => {
    vi.stubGlobal("crypto", webcrypto);
    const records = new Map<string, string>();
    vi.stubGlobal("sessionStorage", {
      getItem: (name: string) => records.get(name) ?? null,
      setItem: (name: string, value: string) => records.set(name, value),
    });
    const projection = state();
    const execute = vi.fn().mockRejectedValueOnce(new ApiError("Connection lost", 0))
      .mockImplementation(async (command) => ({ command_id: command.command_id }));
    const receipt = vi.fn().mockResolvedValue(null);
    const api = { load: async () => projection, execute, receipt };
    let hook: ReturnType<typeof useNccqPreparation>;
    let root: ReactTestRenderer;
    function Harness() { hook = useNccqPreparation("organization/actor/project/workbench", api); return null; }
    await act(async () => { root = create(<Harness />); });
    const [first, second] = projection.groups;
    act(() => hook!.amend(first, [edit(first)]));
    act(() => hook!.amend(second, [edit(second)]));
    act(() => hook!.history(first, "undo"));
    expect(hook!.buffer(first).edits).toEqual({});
    expect(Object.values(hook!.buffer(second).edits)).toEqual([edit(second)]);
    act(() => hook!.history(first, "redo"));
    await act(async () => hook!.submit({ operation: "patch", group_id: first.id, edits: [edit(first)] }));
    const invocation = execute.mock.calls[0][0];
    expect(hook!.pending).toEqual(invocation);
    act(() => root!.unmount());
    await act(async () => { root = create(<Harness />); });
    expect(hook!.pending).toEqual(invocation);
    await act(async () => hook!.lookup());
    expect(receipt).toHaveBeenCalledWith(invocation.command_id, "workbench");
    expect(hook!.retryAllowed).toBe(true);
    await act(async () => hook!.retry());
    expect(execute.mock.calls[1][0]).toEqual(invocation);
    expect(hook!.pending).toBeNull();
    expect(Object.values(hook!.buffer(second).edits)).toEqual([edit(second)]);
    act(() => root!.unmount());
  });
});

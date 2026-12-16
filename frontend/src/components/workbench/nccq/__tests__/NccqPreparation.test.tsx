import { webcrypto } from "node:crypto";
import { TableHeaderCell } from "@fluentui/react-components";
import { act, create, type ReactTestRenderer } from "react-test-renderer";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../../../../api/client";
import { NccqGrid } from "../NccqGrid";
import { useNccqPreparation, type CellEdit, type NccqGroup, type NccqProjection } from "../useNccqPreparation";

function group(id: string): NccqGroup {
  const slots = ["first", "second", "third"].map(issuer => ({ id: `${id}-${issuer}`, issuer_id: issuer,
    name: `Tên pháp lý ${issuer}`, display_name: issuer === "third" ? null : issuer }));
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
    const headers = root!.root.findAllByType(TableHeaderCell).slice(-3);
    expect(headers.map(header => header.props.children)).toEqual(["first", "second", null]);
    expect(headers.map(header => header.props.title)).toEqual(viewerGroup.slots.map(slot => slot.name));
    expect(headers[2].props["aria-label"]).toBe("Tên pháp lý third (chưa có tên ngắn)");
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

  it.each(["fill", "refresh"] as const)("recovers a draft-free %s conflict after loading a writable revision", async operation => {
    vi.stubGlobal("crypto", webcrypto);
    const projection = state();
    const fresh = { ...projection, token: { session_id: "workbench", proposal_revision: { id: "fresh", number: 1 } } };
    const execute = vi.fn().mockRejectedValueOnce(new ApiError("Stale", 409, "nccq_proposal_token_changed"))
      .mockImplementation(async command => ({ command_id: command.command_id }));
    const load = vi.fn().mockResolvedValueOnce(projection).mockResolvedValue(fresh);
    const api = { load, execute, receipt: vi.fn() };
    let hook: ReturnType<typeof useNccqPreparation>;
    let root: ReactTestRenderer;
    function Harness() { hook = useNccqPreparation("conflict-without-draft", api); return null; }
    await act(async () => { root = create(<Harness />); });
    const [first] = projection.groups;
    const command = operation === "fill" ? { operation, group_id: first.id, targets: [edit(first)] } as const : { operation };
    await act(async () => hook!.submit(command));
    expect(hook!.pending).toBeNull();
    expect(hook!.conflict).toBe(true);
    await act(async () => hook!.reload());
    expect(hook!.projection).toEqual(fresh);
    expect(hook!.conflict).toBe(false);
    await act(async () => hook!.submit(command));
    expect(execute.mock.calls[1][0].token).toEqual(fresh.token);
    expect(execute.mock.calls[1][0].command_id).not.toEqual(execute.mock.calls[0][0].command_id);
    act(() => root!.unmount());
  });

  it("requires a fresh writable load and explicit reconciliation of each conflicting draft", async () => {
    vi.stubGlobal("crypto", webcrypto);
    const old = state();
    const fresh = { ...old, token: { session_id: "workbench", proposal_revision: { id: "fresh", number: 1 } } };
    const execute = vi.fn().mockRejectedValueOnce(new ApiError("Stale", 409, "nccq_proposal_token_changed"))
      .mockImplementation(async command => ({ command_id: command.command_id }));
    const load = vi.fn().mockResolvedValueOnce(old).mockRejectedValueOnce(new ApiError("Denied", 403))
      .mockResolvedValueOnce({ ...fresh, writable: false }).mockResolvedValue(fresh);
    const api = { load, execute, receipt: vi.fn() };
    let hook: ReturnType<typeof useNccqPreparation>;
    let root: ReactTestRenderer;
    function Harness() { hook = useNccqPreparation("multi-group-conflict", api); return null; }
    await act(async () => { root = create(<Harness />); });
    const [first, second] = old.groups;
    act(() => hook!.amend(first, [edit(first)]));
    act(() => hook!.amend(second, [edit(second)]));
    const patch = (target: NccqGroup) => ({ operation: "patch" as const, group_id: target.id, edits: [edit(target)] });
    await act(async () => hook!.submit(patch(first)));
    expect(hook!.needsReload).toBe(true);
    act(() => hook!.reconcile(first));
    expect(hook!.buffer(first).requiresReconcile).toBe(true);
    await act(async () => hook!.reload());
    expect(hook!.projection).toBeUndefined();
    expect(hook!.needsReload).toBe(true);
    await act(async () => hook!.reload());
    expect(hook!.projection?.writable).toBe(false);
    await act(async () => hook!.submit(patch(first)));
    expect(execute).toHaveBeenCalledTimes(1);
    await act(async () => hook!.reload());
    expect(hook!.needsReload).toBe(false);
    expect(hook!.conflict).toBe(true);
    expect(Object.values(hook!.buffer(second).edits)).toEqual([edit(second)]);
    act(() => hook!.reconcile(first));
    expect(hook!.buffer(first).base).toBe("fresh");
    expect(hook!.buffer(second).requiresReconcile).toBe(true);
    await act(async () => hook!.submit(patch(second)));
    expect(execute).toHaveBeenCalledTimes(1);
    await act(async () => hook!.submit(patch(first)));
    expect(execute.mock.calls[1][0].token).toEqual(fresh.token);
    expect(Object.values(hook!.buffer(second).edits)).toEqual([edit(second)]);
    act(() => root!.unmount());
  });

  it("removes a denied write projection immediately while retaining the local draft", async () => {
    vi.stubGlobal("crypto", webcrypto);
    const projection = state();
    const execute = vi.fn().mockRejectedValue(new ApiError("Revoked", 403));
    const api = { load: async () => projection, execute, receipt: vi.fn() };
    let hook: ReturnType<typeof useNccqPreparation>;
    let root: ReactTestRenderer;
    function Harness() { hook = useNccqPreparation("revoked-write", api); return null; }
    await act(async () => { root = create(<Harness />); });
    const [first] = projection.groups;
    const edits = [edit(first)];
    const command = { operation: "patch" as const, group_id: first.id, edits };
    act(() => hook!.amend(first, edits));
    await act(async () => hook!.submit(command));
    expect(hook!.pending).toBeNull();
    expect(hook!.projection).toBeUndefined();
    expect(Object.values(hook!.buffer(first).edits)).toEqual(edits);
    await act(async () => hook!.submit(command));
    expect(execute).toHaveBeenCalledTimes(1);
    act(() => root!.unmount());
  });

  it("disables all fill controls while keeping draft editing available", async () => {
    const testGroup = group("a");
    const onEdit = vi.fn();
    const onFill = vi.fn();
    let root: ReactTestRenderer;
    await act(async () => {
      root = create(<NccqGrid group={testGroup} edits={{}} disabled={false} fillDisabled automatic
        undoAvailable={false} redoAvailable={false} onEdit={onEdit} onFill={onFill} onUndo={vi.fn()} onRedo={vi.fn()} />);
    });
    const buttons = root!.root.findAllByType("button");
    const button = (label: string) => buttons.find(node => node.children.includes(label));
    expect(button("Tự điền ô trống")?.props.disabled).toBe(true);
    expect(button("Chọn NCC làm mốc dòng")?.props.disabled).toBe(true);
    expect(button("Dán dữ liệu")?.props.disabled).toBe(false);
    const first = root!.root.findAllByType("td").find(node => node.props["data-slot-id"] === testGroup.slots[0].id);
    expect(first?.props["aria-readonly"]).toBe(false);
    act(() => first?.props.onKeyDown({ key: "Delete", preventDefault: vi.fn() }));
    expect(onEdit).toHaveBeenCalledWith([{
      group_id: testGroup.id, line_id: testGroup.lines[0].id, slot_id: testGroup.slots[0].id,
      expected_cell_sha256: testGroup.lines[0].cells[0].sha256, action: "clear",
    }]);
    expect(onFill).not.toHaveBeenCalled();
    act(() => root!.unmount());
  });
});

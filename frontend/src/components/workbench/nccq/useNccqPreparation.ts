import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "../../../api/client";

export interface ProposalToken {
  session_id: string;
  proposal_revision: { id: string | null; number: number };
}

export interface NccqCell {
  slot_id: string;
  supplier_id: string;
  state: "EMPTY" | "CLEARED" | "AUTO" | "HISTORY" | "MANUAL" | "STALE";
  amount_vnd: string | null;
  sha256: string;
  fillable: boolean;
}

export interface NccqLine {
  id: string;
  name: string;
  specification: string;
  unit: string;
  quantity: string;
  working_price: string;
  cells: NccqCell[];
}

export interface NccqGroup {
  id: string;
  name: string;
  slots: { id: string; issuer_id: string; name: string; display_name: string | null }[];
  lines: NccqLine[];
}

export interface NccqProjection {
  readiness: "PREPARATION_READY" | "HOLD";
  reason?: string;
  token?: ProposalToken;
  groups: NccqGroup[];
  actual_coverage: number;
  writable?: boolean;
}

export interface CellKey {
  group_id: string;
  line_id: string;
  slot_id: string;
  expected_cell_sha256: string;
}

export type CellEdit = CellKey & ({ action: "set"; amount_vnd: string } | { action: "clear" });
type Draft = Record<string, CellEdit>;
type Operation = { operation: "patch"; group_id: string; edits: CellEdit[] }
  | { operation: "fill"; group_id: string; targets: CellKey[]; anchors?: { line_id: string; slot_id: string }[] }
  | { operation: "refresh" };

export type Invocation = Operation & {
  contract_version: "nccq-proposal-v1";
  command_id: string;
  token: ProposalToken;
};

export interface NccqTransport {
  load(): Promise<NccqProjection>;
  execute(command: Invocation): Promise<{ command_id: string }>;
  receipt(commandId: string, sessionId: string): Promise<{ command_id: string } | null>;
}

interface Buffer {
  base: string | null;
  edits: Draft;
  undo: Draft[];
  redo: Draft[];
  requiresReconcile?: boolean;
}

interface StoredState {
  buffers: Record<string, Buffer>;
  pending: Invocation | null;
}

export const cellKey = (value: Pick<CellKey, "line_id" | "slot_id">) => `${value.line_id}/${value.slot_id}`;
const emptyBuffer = (base: string | null): Buffer => ({ base, edits: {}, undo: [], redo: [] });
const emptyState = (): StoredState => ({ buffers: {}, pending: null });

function browserState(key: string): StoredState {
  try {
    const original = sessionStorage.getItem(key);
    if (original) return JSON.parse(original) as StoredState;
  } catch {
    // A disabled storage implementation can still support a working in-memory draft.
  }
  return emptyState();
}

export function reconcileBuffer(buffer: Buffer, group: NccqGroup, revision: string | null): Buffer | null {
  const live = new Map(group.lines.flatMap(line => line.cells.map(cell => [
    cellKey({ line_id: line.id, slot_id: cell.slot_id }), cell.sha256,
  ] as const)));
  if (Object.values(buffer.edits).some(edit => edit.group_id !== group.id || live.get(cellKey(edit)) !== edit.expected_cell_sha256)) {
    return null;
  }
  return { ...emptyBuffer(revision), edits: buffer.edits };
}

function problem(error: unknown) {
  if (error instanceof ApiError) {
    if (error.status === 401 || error.status === 403 || error.status === 404) return "Phiên hoặc quyền truy cập hiện không khả dụng.";
    if (error.status === 409) return "Dữ liệu trên máy chủ đã thay đổi. Hãy tải lại và đối chiếu bản nháp.";
    if (error.status === 422) return "Yêu cầu có dữ liệu không hợp lệ.";
  }
  return "Không thể hoàn tất yêu cầu. Hãy kiểm tra trạng thái trước khi thử lại.";
}

export function useNccqPreparation(scope: string, api: NccqTransport) {
  const storageKey = `valora:nccq:r2:${scope}`;
  const [stored, setStored] = useState(() => browserState(storageKey));
  const [projection, setProjection] = useState<NccqProjection>();
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [retryAllowed, setRetryAllowed] = useState(false);
  const [conflict, setConflict] = useState<"reload" | "reconcile" | null>(null);
  const loadSequence = useRef(0);
  const operationInFlight = useRef(false);

  const persist = useCallback((next: StoredState) => {
    try { sessionStorage.setItem(storageKey, JSON.stringify(next)); } catch { /* use the in-memory copy */ }
  }, [storageKey]);

  const loadProjection = useCallback(async () => {
    const sequence = ++loadSequence.current;
    setLoading(true);
    try {
      const response = await api.load();
      if (sequence === loadSequence.current) {
        setProjection(response);
        return response;
      }
    } catch (error) {
      if (sequence === loadSequence.current) {
        setProjection(undefined);
        setNotice(problem(error));
      }
    } finally {
      if (sequence === loadSequence.current) setLoading(false);
    }
  }, [api]);

  useEffect(() => {
    void loadProjection();
    return () => { loadSequence.current += 1; };
  }, [loadProjection]);
  useEffect(() => persist(stored), [stored, persist]);

  async function reload() {
    const fresh = await loadProjection();
    if (!conflict || !fresh?.token || !fresh.writable || stored.pending || operationInFlight.current) return;
    if (Object.values(stored.buffers).some(buffer => Object.keys(buffer.edits).length > 0)) {
      setConflict("reconcile");
    } else {
      setConflict(null);
      setNotice("");
    }
  }

  const base = projection?.token?.proposal_revision.id ?? null;
  function amend(group: NccqGroup, edits: CellEdit[]) {
    if (!edits.length || stored.pending || !projection?.token || !projection.writable || conflict) return;
    setStored(previous => {
      const buffer = previous.buffers[group.id] ?? emptyBuffer(base);
      if (buffer.base !== base || buffer.requiresReconcile) return previous;
      const next = { ...buffer.edits };
      for (const edit of edits) next[cellKey(edit)] = edit;
      return { ...previous, buffers: { ...previous.buffers, [group.id]: {
        ...buffer, edits: next, undo: [...buffer.undo.slice(-49), buffer.edits], redo: [],
      } } };
    });
  }

  function history(group: NccqGroup, direction: "undo" | "redo") {
    if (stored.pending) return;
    const opposite = direction === "undo" ? "redo" : "undo";
    setStored(previous => {
      const buffer = previous.buffers[group.id];
      const edits = buffer && buffer[direction][buffer[direction].length - 1];
      if (!buffer || !edits || buffer.base !== base) return previous;
      return { ...previous, buffers: { ...previous.buffers, [group.id]: {
        ...buffer, edits, [direction]: buffer[direction].slice(0, -1), [opposite]: [...buffer[opposite], buffer.edits],
      } } };
    });
  }

  function reconcile(group: NccqGroup) {
    const buffer = stored.buffers[group.id];
    if (!buffer || !projection?.token || !projection.writable || loading || stored.pending || conflict === "reload") return;
    const next = reconcileBuffer(buffer, group, base);
    if (next === null) {
      setNotice("Một số ô đã đổi. Hãy kiểm tra giá đang lưu rồi bỏ bản nháp hoặc ghi lại thao tác cần giữ.");
      return;
    }
    setConflict(null);
    setNotice("Đã đối chiếu bản nháp với phiên bản hiện tại.");
    setStored(previous => ({ ...previous, buffers: { ...previous.buffers, [group.id]: next } }));
  }

  function discard(group: NccqGroup) {
    if (stored.pending) return;
    if (conflict === "reconcile") setConflict(null);
    setStored(previous => ({ ...previous, buffers: { ...previous.buffers, [group.id]: emptyBuffer(base) } }));
  }

  async function finish(command: Invocation) {
    setStored(previous => {
      const buffers = { ...previous.buffers };
      if (command.operation === "patch") delete buffers[command.group_id];
      return { pending: null, buffers };
    });
    setRetryAllowed(false);
    setConflict(null);
    setNotice("Máy chủ đã ghi nhận yêu cầu.");
    await loadProjection();
  }

  async function send(command: Invocation) {
    if (operationInFlight.current) return;
    operationInFlight.current = true;
    setBusy(true);
    setRetryAllowed(false);
    try {
      const result = await api.execute(command);
      if (result.command_id !== command.command_id) throw new Error("Mã biên nhận khác yêu cầu.");
      await finish(command);
    } catch (error) {
      if (error instanceof ApiError && [401, 403, 404, 409, 422].includes(error.status)
          && error.code !== "nccq_proposal_write_conflict") {
        if (error.status === 401 || error.status === 403 || error.status === 404) setProjection(undefined);
        setConflict(error.status === 409 ? "reload" : null);
        setStored(previous => {
          if (error.status !== 409) return { ...previous, pending: null };
          const buffers = Object.fromEntries(Object.entries(previous.buffers).map(([groupId, buffer]) => [
            groupId, Object.keys(buffer.edits).length ? { ...buffer, requiresReconcile: true } : buffer,
          ]));
          return { pending: null, buffers };
        });
      }
      setNotice(problem(error));
    } finally {
      operationInFlight.current = false;
      setBusy(false);
    }
  }

  async function submit(operation: Operation) {
    if (loading || !projection?.token || !projection.writable || stored.pending || operationInFlight.current || conflict) return;
    const buffer = operation.operation === "patch" ? stored.buffers[operation.group_id] : undefined;
    if (buffer && (buffer.requiresReconcile || buffer.base !== base)) return;
    const command: Invocation = { ...operation, token: projection.token, contract_version: "nccq-proposal-v1", command_id: crypto.randomUUID() };
    const next = { ...stored, pending: command };
    persist(next);
    setStored(next);
    await send(command);
  }

  async function lookup() {
    const pending = stored.pending;
    if (!pending || operationInFlight.current) return;
    operationInFlight.current = true;
    setBusy(true);
    try {
      const receipt = await api.receipt(pending.command_id, pending.token.session_id);
      if (receipt?.command_id === pending.command_id) await finish(pending);
      else if (receipt === null) {
        setRetryAllowed(true);
        setNotice("Chưa có biên nhận. Có thể gửi lại đúng yêu cầu đang giữ.");
      } else throw new Error("Mã biên nhận khác yêu cầu.");
    } catch (error) { setNotice(problem(error)); }
    finally { operationInFlight.current = false; setBusy(false); }
  }

  return { projection, loading, busy, notice, pending: stored.pending, retryAllowed, conflict: conflict !== null,
    needsReload: conflict === "reload",
    reload, lookup, submit, amend, history, reconcile, discard,
    retry: () => stored.pending && retryAllowed ? send(stored.pending) : undefined,
    buffer: (group: NccqGroup) => stored.buffers[group.id] ?? emptyBuffer(base), base };
}

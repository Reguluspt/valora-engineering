import { ApiError, request } from "../../src/api/client";
import type { LoginRequest } from "../../src/api/auth";
import type { NccqProjection, NccqTransport } from "../../src/components/workbench/nccq/useNccqPreparation";
import type { ReuseVersion, ReviewCommand } from "../../src/components/workbench/nccq/HistoricalReusePanel";

export interface BrowserCase {
  organization_id: string;
  actor_id: string;
  project_id: string;
  workbench_id: string;
  kind: "TARGET_B2" | "HISTORY_V1";
  name: string;
}

const prefix = "/_nccq/api";

export function loginSynthetic(credentials: LoginRequest) {
  return request("/api/v1/auth/login", { method: "POST", body: JSON.stringify(credentials) }, true);
}

export function listCases() {
  return request<{ cases: BrowserCase[] }>(`${prefix}/cases`, {}, true);
}

export function nccqClient(entry: BrowserCase): NccqTransport {
  const base = `${prefix}/${entry.project_id}`;
  return {
    load: () => request<NccqProjection>(`${base}/preparation?session=${entry.workbench_id}`, {}, true),
    execute: command => request(`${base}/proposals`, { method: "POST", body: JSON.stringify(command) }, true),
    receipt: async (commandId, sessionId) => {
      try {
        return (await request<{ result: { command_id: string } }>(`${base}/receipts/${commandId}?session=${sessionId}`, {}, true)).result;
      } catch (error) {
        if (error instanceof ApiError && error.status === 404 && error.code === "nccq_proposal_receipt_unavailable") return null;
        throw error;
      }
    },
  };
}

export function historyClient(entry: BrowserCase) {
  const path = `${prefix}/${entry.project_id}/history`;
  return {
    load: async () => (await request<{ versions: ReuseVersion[] }>(`${path}?session=${entry.workbench_id}`, {}, true)).versions,
    record: async (command: ReviewCommand) => { await request(path, { method: "POST", body: JSON.stringify(command) }, true); },
  };
}

import { SupplierConfirmation } from "../../src/components/workbench/nccq/SupplierConfirmation";
import type { SupplierSheet, SupplierTransport } from "../../src/components/workbench/nccq/useSupplierConfirmation";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { Button, Field, FluentProvider, Input, Select, Spinner, webLightTheme } from "@fluentui/react-components";
import { MessageBar } from "../../src/components/ui/MessageBar";
import { HistoricalReusePanel } from "../../src/components/workbench/nccq/HistoricalReusePanel";
import { NccqPreparation } from "../../src/components/workbench/nccq/NccqPreparation";
import "../../src/index.css";
import { historyClient, listCases, loginSynthetic, nccqClient, type BrowserCase } from "./nccqClient";

function SyntheticNccq() {
  const [cases, setCases] = useState<BrowserCase[]>();
  const [selected, setSelected] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  useEffect(() => { void listCases().then(result => setCases(result.cases), () => setCases([])); }, []);
  const entry = cases?.find(row => row.project_id === selected) ?? cases?.[0];
  const proposal = useMemo(() => entry ? nccqClient(entry) : undefined, [entry]);
  const history = useMemo(() => entry ? historyClient(entry) : undefined, [entry]);

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    setBusy(true);
    try {
      await loginSynthetic({ organization_slug: String(data.get("organization_slug")), email: String(data.get("email")),
        password: String(data.get("password")) });
      form.reset();
      setCases((await listCases()).cases);
      setNotice("");
    } catch { setNotice("Không đăng nhập được tài khoản thử nghiệm."); }
    finally { setBusy(false); }
  }

  return <main style={{ padding: "var(--valora-space-page)", background: "var(--valora-color-canvas)", minHeight: "100vh" }}>
    {!cases ? <Spinner label="Đang kiểm tra phiên đăng nhập" /> : !entry ? <form onSubmit={event => void signIn(event)} className="nccq-panel">
      <h2>Đăng nhập hồ sơ thử nghiệm</h2>
      {notice && <MessageBar title="Đăng nhập" message={notice} tone="error" />}
      <Field label="Tổ chức" required><Input name="organization_slug" required /></Field>
      <Field label="Email" required><Input name="email" type="email" required autoComplete="username" /></Field>
      <Field label="Mật khẩu" required><Input name="password" type="password" required autoComplete="current-password" /></Field>
      <Button type="submit" appearance="primary" disabled={busy}>Đăng nhập</Button>
    </form> : <>
      <Field label="Hồ sơ thử nghiệm"><Select value={entry.project_id} onChange={(_, data) => setSelected(data.value)}>
        {cases.map(row => <option key={row.project_id} value={row.project_id}>{row.name}</option>)}
      </Select></Field>
      {entry.kind === "TARGET_B2" && proposal && <NccqPreparation key={entry.project_id}
        scope={[entry.organization_id, entry.actor_id, entry.project_id, entry.workbench_id].join("/")} api={proposal} />}
      {entry.kind === "HISTORY_V1" && history && <HistoricalReusePanel key={entry.project_id} sessionId={entry.workbench_id} {...history} />}
    </>}
  </main>;
}

async function callB07<T,>(path: string, body?: unknown): Promise<T> {
  const csrf = document.cookie.split("; ").find(v => v.startsWith("XSRF-TOKEN="))?.slice(11);
  const response = await fetch("/b07/" + path, body ? {
    method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf ?? "" },
    body: JSON.stringify(body),
  } : {});
  const data = await response.json();
  if (!response.ok) {
    const error = new Error("Chưa lưu. Kiểm tra quyền và đối chiếu lại bảng giá. " + String(data.detail));
    if (response.status < 500) error.name = "Rejected";
    throw error;
  }
  return data;
}
const adapter: SupplierTransport = {
  confirm: body => callB07("confirm", body),
  lookup: id => callB07("receipt/" + id),
  references: () => callB07("references"),
};

function SyntheticB07() {
  const [sheet, setSheet] = useState<SupplierSheet>();
  useEffect(() => { void callB07<SupplierSheet>("sheet").then(setSheet); }, []);
  return sheet ? <SupplierConfirmation sheet={sheet} api={adapter} /> : <Spinner />;
}

const root = document.getElementById("root");
if (root === null) throw new Error("Missing NCCQ app root");
createRoot(root).render(<FluentProvider theme={webLightTheme}>{location.search === "?b07" ? <SyntheticB07 /> : <SyntheticNccq />}</FluentProvider>);

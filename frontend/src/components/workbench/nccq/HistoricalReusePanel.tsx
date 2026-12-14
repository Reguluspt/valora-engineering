import { useEffect, useState } from "react";
import { Badge, Button, Field, Spinner, Textarea } from "@fluentui/react-components";
import { MessageBar } from "../../ui/MessageBar";

type Action = "review_approve" | "review_reject" | "activate" | "withdraw";
const actions: Record<Action, string> = {
  review_approve: "Duyệt sử dụng", review_reject: "Từ chối", activate: "Kích hoạt", withdraw: "Thu hồi",
};

export interface ReuseVersion {
  id: string;
  result_id: string;
  supplier_id: string;
  number: number;
  observed_price: string;
  status: "candidate" | "active" | "superseded";
  event: string;
  event_id: string;
  registry_digest: string;
  actions: Action[];
}

export interface ReviewCommand {
  contract_version: "nccq-history-v1";
  workbench_session_id: string;
  command_id: string;
  version_id: string;
  operation: Action;
  confirm: true;
  expected_event_id: string;
  expected_registry_sha256: string;
  rationale: string;
}

interface Props {
  sessionId: string;
  load: () => Promise<ReuseVersion[]>;
  record: (command: ReviewCommand) => Promise<void>;
}

export function HistoricalReusePanel({ sessionId, load, record }: Props) {
  const [versions, setVersions] = useState<ReuseVersion[]>();
  const [pending, setPending] = useState<{ version: ReuseVersion; action: Action }>();
  const [rationale, setRationale] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let current = true;
    void load().then(result => { if (current) setVersions(result); }, () => {
      if (current) { setNotice("Không đọc được nguồn lịch sử của hồ sơ."); setVersions([]); }
    });
    return () => { current = false; };
  }, [load]);

  async function confirmReview() {
    if (!pending || !rationale.trim() || busy) return;
    setBusy(true);
    try {
      await record({ contract_version: "nccq-history-v1", workbench_session_id: sessionId, command_id: crypto.randomUUID(),
        version_id: pending.version.id, operation: pending.action, confirm: true, expected_event_id: pending.version.event_id,
        expected_registry_sha256: pending.version.registry_digest, rationale: rationale.trim() });
      setPending(undefined);
      setRationale("");
      setNotice("Máy chủ đã ghi nhận quyết định.");
      setVersions(await load());
    } catch {
      setNotice("Chưa xác nhận được kết quả. Hãy tải lại trạng thái trước khi quyết định tiếp.");
      setPending(undefined);
    } finally { setBusy(false); }
  }

  return <section className="nccq-panel" aria-label="Duyệt nguồn giá lịch sử" aria-busy={busy || !versions}>
    <div className="nccq-section-heading"><h3>Nguồn giá lịch sử</h3>
      <Button disabled={busy} onClick={() => void load().then(setVersions, () => setNotice("Không tải được nguồn lịch sử."))}>Tải lại</Button></div>
    {notice && <MessageBar title="Trạng thái nguồn lịch sử" message={notice} />}
    {!versions ? <Spinner size="small" label="Đang đọc nguồn lịch sử" /> : versions.length === 0 && <p>Chưa có bản ghi lịch sử trong hồ sơ.</p>}
    {versions?.map(version => <div key={version.id} className="nccq-section-heading">
      <div><strong>{version.observed_price}</strong> <span>· Phiên bản {version.number}</span></div>
      <Badge appearance="outline">{version.status === "active" ? "Đang sử dụng" : version.status === "superseded"
        ? "Đã kết thúc hiệu lực" : version.event === "review_reject" ? "Đã từ chối" : "Chờ quyết định"}</Badge>
      <div className="nccq-actions">{version.actions.map(action => <Button key={action} disabled={busy}
        onClick={() => { setRationale(""); setPending({ version, action }); }}>{actions[action]}</Button>)}</div>
    </div>)}
    {pending && <div className="nccq-paste">
      <Field label={`Lý do · ${actions[pending.action]}`} required><Textarea value={rationale}
        maxLength={500} onChange={(_, data) => setRationale(data.value)} /></Field>
      <div className="nccq-actions">
        <Button disabled={busy || !rationale.trim()} appearance="primary" onClick={() => void confirmReview()}>Xác nhận quyết định</Button>
        <Button disabled={busy} onClick={() => setPending(undefined)}>Đóng</Button>
      </div>
    </div>}
  </section>;
}

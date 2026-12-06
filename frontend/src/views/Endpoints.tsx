import { Activity, Plus, Trash2 } from "lucide-react";
import type { FormEvent } from "react";
import { Empty, formatMs } from "../components/Small";
import type { Endpoint, EndpointForm, Method } from "../types";

interface Props {
  endpoints: Endpoint[];
  form: EndpointForm;
  onForm: (form: EndpointForm) => void;
  onAdd: (event: FormEvent) => void;
  onCheck: (id: number) => void;
  onDelete: (id: number) => void;
  onCheckAll: () => void;
}

const statusOf = (e: Endpoint) => (e.success === 1 ? { cls: "ok", text: "Healthy" } : e.success === 0 ? { cls: "bad", text: "Failed" } : { cls: "unknown", text: "Unchecked" });

export function Endpoints({ endpoints, form, onForm, onAdd, onCheck, onDelete, onCheckAll }: Props) {
  return (
    <>
      <p className="eyebrow">ENDPOINT MANAGEMENT</p>
      <h1>Endpoints</h1>
      <form onSubmit={onAdd}>
        <input required placeholder="Endpoint name" value={form.name} onChange={(e) => onForm({ ...form, name: e.target.value })} />
        <input required type="url" placeholder="https://api.example.com/health" value={form.url} onChange={(e) => onForm({ ...form, url: e.target.value })} />
        <select value={form.method} onChange={(e) => onForm({ ...form, method: e.target.value as Method })}>
          <option>GET</option>
          <option>HEAD</option>
          <option>POST</option>
        </select>
        <input type="number" min="1" max="30" value={form.timeout} onChange={(e) => onForm({ ...form, timeout: Number(e.target.value) })} />
        <input
          type="number"
          min="30"
          max="86400"
          aria-label="Check every (seconds, optional)"
          placeholder="Every N s (30+, optional)"
          value={form.interval_seconds}
          onChange={(e) => onForm({ ...form, interval_seconds: e.target.value })}
        />
        <input
          type="url"
          aria-label="Alert webhook URL (optional)"
          placeholder="Alert webhook (optional)"
          value={form.webhook_url}
          onChange={(e) => onForm({ ...form, webhook_url: e.target.value })}
        />
        <button className="primary">
          <Plus size={16} /> Add endpoint
        </button>
      </form>
      <div className="list">
        {endpoints.length === 0 && <Empty text="No endpoints yet." />}
        {endpoints.map((endpoint) => {
          const status = statusOf(endpoint);
          return (
            <article key={endpoint.id}>
              <div>
                <b>{endpoint.name}</b>
                <small>
                  {endpoint.method} · {endpoint.url}
                </small>
                <small>
                  {endpoint.interval_seconds ? `auto-check every ${endpoint.interval_seconds}s` : "manual checks only"}
                  {endpoint.has_webhook ? ` · alerts to ${endpoint.webhook_url}` : ""}
                </small>
              </div>
              <span className={status.cls}>{status.text}</span>
              <span>
                {endpoint.status_code ?? "—"} · {formatMs(endpoint.response_time_ms)}
              </span>
              <button onClick={() => onCheck(endpoint.id)}>Check now</button>
              <button className="icon" aria-label={`Delete ${endpoint.name}`} onClick={() => onDelete(endpoint.id)}>
                <Trash2 size={16} />
              </button>
            </article>
          );
        })}
      </div>
      <button className="primary" onClick={onCheckAll}>
        <Activity size={16} /> Check all endpoints
      </button>
    </>
  );
}

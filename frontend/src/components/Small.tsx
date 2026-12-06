import type { Check } from "../types";

export function Card({ value, label, tone }: { value: string | number; label: string; tone?: "good" | "bad" }) {
  const className = ["card", tone === "good" ? "green" : "", tone === "bad" ? "red" : ""].join(" ").trim();
  return (
    <div className={className}>
      <strong>{value}</strong>
      <span>{label}</span>
    </div>
  );
}

export function Empty({ text }: { text: string }) {
  return <p className="empty">{text}</p>;
}

export const formatMs = (ms: number | null | undefined) => (ms ? `${ms}ms` : "—");

export function ChecksTable({ rows }: { rows: Check[] }) {
  if (rows.length === 0) return <Empty text="No checks recorded yet." />;
  return (
    <table>
      <thead>
        <tr>
          <th>Endpoint</th>
          <th>Time</th>
          <th>Status</th>
          <th>Latency</th>
          <th>Result</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row, index) => (
          <tr key={row.id ?? `${row.endpoint_id}-${row.timestamp}-${index}`}>
            <td>{row.endpoint_name}</td>
            <td>{new Date(row.timestamp).toLocaleString()}</td>
            <td>{row.status_code ?? "—"}</td>
            <td>{formatMs(row.response_time_ms)}</td>
            <td className={row.success ? "ok" : "bad"}>{row.success ? "Success" : row.error_message || "Failed"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

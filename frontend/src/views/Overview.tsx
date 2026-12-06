import { Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Card, ChecksTable, Empty } from "../components/Small";
import type { Stats } from "../types";

export interface ChartPoint {
  time: string;
  ms: number;
}

export function Overview({ stats, chart }: { stats: Stats | null; chart: ChartPoint[] }) {
  return (
    <>
      <p className="eyebrow">API OBSERVABILITY</p>
      <h1>
        Know when your APIs <em>need attention.</em>
      </h1>
      <div className="cards">
        <Card value={stats?.total_endpoints ?? 0} label="Registered endpoints" />
        <Card value={stats?.healthy_endpoints ?? 0} label="Healthy" tone="good" />
        <Card value={stats?.unhealthy_endpoints ?? 0} label="Unhealthy" tone="bad" />
        <Card value={stats?.average_response_time_ms ? `${stats.average_response_time_ms}ms` : "—"} label="Average response" />
      </div>
      <section>
        <h3>Response-time history</h3>
        {chart.length ? (
          <ResponsiveContainer width="100%" height={250}>
            <LineChart data={chart}>
              <XAxis dataKey="time" />
              <YAxis />
              <Tooltip />
              <Line type="monotone" dataKey="ms" stroke="#5794ff" strokeWidth={3} />
            </LineChart>
          </ResponsiveContainer>
        ) : (
          <Empty text="Run a check to populate live performance history." />
        )}
      </section>
      <section>
        <h3>Recent checks</h3>
        <ChecksTable rows={stats?.recent_checks ?? []} />
      </section>
    </>
  );
}

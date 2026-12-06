import { Bar, BarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ChecksTable, Empty } from "../components/Small";
import type { Check } from "../types";
import type { ChartPoint } from "./Overview";

export function Analytics({ chart }: { chart: ChartPoint[] }) {
  return (
    <>
      <p className="eyebrow">LIVE ANALYTICS</p>
      <h1>Performance analytics</h1>
      <section>
        <h3>Response times</h3>
        {chart.length ? (
          <ResponsiveContainer width="100%" height={300}>
            <BarChart data={chart}>
              <XAxis dataKey="time" />
              <YAxis />
              <Tooltip />
              <Bar dataKey="ms" fill="#5794ff" />
            </BarChart>
          </ResponsiveContainer>
        ) : (
          <Empty text="Run a check to populate live performance history." />
        )}
      </section>
    </>
  );
}

export function History({ rows }: { rows: Check[] }) {
  return (
    <>
      <p className="eyebrow">CHECK HISTORY</p>
      <h1>Recent monitoring events</h1>
      <ChecksTable rows={rows} />
    </>
  );
}

export function Settings({ onClear }: { onClear: () => void }) {
  return (
    <>
      <p className="eyebrow">SETTINGS</p>
      <h1>Safe by default</h1>
      <section>
        <p>
          APIWatch only requests public HTTP(S) endpoints. It blocks localhost, private, link-local, reserved and cloud metadata destinations, resolves each
          hostname once and connects to the address it checked (so a changing DNS answer cannot redirect the request), validates every redirect hop, caps
          responses at 1 MB and never executes response content. See the README for what this does not cover.
        </p>
        <button className="danger" onClick={onClear}>
          Clear check history
        </button>
      </section>
    </>
  );
}

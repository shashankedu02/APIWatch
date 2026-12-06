import { RefreshCw, ShieldCheck } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";
import { api, jsonRequest } from "./api";
import { EMPTY_FORM, TABS, formBody } from "./types";
import type { Endpoint, EndpointForm, Stats, Tab } from "./types";
import { Endpoints } from "./views/Endpoints";
import { Overview } from "./views/Overview";
import type { ChartPoint } from "./views/Overview";
import { Analytics, History, Settings } from "./views/Others";

const errorMessage = (e: unknown) => (e instanceof Error ? e.message : String(e));

export default function App() {
  const [tab, setTab] = useState<Tab>("Overview");
  const [endpoints, setEndpoints] = useState<Endpoint[]>([]);
  const [stats, setStats] = useState<Stats | null>(null);
  const [error, setError] = useState("");
  const [form, setForm] = useState<EndpointForm>(EMPTY_FORM);

  const load = useCallback(async () => {
    try {
      const [list, summary] = await Promise.all([api<Endpoint[]>("/endpoints"), api<Stats>("/dashboard/stats")]);
      setEndpoints(list);
      setStats(summary);
      setError("");
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  /** Run an action, show any error, then refresh the data. */
  const act = async (action: () => Promise<unknown>) => {
    try {
      await action();
      setError("");
    } catch (e) {
      setError(errorMessage(e));
    }
    await load();
  };

  const addEndpoint = (event: FormEvent) => {
    event.preventDefault();
    void act(async () => {
      await api("/endpoints", jsonRequest("POST", formBody(form)));
      setForm(EMPTY_FORM);
    });
  };

  const chart: ChartPoint[] = useMemo(
    () =>
      (stats?.recent_checks ?? [])
        .slice()
        .reverse()
        .map((check) => ({ time: new Date(check.timestamp).toLocaleTimeString(), ms: check.response_time_ms ?? 0 })),
    [stats],
  );

  return (
    <div className="app">
      <aside>
        <h2>
          <ShieldCheck /> API<span>Watch</span>
        </h2>
        {TABS.map((name) => (
          <button key={name} className={tab === name ? "on" : ""} onClick={() => setTab(name)}>
            {name}
          </button>
        ))}
        <small>
          LOCAL MONITORING
          <br />
          v1.1.0
        </small>
      </aside>
      <main>
        <header>
          <span>
            <i /> Local engine online
          </span>
          <button onClick={() => void load()}>
            <RefreshCw size={15} /> Refresh
          </button>
        </header>
        {error && <p className="err">{error}</p>}
        {tab === "Overview" && <Overview stats={stats} chart={chart} />}
        {tab === "Endpoints" && (
          <Endpoints
            endpoints={endpoints}
            form={form}
            onForm={setForm}
            onAdd={addEndpoint}
            onCheck={(id) => void act(() => api(`/endpoints/${id}/check`, { method: "POST" }))}
            onDelete={(id) => void act(() => api(`/endpoints/${id}`, { method: "DELETE" }))}
            onCheckAll={() => void act(() => api("/check-all", { method: "POST" }))}
          />
        )}
        {tab === "Analytics" && <Analytics chart={chart} />}
        {tab === "History" && <History rows={stats?.recent_checks ?? []} />}
        {tab === "Settings" && <Settings onClear={() => void act(() => api("/history", { method: "DELETE" }))} />}
      </main>
    </div>
  );
}

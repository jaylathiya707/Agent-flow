import { useCallback, useEffect, useState } from "react";
import { fetchHealthStatus, type HealthResponse } from "./lib/api";

interface PillarCard {
  title: string;
  description: string;
  status: string;
}

const ARCHITECTURE_PILLARS: PillarCard[] = [
  {
    title: "Adaptive Task Planning",
    description:
      "Dynamic decomposition and re-planning of complex workflows based on intermediate execution outcomes.",
    status: "Planned (LangGraph)",
  },
  {
    title: "Tool Integration Layer",
    description:
      "Typed, schema-validated tool adapters with bounded execution and structured error propagation.",
    status: "Planned (Phase 2+)",
  },
  {
    title: "Human-in-the-Loop Verification",
    description:
      "Explicit approval checkpoints for high-impact actions, confidence thresholds, and auditability.",
    status: "Planned (Phase 2+)",
  },
  {
    title: "Reliability & Observability",
    description:
      "Deterministic state tracking, health telemetry, and fault-isolated background execution.",
    status: "Foundation Active",
  },
];

export function App() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const loadHealth = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const data = await fetchHealthStatus(signal);
      setHealth(data);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setHealth(null);
      setError(err instanceof Error ? err.message : "Unable to reach backend API");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadHealth(controller.signal);
    return () => controller.abort();
  }, [loadHealth]);

  const isConnected = health?.status === "ok" && !error;

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col">
      {/* Top Navigation */}
      <header className="border-b border-slate-800/80 bg-slate-950/80 backdrop-blur">
        <div className="mx-auto max-w-6xl px-6 py-4 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="h-9 w-9 rounded-lg bg-indigo-500/15 border border-indigo-400/30 flex items-center justify-center text-indigo-400 font-semibold text-sm">
              AF
            </div>
            <div>
              <h1 className="text-lg font-semibold tracking-tight text-white">AgentFlow</h1>
              <p className="text-xs text-slate-400">
                Reliability-Aware Multi-Agent AI Orchestration Platform
              </p>
            </div>
          </div>

          <div className="flex items-center gap-3">
            <span
              className={`inline-flex items-center gap-2 rounded-full px-3 py-1 text-xs font-medium border ${
                loading
                  ? "bg-slate-900 text-slate-300 border-slate-700"
                  : isConnected
                    ? "bg-emerald-500/10 text-emerald-300 border-emerald-500/30"
                    : "bg-rose-500/10 text-rose-300 border-rose-500/30"
              }`}
            >
              <span
                className={`h-2 w-2 rounded-full ${
                  loading
                    ? "bg-slate-400 animate-pulse"
                    : isConnected
                      ? "bg-emerald-400"
                      : "bg-rose-400"
                }`}
              />
              {loading
                ? "Checking Backend..."
                : isConnected
                  ? "Backend Connected"
                  : "Backend Unreachable"}
            </span>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="flex-1 mx-auto w-full max-w-6xl px-6 py-10 space-y-8">
        {/* Hero / Overview */}
        <section className="rounded-2xl border border-slate-800 bg-slate-900/60 p-8">
          <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-6">
            <div className="space-y-3 max-w-2xl">
              <span className="inline-flex items-center rounded-md bg-indigo-500/10 px-2.5 py-1 text-xs font-medium text-indigo-300 ring-1 ring-inset ring-indigo-500/25">
                Phase 1 — Initial Foundation
              </span>
              <h2 className="text-2xl sm:text-3xl font-semibold tracking-tight text-white">
                Orchestration Platform Workspace
              </h2>
              <p className="text-sm sm:text-base text-slate-300 leading-relaxed">
                AgentFlow provides a modular architecture for adaptive task planning,
                structured tool integration, and human-in-the-loop verification. This
                initial milestone establishes the React + TypeScript client, FastAPI
                service boundary, and verified health telemetry.
              </p>
            </div>

            {/* Live Health Telemetry Card */}
            <div className="w-full lg:w-80 rounded-xl border border-slate-800 bg-slate-950/80 p-5 space-y-4">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                  API Health Check
                </h3>
                <button
                  type="button"
                  onClick={() => void loadHealth()}
                  disabled={loading}
                  className="rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1 text-xs font-medium text-slate-200 hover:bg-slate-800 disabled:opacity-50 transition-colors cursor-pointer"
                >
                  {loading ? "Checking..." : "Refresh"}
                </button>
              </div>

              {error ? (
                <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-200">
                  <p className="font-medium">Connection Error</p>
                  <p className="mt-1 text-rose-300/90">{error}</p>
                  <p className="mt-2 text-slate-400">
                    Ensure FastAPI is running on <code className="text-slate-200">127.0.0.1:8000</code>.
                  </p>
                </div>
              ) : health ? (
                <dl className="space-y-2 text-xs">
                  <div className="flex justify-between gap-2">
                    <dt className="text-slate-400">Endpoint</dt>
                    <dd className="font-mono text-slate-200">/api/health</dd>
                  </div>
                  <div className="flex justify-between gap-2">
                    <dt className="text-slate-400">Status</dt>
                    <dd className="font-mono text-emerald-400">{health.status}</dd>
                  </div>
                  <div className="flex justify-between gap-2">
                    <dt className="text-slate-400">Service</dt>
                    <dd className="text-slate-200">{health.service}</dd>
                  </div>
                  <div className="flex justify-between gap-2">
                    <dt className="text-slate-400">Version</dt>
                    <dd className="font-mono text-slate-200">{health.version}</dd>
                  </div>
                  <div className="flex justify-between gap-2">
                    <dt className="text-slate-400">Environment</dt>
                    <dd className="text-slate-200">{health.environment}</dd>
                  </div>
                  <div className="flex justify-between gap-2">
                    <dt className="text-slate-400">Timestamp</dt>
                    <dd className="font-mono text-slate-300 truncate" title={health.timestamp}>
                      {new Date(health.timestamp).toLocaleTimeString()}
                    </dd>
                  </div>
                </dl>
              ) : (
                <p className="text-xs text-slate-400">Waiting for health response...</p>
              )}
            </div>
          </div>
        </section>

        {/* Architecture Roadmap / Pillars */}
        <section className="space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold uppercase tracking-wider text-slate-400">
              Platform Architecture Pillars
            </h3>
            <span className="text-xs text-slate-500">AI agents not initialized in Phase 1</span>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {ARCHITECTURE_PILLARS.map((pillar) => (
              <div
                key={pillar.title}
                className="rounded-xl border border-slate-800 bg-slate-900/40 p-5 flex flex-col justify-between gap-4"
              >
                <div className="space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <h4 className="text-base font-medium text-white">{pillar.title}</h4>
                    <span className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-0.5 text-[11px] font-medium text-slate-300">
                      {pillar.status}
                    </span>
                  </div>
                  <p className="text-sm text-slate-400 leading-relaxed">{pillar.description}</p>
                </div>
              </div>
            ))}
          </div>
        </section>
      </main>

      {/* Footer */}
      <footer className="border-t border-slate-800/80 py-4 px-6 text-center text-xs text-slate-500">
        AgentFlow • B.Tech Computer Science Final-Year Project Foundation
      </footer>
    </div>
  );
}

export default App;

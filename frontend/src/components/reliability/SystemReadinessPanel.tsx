import type { ReadinessResponse } from "../../types/api";
import { ReadinessStatusBadge } from "./reliabilityBadges";
import { formatDurationMs, formatReliabilityTimestamp, sanitizeDisplayText } from "./reliabilityHelpers";

interface SystemReadinessPanelProps {
  readiness: ReadinessResponse | null;
  loading: boolean;
  error: string | null;
  onRefresh: () => void;
}

const CHECK_LABELS: Record<string, string> = {
  database: "Database Connectivity",
  migrations: "Alembic Migration Parity",
  reliability_tables: "Reliability Schema & Lease Columns",
  connection_pool: "Connection Pool",
  reliability_services: "Reliability Services",
  stalled_executions: "Stalled Execution Monitor",
};

export function SystemReadinessPanel({
  readiness,
  loading,
  error,
  onRefresh,
}: SystemReadinessPanelProps) {
  return (
    <section
      aria-label="System readiness checks"
      className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5 space-y-4"
    >
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div className="flex items-center gap-3 flex-wrap">
          <div>
            <h3 className="text-base font-semibold text-white">System Readiness</h3>
            <p className="text-xs text-slate-400">
              Live backend readiness probes via GET /api/health/readiness.
            </p>
          </div>
          {readiness && <ReadinessStatusBadge status={readiness.status} />}
        </div>

        <div className="flex items-center gap-3">
          {readiness && (
            <span className="text-[11px] text-slate-400">
              Checked: {formatReliabilityTimestamp(readiness.timestamp)}
            </span>
          )}
          <button
            type="button"
            disabled={loading}
            onClick={onRefresh}
            className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50 cursor-pointer"
          >
            {loading ? "Checking..." : "Check Readiness"}
          </button>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-2.5 text-xs text-rose-200"
        >
          {error}
        </div>
      )}

      {loading && !readiness ? (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
          {Array.from({ length: 6 }).map((_, idx) => (
            <div
              key={idx}
              className="h-24 rounded-xl border border-slate-800 bg-slate-950/60 animate-pulse"
            />
          ))}
        </div>
      ) : !readiness ? (
        <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-6 text-center text-xs text-slate-400">
          Readiness status unavailable.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
          {readiness.checks.map((check) => {
            const safeMetaEntries = Object.entries(check.metadata ?? {}).filter(
              ([k]) =>
                !k.toLowerCase().includes("url") &&
                !k.toLowerCase().includes("password") &&
                !k.toLowerCase().includes("secret")
            );
            return (
              <div
                key={check.name}
                className="rounded-xl border border-slate-800 bg-slate-950/60 p-4 space-y-2"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-white">
                    {CHECK_LABELS[check.name] ?? check.name}
                  </span>
                  <ReadinessStatusBadge status={check.status} />
                </div>
                <p className="text-xs text-slate-300 leading-relaxed">
                  {sanitizeDisplayText(check.detail)}
                </p>
                <div className="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-slate-400">
                  {check.latency_ms !== null && (
                    <span>Latency: {formatDurationMs(check.latency_ms)}</span>
                  )}
                  {safeMetaEntries.map(([key, val]) => (
                    <span key={key} className="font-mono">
                      {key}: {Array.isArray(val) ? val.join(", ") || "none" : String(val)}
                    </span>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}

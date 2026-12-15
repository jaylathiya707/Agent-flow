import type {
  ReliabilityAlertItem,
  ReliabilityAlertSeverity,
} from "../../types/api";
import { AlertSeverityBadge } from "./reliabilityBadges";
import { formatReliabilityTimestamp, sanitizeDisplayText } from "./reliabilityHelpers";

interface ReliabilityAlertsPanelProps {
  items: ReliabilityAlertItem[];
  total: number;
  unacknowledgedCount: number;
  limit: number;
  offset: number;
  loading: boolean;
  error: string | null;
  severityFilter: ReliabilityAlertSeverity | "";
  ackFilter: "" | "unacknowledged" | "acknowledged";
  acknowledgingId: string | null;
  onSeverityFilterChange: (severity: ReliabilityAlertSeverity | "") => void;
  onAckFilterChange: (ack: "" | "unacknowledged" | "acknowledged") => void;
  onPageChange: (nextOffset: number) => void;
  onAcknowledge: (alertId: string) => Promise<void>;
}

const SEVERITIES: ReliabilityAlertSeverity[] = ["CRITICAL", "WARNING", "INFO"];

export function ReliabilityAlertsPanel({
  items,
  total,
  unacknowledgedCount,
  limit,
  offset,
  loading,
  error,
  severityFilter,
  ackFilter,
  acknowledgingId,
  onSeverityFilterChange,
  onAckFilterChange,
  onPageChange,
  onAcknowledge,
}: ReliabilityAlertsPanelProps) {
  const hasPrev = offset > 0;
  const hasNext = offset + limit < total;

  return (
    <section
      aria-label="Reliability alert center"
      className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5 space-y-4"
    >
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-3">
        <div className="flex items-center gap-2.5 flex-wrap">
          <h3 className="text-base font-semibold text-white">Reliability Alert Center</h3>
          <span className="rounded-full border border-amber-500/30 bg-amber-500/15 px-2.5 py-0.5 text-[11px] font-medium text-amber-200">
            {unacknowledgedCount} unacknowledged
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <label className="sr-only" htmlFor="alert-severity-select">
            Filter alerts by severity
          </label>
          <select
            id="alert-severity-select"
            value={severityFilter}
            onChange={(e) =>
              onSeverityFilterChange(e.target.value as ReliabilityAlertSeverity | "")
            }
            className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-indigo-500 focus:outline-none"
          >
            <option value="">All Severities</option>
            {SEVERITIES.map((sev) => (
              <option key={sev} value={sev}>
                {sev}
              </option>
            ))}
          </select>

          <label className="sr-only" htmlFor="alert-ack-select">
            Filter alerts by acknowledgement
          </label>
          <select
            id="alert-ack-select"
            value={ackFilter}
            onChange={(e) =>
              onAckFilterChange(e.target.value as "" | "unacknowledged" | "acknowledged")
            }
            className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-indigo-500 focus:outline-none"
          >
            <option value="">All Statuses</option>
            <option value="unacknowledged">Unacknowledged</option>
            <option value="acknowledged">Acknowledged</option>
          </select>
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

      {loading && items.length === 0 ? (
        <div className="h-32 rounded-xl border border-slate-800 bg-slate-950/60 animate-pulse" />
      ) : items.length === 0 ? (
        <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-6 text-center text-xs text-slate-400">
          No reliability alerts found for the current filters.
        </div>
      ) : (
        <div className="space-y-2.5">
          {items.map((alert) => {
            const isAcking = acknowledgingId === alert.id;
            return (
              <div
                key={alert.id}
                className={`rounded-xl border p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 ${
                  alert.is_acknowledged
                    ? "border-slate-800 bg-slate-950/50"
                    : "border-amber-500/30 bg-slate-950/80"
                }`}
              >
                <div className="space-y-1.5 min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <AlertSeverityBadge severity={alert.severity} />
                    <span className="rounded-md border border-slate-800 bg-slate-900 px-2 py-0.5 text-[11px] text-slate-300">
                      {alert.component}
                    </span>
                    <span className="text-sm font-medium text-white">
                      {sanitizeDisplayText(alert.title)}
                    </span>
                  </div>
                  <p className="text-xs text-slate-300 leading-relaxed">
                    {sanitizeDisplayText(alert.message)}
                  </p>
                  <div className="flex flex-wrap gap-3 text-[11px] text-slate-400">
                    <span>Created: {formatReliabilityTimestamp(alert.created_at)}</span>
                    {alert.is_acknowledged && (
                      <span className="text-emerald-300">
                        Acknowledged: {formatReliabilityTimestamp(alert.acknowledged_at)}
                      </span>
                    )}
                  </div>
                </div>

                <div className="shrink-0">
                  {alert.is_acknowledged ? (
                    <span className="inline-flex items-center rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-1.5 text-xs font-medium text-emerald-300">
                      Acknowledged
                    </span>
                  ) : (
                    <button
                      type="button"
                      disabled={isAcking || acknowledgingId !== null}
                      onClick={() => void onAcknowledge(alert.id)}
                      className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50 cursor-pointer"
                    >
                      {isAcking ? "Acknowledging..." : "Acknowledge"}
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {total > limit && (
        <div className="flex items-center justify-between pt-1 text-xs text-slate-400">
          <span>
            Showing {offset + 1}–{Math.min(offset + limit, total)} of {total}
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={!hasPrev || loading}
              onClick={() => onPageChange(Math.max(0, offset - limit))}
              className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1 text-slate-200 hover:bg-slate-800 disabled:opacity-40 cursor-pointer"
            >
              Previous
            </button>
            <button
              type="button"
              disabled={!hasNext || loading}
              onClick={() => onPageChange(offset + limit)}
              className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1 text-slate-200 hover:bg-slate-800 disabled:opacity-40 cursor-pointer"
            >
              Next
            </button>
          </div>
        </div>
      )}
    </section>
  );
}

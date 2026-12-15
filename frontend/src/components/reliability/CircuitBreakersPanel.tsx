import { useState } from "react";
import type { CircuitBreakerStateItem } from "../../types/api";
import { ConfirmDialog } from "../ConfirmDialog";
import { CircuitStateBadge } from "./reliabilityBadges";
import { formatReliabilityTimestamp, sanitizeDisplayText } from "./reliabilityHelpers";

interface CircuitBreakersPanelProps {
  breakers: CircuitBreakerStateItem[];
  loading: boolean;
  error: string | null;
  resettingKey: string | null;
  onResetBreaker: (serviceKey: string) => Promise<void>;
}

export function CircuitBreakersPanel({
  breakers,
  loading,
  error,
  resettingKey,
  onResetBreaker,
}: CircuitBreakersPanelProps) {
  const [confirmKey, setConfirmKey] = useState<string | null>(null);

  return (
    <section
      aria-label="Circuit breaker monitoring"
      className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5 space-y-4"
    >
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
        <div>
          <h3 className="text-base font-semibold text-white">Circuit Breaker Monitoring</h3>
          <p className="text-xs text-slate-400">
            Persistent circuit states protecting LLM providers and external dependencies. System
            resets require reliability administrator authorization.
          </p>
        </div>
        <span className="text-xs text-slate-400">{breakers.length} breaker(s)</span>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-2.5 text-xs text-rose-200"
        >
          {error}
        </div>
      )}

      {loading && breakers.length === 0 ? (
        <div className="h-32 rounded-xl border border-slate-800 bg-slate-950/60 animate-pulse" />
      ) : breakers.length === 0 ? (
        <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-6 text-center text-xs text-slate-400">
          No circuit breakers have recorded trips yet. All dependencies are operating normally.
        </div>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-950/60">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-800 text-slate-400 bg-slate-900/60">
              <tr>
                <th className="px-4 py-3 font-medium">Service Key</th>
                <th className="px-4 py-3 font-medium">State</th>
                <th className="px-4 py-3 font-medium">Failures</th>
                <th className="px-4 py-3 font-medium">Successes</th>
                <th className="px-4 py-3 font-medium">Last Error Code</th>
                <th className="px-4 py-3 font-medium">Last Failure</th>
                <th className="px-4 py-3 font-medium">Next Retry</th>
                <th className="px-4 py-3 font-medium text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {breakers.map((cb) => {
                const isResetting = resettingKey === cb.service_key;
                return (
                  <tr key={cb.service_key} className="hover:bg-slate-900/40">
                    <td className="px-4 py-3 font-mono text-white">
                      {sanitizeDisplayText(cb.service_key)}
                    </td>
                    <td className="px-4 py-3">
                      <CircuitStateBadge state={cb.state} />
                    </td>
                    <td className="px-4 py-3 text-slate-200">{cb.failure_count}</td>
                    <td className="px-4 py-3 text-slate-200">{cb.success_count}</td>
                    <td className="px-4 py-3 font-mono text-amber-200">
                      {cb.last_error_code ? sanitizeDisplayText(cb.last_error_code) : "—"}
                    </td>
                    <td className="px-4 py-3 text-slate-400">
                      {formatReliabilityTimestamp(cb.last_failure_at)}
                    </td>
                    <td className="px-4 py-3 text-slate-400">
                      {formatReliabilityTimestamp(cb.next_retry_at)}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <button
                        type="button"
                        disabled={isResetting || resettingKey !== null}
                        onClick={() => setConfirmKey(cb.service_key)}
                        className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1 text-xs font-medium text-slate-100 hover:bg-slate-700 disabled:opacity-50 cursor-pointer"
                      >
                        {isResetting ? "Resetting..." : "Reset"}
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <ConfirmDialog
        open={Boolean(confirmKey)}
        title="Reset Circuit Breaker"
        message={
          confirmKey
            ? `Reset "${confirmKey}" back to CLOSED and clear failure counters? This records an audit event and never bypasses HITL approvals.`
            : ""
        }
        confirmLabel="Confirm Reset"
        submittingLabel="Resetting..."
        tone="warning"
        submitting={Boolean(resettingKey)}
        onCancel={() => setConfirmKey(null)}
        onConfirm={() => {
          if (!confirmKey) {
            return;
          }
          const target = confirmKey;
          setConfirmKey(null);
          void onResetBreaker(target);
        }}
      />
    </section>
  );
}

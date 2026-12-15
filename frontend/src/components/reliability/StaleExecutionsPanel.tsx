import { useState } from "react";
import type { StaleExecutionItem } from "../../types/api";
import { ConfirmDialog } from "../ConfirmDialog";
import { formatDurationMs, formatReliabilityTimestamp, sanitizeDisplayText } from "./reliabilityHelpers";

interface StaleExecutionsPanelProps {
  items: StaleExecutionItem[];
  total: number;
  limit: number;
  offset: number;
  loading: boolean;
  error: string | null;
  recoveringId: string | null;
  onPageChange: (nextOffset: number) => void;
  onRecover: (executionId: string, resume: boolean) => Promise<void>;
}

export function StaleExecutionsPanel({
  items,
  total,
  limit,
  offset,
  loading,
  error,
  recoveringId,
  onPageChange,
  onRecover,
}: StaleExecutionsPanelProps) {
  const [confirmTarget, setConfirmTarget] = useState<{
    item: StaleExecutionItem;
    resume: boolean;
  } | null>(null);

  const hasPrev = offset > 0;
  const hasNext = offset + limit < total;

  return (
    <section
      aria-label="Stale execution management"
      className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5 space-y-4"
    >
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
        <div>
          <h3 className="text-base font-semibold text-white">Stale Execution Management</h3>
          <p className="text-xs text-slate-400">
            Executions whose worker lease expired. Already-succeeded tasks are never replayed, and
            uncertain or consumed HITL actions fail closed on the backend.
          </p>
        </div>
        <span className="text-xs text-slate-400">{total} stale run(s)</span>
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
          No stale RUNNING executions detected for your account.
        </div>
      ) : (
        <div className="space-y-3">
          {items.map((item) => {
            const isRecovering = recoveringId === item.execution_id;
            return (
              <div
                key={item.execution_id}
                className="rounded-xl border border-slate-800 bg-slate-950/70 p-4 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4"
              >
                <div className="space-y-2 min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs text-white font-semibold">
                      {item.execution_id}
                    </span>
                    <span className="rounded-full border border-amber-500/30 bg-amber-500/15 px-2 py-0.5 text-[11px] font-medium text-amber-200">
                      {item.status}
                    </span>
                    <span
                      className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${
                        item.recovery_eligible
                          ? "border-emerald-500/30 bg-emerald-500/15 text-emerald-300"
                          : "border-rose-500/30 bg-rose-500/15 text-rose-200"
                      }`}
                    >
                      {item.recovery_eligible
                        ? "Eligible for Safe Recovery"
                        : "Blocked / Requires Review"}
                    </span>
                    {item.cancel_requested && (
                      <span className="rounded-full border border-slate-700 bg-slate-800 px-2 py-0.5 text-[11px] text-slate-300">
                        Cancel Requested
                      </span>
                    )}
                  </div>

                  <p className="text-xs text-slate-300">
                    {sanitizeDisplayText(item.recovery_reason)}
                  </p>

                  {item.tasks.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {item.tasks.map((task) => (
                        <span
                          key={`${item.execution_id}-${task.execution_order}`}
                          className="rounded-md border border-slate-800 bg-slate-900 px-2 py-0.5 text-[11px] text-slate-300"
                        >
                          #{task.execution_order} {sanitizeDisplayText(task.title)}
                          {task.tool_name ? ` (${sanitizeDisplayText(task.tool_name)})` : ""}
                        </span>
                      ))}
                    </div>
                  )}

                  <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-slate-400">
                    <span>
                      Progress: {item.completed_tasks}/{item.total_tasks} tasks
                    </span>
                    <span>Last activity: {formatReliabilityTimestamp(item.last_activity_at)}</span>
                    <span>Lease expiry: {formatReliabilityTimestamp(item.claim_expires_at)}</span>
                    <span>Duration: {formatDurationMs(item.duration_ms)}</span>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2 shrink-0">
                  {item.recovery_eligible ? (
                    <>
                      <button
                        type="button"
                        disabled={isRecovering || recoveringId !== null}
                        onClick={() => setConfirmTarget({ item, resume: false })}
                        className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-100 hover:bg-slate-700 disabled:opacity-50 cursor-pointer"
                      >
                        {isRecovering ? "Recovering..." : "Re-Queue"}
                      </button>
                      <button
                        type="button"
                        disabled={isRecovering || recoveringId !== null}
                        onClick={() => setConfirmTarget({ item, resume: true })}
                        className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50 cursor-pointer"
                      >
                        {isRecovering ? "Recovering..." : "Recover & Resume"}
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      disabled
                      title="Uncertain in-flight tasks or consumed approvals cannot be replayed automatically."
                      className="rounded-lg border border-slate-800 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-500 cursor-not-allowed"
                    >
                      Manual Review Required
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {total > limit && (
        <div className="flex items-center justify-between pt-2 text-xs text-slate-400">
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

      <ConfirmDialog
        open={Boolean(confirmTarget)}
        title={confirmTarget?.resume ? "Recover and Resume Execution" : "Re-Queue Stale Execution"}
        message={
          confirmTarget
            ? confirmTarget.resume
              ? `Safely resume execution ${confirmTarget.item.execution_id}? Completed tasks will be skipped, and the backend will re-verify HITL approval and in-flight safety before executing remaining steps.`
              : `Safely transition execution ${confirmTarget.item.execution_id} back to QUEUED without re-executing tasks automatically?`
            : ""
        }
        confirmLabel={confirmTarget?.resume ? "Recover & Resume" : "Re-Queue Execution"}
        submittingLabel="Recovering..."
        tone="primary"
        submitting={Boolean(recoveringId)}
        onCancel={() => setConfirmTarget(null)}
        onConfirm={() => {
          if (!confirmTarget) {
            return;
          }
          const { item, resume } = confirmTarget;
          setConfirmTarget(null);
          void onRecover(item.execution_id, resume);
        }}
      />
    </section>
  );
}

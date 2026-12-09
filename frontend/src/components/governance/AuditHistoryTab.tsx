import type { ApprovalAuditLogItem } from "../../types/api";
import { AuditEventBadge, EntityTypeBadge, RiskBadge } from "./governanceBadges";
import {
  formatGovernanceTimestamp,
  sanitizeDisplayRecord,
  sanitizeDisplayText,
} from "./governanceHelpers";

interface AuditHistoryTabProps {
  logs: ApprovalAuditLogItem[];
  total: number;
  limit: number;
  offset: number;
  loading: boolean;
  error: string | null;
  eventTypeFilter: string;
  entityTypeFilter: string;
  riskFilter: string;
  createdAfterDate: string;
  createdBeforeDate: string;
  onEventTypeFilterChange: (value: string) => void;
  onEntityTypeFilterChange: (value: string) => void;
  onRiskFilterChange: (value: string) => void;
  onCreatedAfterDateChange: (value: string) => void;
  onCreatedBeforeDateChange: (value: string) => void;
  onClearFilters: () => void;
  onPageChange: (nextOffset: number) => void;
  onRefresh: () => void;
  onOpenRequest?: (requestId: string) => void;
}

export function AuditHistoryTab({
  logs,
  total,
  limit,
  offset,
  loading,
  error,
  eventTypeFilter,
  entityTypeFilter,
  riskFilter,
  createdAfterDate,
  createdBeforeDate,
  onEventTypeFilterChange,
  onEntityTypeFilterChange,
  onRiskFilterChange,
  onCreatedAfterDateChange,
  onCreatedBeforeDateChange,
  onClearFilters,
  onPageChange,
  onRefresh,
  onOpenRequest,
}: AuditHistoryTabProps) {
  const currentPage = Math.floor(offset / Math.max(limit, 1)) + 1;
  const totalPages = Math.max(1, Math.ceil(total / Math.max(limit, 1)));
  const hasPrev = offset > 0;
  const hasNext = offset + logs.length < total;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-800 bg-slate-900/70 px-4 py-2.5 text-xs text-slate-300">
        <span>
          Chronological governance ledger. Audit records are{" "}
          <span className="font-semibold text-white">append-only and immutable</span> — no edit or
          delete operations exist.
        </span>
        <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 text-[11px] font-medium text-emerald-300">
          Read-Only Ledger
        </span>
      </div>

      {/* Filters */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/60 p-4">
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-3 items-end">
          <div>
            <label
              htmlFor="audit-event-filter"
              className="block text-[11px] font-medium text-slate-400 mb-1"
            >
              Event Type
            </label>
            <select
              id="audit-event-filter"
              value={eventTypeFilter}
              onChange={(e) => onEventTypeFilterChange(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none focus:ring-2 focus:ring-indigo-500"
            >
              <option value="">All Events</option>
              <option value="CREATED">CREATED</option>
              <option value="POLICY_EVALUATED">POLICY_EVALUATED</option>
              <option value="APPROVED">APPROVED</option>
              <option value="REJECTED">REJECTED</option>
              <option value="EXPIRED">EXPIRED</option>
              <option value="CANCELLED">CANCELLED</option>
              <option value="CONSUMED">CONSUMED</option>
              <option value="HASH_MISMATCH_BLOCKED">HASH_MISMATCH_BLOCKED</option>
            </select>
          </div>

          <div>
            <label
              htmlFor="audit-entity-filter"
              className="block text-[11px] font-medium text-slate-400 mb-1"
            >
              Entity Type
            </label>
            <select
              id="audit-entity-filter"
              value={entityTypeFilter}
              onChange={(e) => onEntityTypeFilterChange(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none focus:ring-2 focus:ring-indigo-500"
            >
              <option value="">All Entity Types</option>
              <option value="EXTERNAL_TOOL">External Tool</option>
              <option value="WORKFLOW_TOOL">Workflow Tool Gate</option>
              <option value="WORKFLOW_PLAN">Workflow Plan Gate</option>
              <option value="EXECUTION_SESSION">Execution Session</option>
              <option value="PLANNING_SESSION">Planning Session</option>
            </select>
          </div>

          <div>
            <label
              htmlFor="audit-risk-filter"
              className="block text-[11px] font-medium text-slate-400 mb-1"
            >
              Risk Level
            </label>
            <select
              id="audit-risk-filter"
              value={riskFilter}
              onChange={(e) => onRiskFilterChange(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none focus:ring-2 focus:ring-indigo-500"
            >
              <option value="">All Risks</option>
              <option value="CRITICAL">CRITICAL</option>
              <option value="HIGH">HIGH</option>
              <option value="MEDIUM">MEDIUM</option>
              <option value="LOW">LOW</option>
            </select>
          </div>

          <div>
            <label
              htmlFor="audit-after-date"
              className="block text-[11px] font-medium text-slate-400 mb-1"
            >
              From Date (UTC)
            </label>
            <input
              id="audit-after-date"
              type="date"
              value={createdAfterDate}
              onChange={(e) => onCreatedAfterDateChange(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none focus:ring-2 focus:ring-indigo-500"
            />
          </div>

          <div>
            <label
              htmlFor="audit-before-date"
              className="block text-[11px] font-medium text-slate-400 mb-1"
            >
              To Date (UTC)
            </label>
            <input
              id="audit-before-date"
              type="date"
              value={createdBeforeDate}
              onChange={(e) => onCreatedBeforeDateChange(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none focus:ring-2 focus:ring-indigo-500"
            />
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClearFilters}
              className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-300 hover:bg-slate-800 transition-colors cursor-pointer"
            >
              Clear
            </button>
            <button
              type="button"
              onClick={onRefresh}
              disabled={loading}
              className="flex-1 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50 transition-colors cursor-pointer"
            >
              {loading ? "Loading..." : "Refresh"}
            </button>
          </div>
        </div>
      </section>

      {error && (
        <div
          role="alert"
          className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs text-rose-200"
        >
          {error}
        </div>
      )}

      {/* Audit Entries */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/60 overflow-hidden">
        <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
          <h3 className="text-sm font-semibold text-white">Audit Trail ({total})</h3>
          <span className="text-xs text-slate-400">
            Page {currentPage} of {totalPages}
          </span>
        </div>

        {loading && logs.length === 0 ? (
          <div className="p-8 text-center text-xs text-slate-400">Loading audit events...</div>
        ) : logs.length === 0 ? (
          <div className="p-8 text-center text-xs text-slate-400">
            No audit events match the current filters.
          </div>
        ) : (
          <div className="divide-y divide-slate-800/80">
            {logs.map((entry) => {
              const safeDetails = sanitizeDisplayRecord(entry.details);
              const safeComment = sanitizeDisplayText(entry.decision_comment);
              const hasDetails = Object.keys(safeDetails).length > 0;
              return (
                <article key={entry.id} className="p-4 space-y-2 hover:bg-slate-950/30">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <AuditEventBadge eventType={entry.event_type} />
                      <RiskBadge risk={entry.risk_level} />
                      <EntityTypeBadge entityType={entry.entity_type} />
                    </div>
                    <time className="text-xs text-slate-400">
                      {formatGovernanceTimestamp(entry.created_at)}
                    </time>
                  </div>

                  <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-300">
                    <span>
                      Agent: <span className="text-white font-medium">{entry.requested_by_agent}</span>
                    </span>
                    <span className="font-mono text-[11px] text-slate-400">
                      Entity: {entry.entity_id}
                    </span>
                    {entry.decided_by_user_id && (
                      <span className="font-mono text-[11px] text-slate-400">
                        Actor: {entry.decided_by_user_id.slice(0, 8)}…
                      </span>
                    )}
                    {entry.action_spec_hash && (
                      <span className="font-mono text-[11px] text-slate-500">
                        Hash: {entry.action_spec_hash.slice(0, 14)}…
                      </span>
                    )}
                    {entry.approval_request_id && onOpenRequest && (
                      <button
                        type="button"
                        onClick={() => onOpenRequest(entry.approval_request_id!)}
                        className="text-[11px] text-indigo-300 hover:text-indigo-200 underline cursor-pointer"
                      >
                        Inspect Request
                      </button>
                    )}
                  </div>

                  {safeComment && (
                    <p className="rounded-lg border border-slate-800 bg-slate-950/50 px-3 py-1.5 text-xs text-slate-200">
                      Comment: {safeComment}
                    </p>
                  )}

                  {hasDetails && (
                    <details className="text-[11px] text-slate-400">
                      <summary className="cursor-pointer hover:text-slate-200">
                        Event Metadata (Redacted)
                      </summary>
                      <pre className="mt-1.5 rounded-lg border border-slate-800 bg-slate-950 p-2.5 text-[11px] text-slate-300 overflow-x-auto">
                        {JSON.stringify(safeDetails, null, 2)}
                      </pre>
                    </details>
                  )}
                </article>
              );
            })}
          </div>
        )}

        <div className="flex items-center justify-between border-t border-slate-800 px-4 py-3 text-xs text-slate-400">
          <span>
            Showing {logs.length === 0 ? 0 : offset + 1}–{offset + logs.length} of {total}
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={!hasPrev || loading}
              onClick={() => onPageChange(Math.max(0, offset - limit))}
              className="rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1 text-slate-200 hover:bg-slate-700 disabled:opacity-40 cursor-pointer"
            >
              Previous
            </button>
            <button
              type="button"
              disabled={!hasNext || loading}
              onClick={() => onPageChange(offset + limit)}
              className="rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1 text-slate-200 hover:bg-slate-700 disabled:opacity-40 cursor-pointer"
            >
              Next
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}

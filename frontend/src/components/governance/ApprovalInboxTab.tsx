import { useState } from "react";
import type {
  ApprovalAuditLogItem,
  ApprovalEntityType,
  ApprovalRequestItem,
  ApprovalStatus,
  RiskLevel,
} from "../../types/api";
import { ApprovalDecisionDialog } from "./ApprovalDecisionDialog";
import {
  ApprovalStatusBadge,
  AuditEventBadge,
  EntityTypeBadge,
  RiskBadge,
} from "./governanceBadges";
import {
  describeApprovalRequestTitle,
  formatGovernanceTimestamp,
  sanitizeDisplayRecord,
  sanitizeDisplayText,
} from "./governanceHelpers";

interface ApprovalInboxTabProps {
  requests: ApprovalRequestItem[];
  total: number;
  limit: number;
  offset: number;
  loading: boolean;
  error: string | null;
  statusFilter: ApprovalStatus | "";
  riskFilter: RiskLevel | "";
  entityTypeFilter: ApprovalEntityType | "";
  requesterFilter: string;
  selectedRequest: ApprovalRequestItem | null;
  detailLoading: boolean;
  detailError: string | null;
  requestAuditLogs: ApprovalAuditLogItem[];
  requestAuditLoading: boolean;
  deciding: boolean;
  decisionError: string | null;
  onStatusFilterChange: (value: ApprovalStatus | "") => void;
  onRiskFilterChange: (value: RiskLevel | "") => void;
  onEntityTypeFilterChange: (value: ApprovalEntityType | "") => void;
  onRequesterFilterChange: (value: string) => void;
  onPageChange: (nextOffset: number) => void;
  onRefresh: () => void;
  onSelectRequest: (requestId: string) => void;
  onSubmitDecision: (
    requestId: string,
    mode: "approve" | "reject",
    comment: string
  ) => Promise<boolean>;
  onClearDecisionError: () => void;
}

export function ApprovalInboxTab({
  requests,
  total,
  limit,
  offset,
  loading,
  error,
  statusFilter,
  riskFilter,
  entityTypeFilter,
  requesterFilter,
  selectedRequest,
  detailLoading,
  detailError,
  requestAuditLogs,
  requestAuditLoading,
  deciding,
  decisionError,
  onStatusFilterChange,
  onRiskFilterChange,
  onEntityTypeFilterChange,
  onRequesterFilterChange,
  onPageChange,
  onRefresh,
  onSelectRequest,
  onSubmitDecision,
  onClearDecisionError,
}: ApprovalInboxTabProps) {
  const [dialogMode, setDialogMode] = useState<"approve" | "reject" | null>(null);

  const currentPage = Math.floor(offset / limit) + 1;
  const totalPages = Math.max(1, Math.ceil(total / limit));

  const openDecisionDialog = (mode: "approve" | "reject") => {
    onClearDecisionError();
    setDialogMode(mode);
  };

  const handleConfirmDecision = async (comment: string) => {
    if (!selectedRequest || !dialogMode) {
      return;
    }
    const ok = await onSubmitDecision(selectedRequest.id, dialogMode, comment);
    if (ok) {
      setDialogMode(null);
    }
  };

  const safePayload = selectedRequest
    ? sanitizeDisplayRecord(selectedRequest.redacted_payload)
    : {};
  const safeSnapshot = selectedRequest
    ? sanitizeDisplayRecord(selectedRequest.policy_snapshot)
    : {};

  return (
    <div className="space-y-5">
      {/* Filter Controls */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-4 space-y-3">
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
          <div>
            <label htmlFor="gov-inbox-status" className="block text-[11px] font-medium text-slate-400 mb-1">
              Status
            </label>
            <select
              id="gov-inbox-status"
              value={statusFilter}
              onChange={(e) => onStatusFilterChange(e.target.value as ApprovalStatus | "")}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
            >
              <option value="">All Statuses</option>
              <option value="PENDING">PENDING</option>
              <option value="APPROVED">APPROVED</option>
              <option value="REJECTED">REJECTED</option>
              <option value="EXPIRED">EXPIRED</option>
              <option value="CANCELLED">CANCELLED</option>
            </select>
          </div>

          <div>
            <label htmlFor="gov-inbox-risk" className="block text-[11px] font-medium text-slate-400 mb-1">
              Risk Level
            </label>
            <select
              id="gov-inbox-risk"
              value={riskFilter}
              onChange={(e) => onRiskFilterChange(e.target.value as RiskLevel | "")}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
            >
              <option value="">All Risks</option>
              <option value="CRITICAL">CRITICAL</option>
              <option value="HIGH">HIGH</option>
              <option value="MEDIUM">MEDIUM</option>
              <option value="LOW">LOW</option>
            </select>
          </div>

          <div>
            <label htmlFor="gov-inbox-entity" className="block text-[11px] font-medium text-slate-400 mb-1">
              Entity Type
            </label>
            <select
              id="gov-inbox-entity"
              value={entityTypeFilter}
              onChange={(e) => onEntityTypeFilterChange(e.target.value as ApprovalEntityType | "")}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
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
            <label htmlFor="gov-inbox-agent" className="block text-[11px] font-medium text-slate-400 mb-1">
              Requester / Agent
            </label>
            <input
              id="gov-inbox-agent"
              type="text"
              value={requesterFilter}
              onChange={(e) => onRequesterFilterChange(e.target.value)}
              placeholder="e.g. planner_agent, user"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:border-indigo-500 focus:outline-none"
            />
          </div>

          <div className="flex items-end gap-2">
            <button
              type="button"
              onClick={onRefresh}
              disabled={loading}
              className="w-full rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-xs font-medium text-slate-100 hover:bg-slate-700 disabled:opacity-50 cursor-pointer"
            >
              {loading ? "Refreshing..." : "Refresh Inbox"}
            </button>
          </div>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-200"
        >
          {error}
        </div>
      )}

      {/* Inbox List + Detail Split */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
        {/* Request List */}
        <div className="lg:col-span-5 space-y-3">
          <div className="rounded-2xl border border-slate-800 bg-slate-900/60 overflow-hidden">
            <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
              <h3 className="text-sm font-semibold text-white">Approval Queue</h3>
              <span className="text-xs text-slate-400">{total} total</span>
            </div>

            {loading ? (
              <div className="p-6 space-y-3">
                {[1, 2, 3].map((idx) => (
                  <div
                    key={idx}
                    className="h-20 rounded-xl bg-slate-800/50 animate-pulse border border-slate-800"
                  />
                ))}
              </div>
            ) : requests.length === 0 ? (
              <div className="p-8 text-center space-y-1.5">
                <p className="text-sm font-medium text-slate-200">No approval requests match filters</p>
                <p className="text-xs text-slate-400">
                  Adjust filters or trigger a restricted workflow, plan edit, execution, or tool call.
                </p>
              </div>
            ) : (
              <div className="divide-y divide-slate-800/80">
                {requests.map((item) => {
                  const isSelected = selectedRequest?.id === item.id;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => onSelectRequest(item.id)}
                      className={`w-full text-left p-4 transition-colors cursor-pointer focus:outline-none focus:ring-2 focus:ring-inset focus:ring-indigo-500 ${
                        isSelected
                          ? "bg-indigo-500/10 border-l-2 border-l-indigo-400"
                          : "hover:bg-slate-800/40"
                      }`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2 mb-1.5">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <RiskBadge risk={item.risk_level} />
                          <EntityTypeBadge entityType={item.entity_type} />
                        </div>
                        <ApprovalStatusBadge status={item.status} />
                      </div>
                      <p className="text-sm font-medium text-white truncate">
                        {describeApprovalRequestTitle(item)}
                      </p>
                      <div className="mt-1 flex items-center justify-between text-[11px] text-slate-400">
                        <span>By: {item.requested_by_agent}</span>
                        <span>{formatGovernanceTimestamp(item.created_at)}</span>
                      </div>
                    </button>
                  );
                })}
              </div>
            )}

            {/* Pagination Footer */}
            {total > limit && (
              <div className="flex items-center justify-between border-t border-slate-800 px-4 py-2.5 text-xs">
                <span className="text-slate-400">
                  Page {currentPage} of {totalPages}
                </span>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={offset <= 0 || loading}
                    onClick={() => onPageChange(Math.max(0, offset - limit))}
                    className="rounded-md border border-slate-700 bg-slate-800 px-2.5 py-1 text-slate-200 hover:bg-slate-700 disabled:opacity-40 cursor-pointer"
                  >
                    Previous
                  </button>
                  <button
                    type="button"
                    disabled={offset + limit >= total || loading}
                    onClick={() => onPageChange(offset + limit)}
                    className="rounded-md border border-slate-700 bg-slate-800 px-2.5 py-1 text-slate-200 hover:bg-slate-700 disabled:opacity-40 cursor-pointer"
                  >
                    Next
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>

        {/* Request Detail & Decision Panel */}
        <div className="lg:col-span-7">
          <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5 sm:p-6 space-y-5">
            {detailLoading ? (
              <div className="py-10 text-center text-sm text-slate-400">
                Loading sanitized approval request details...
              </div>
            ) : detailError ? (
              <div
                role="alert"
                className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-4 text-sm text-rose-200"
              >
                {detailError}
              </div>
            ) : !selectedRequest ? (
              <div className="py-12 text-center space-y-2">
                <p className="text-sm font-medium text-slate-200">Select an approval request</p>
                <p className="text-xs text-slate-400">
                  Inspect redacted action specifications, server-computed risk factors, policy snapshot, and audit timeline.
                </p>
              </div>
            ) : (
              <>
                <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-4 border-b border-slate-800 pb-4">
                  <div className="space-y-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <RiskBadge risk={selectedRequest.risk_level} />
                      <EntityTypeBadge entityType={selectedRequest.entity_type} />
                      <ApprovalStatusBadge status={selectedRequest.status} />
                    </div>
                    <h3 className="text-lg font-semibold text-white">
                      {describeApprovalRequestTitle(selectedRequest)}
                    </h3>
                    <p className="text-xs text-slate-400 font-mono">
                      Request ID: {selectedRequest.id} • Entity ID: {selectedRequest.entity_id}
                    </p>
                  </div>

                  {selectedRequest.status === "PENDING" && (
                    <div className="flex items-center gap-2.5 shrink-0">
                      <button
                        type="button"
                        disabled={deciding}
                        onClick={() => openDecisionDialog("reject")}
                        className="rounded-lg border border-rose-500/40 bg-rose-500/15 px-3.5 py-2 text-xs font-semibold text-rose-200 hover:bg-rose-500/25 disabled:opacity-50 cursor-pointer"
                      >
                        Reject
                      </button>
                      <button
                        type="button"
                        disabled={deciding}
                        onClick={() => openDecisionDialog("approve")}
                        className="rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50 cursor-pointer"
                      >
                        Approve
                      </button>
                    </div>
                  )}
                </div>

                {/* Metadata Grid */}
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
                  <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3 space-y-1">
                    <span className="text-slate-400">Server Risk Assessment</span>
                    <p className="font-medium text-white">
                      {selectedRequest.risk_level} (Score {selectedRequest.risk_score}/100)
                    </p>
                    <p className="text-[11px] text-slate-400">
                      Requester: {selectedRequest.requested_by_agent}
                    </p>
                  </div>
                  <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3 space-y-1">
                    <span className="text-slate-400">Lifecycle Timestamps</span>
                    <p className="text-slate-200">
                      Created: {formatGovernanceTimestamp(selectedRequest.created_at)}
                    </p>
                    <p className="text-slate-200">
                      Expires: {formatGovernanceTimestamp(selectedRequest.expires_at)}
                    </p>
                    {selectedRequest.decided_at && (
                      <p className="text-emerald-300">
                        Decided: {formatGovernanceTimestamp(selectedRequest.decided_at)}
                      </p>
                    )}
                    {selectedRequest.consumed_at && (
                      <p className="text-indigo-300">
                        Consumed: {formatGovernanceTimestamp(selectedRequest.consumed_at)}
                      </p>
                    )}
                  </div>
                </div>

                {selectedRequest.decision_comment && (
                  <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3.5 space-y-1">
                    <p className="text-[11px] font-medium uppercase tracking-wide text-slate-400">
                      Recorded Decision Comment
                    </p>
                    <p className="text-xs text-slate-200">
                      {sanitizeDisplayText(selectedRequest.decision_comment)}
                    </p>
                  </div>
                )}

                {selectedRequest.risk_factors.length > 0 && (
                  <div className="space-y-1.5">
                    <p className="text-xs font-medium text-slate-300">Risk Factors</p>
                    <div className="flex flex-wrap gap-1.5">
                      {selectedRequest.risk_factors.map((factor, idx) => (
                        <span
                          key={`${factor}-${idx}`}
                          className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-[11px] text-slate-200"
                        >
                          {sanitizeDisplayText(factor)}
                        </span>
                      ))}
                    </div>
                  </div>
                )}

                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div className="space-y-1.5">
                    <p className="text-xs font-medium text-slate-300">
                      Redacted Action Specification
                    </p>
                    <pre className="max-h-56 overflow-auto rounded-xl border border-slate-800 bg-slate-950 p-3 text-[11px] text-slate-300 font-mono">
                      {JSON.stringify(safePayload, null, 2)}
                    </pre>
                  </div>
                  <div className="space-y-1.5">
                    <p className="text-xs font-medium text-slate-300">
                      Immutable Policy Snapshot
                    </p>
                    <pre className="max-h-56 overflow-auto rounded-xl border border-slate-800 bg-slate-950 p-3 text-[11px] text-slate-300 font-mono">
                      {JSON.stringify(safeSnapshot, null, 2)}
                    </pre>
                  </div>
                </div>

                {selectedRequest.action_spec_hash && (
                  <p className="text-[11px] text-slate-400 font-mono break-all">
                    Spec Hash Binding: {selectedRequest.action_spec_hash}
                  </p>
                )}

                {/* Request-Specific Read-Only Audit Trail */}
                <div className="space-y-2.5 pt-2 border-t border-slate-800">
                  <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-300">
                    Request Audit History (Read-Only)
                  </h4>
                  {requestAuditLoading ? (
                    <p className="text-xs text-slate-400">Loading audit events...</p>
                  ) : requestAuditLogs.length === 0 ? (
                    <p className="text-xs text-slate-500">No audit events recorded yet.</p>
                  ) : (
                    <div className="space-y-2 max-h-56 overflow-y-auto pr-1">
                      {requestAuditLogs.map((ev) => (
                        <div
                          key={ev.id}
                          className="rounded-xl border border-slate-800 bg-slate-950/60 p-3 text-xs space-y-1"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex items-center gap-2">
                              <AuditEventBadge eventType={ev.event_type} />
                              <span className="text-slate-400">by {ev.requested_by_agent}</span>
                            </div>
                            <span className="text-[11px] text-slate-400">
                              {formatGovernanceTimestamp(ev.created_at)}
                            </span>
                          </div>
                          {ev.decision_comment && (
                            <p className="text-slate-200">
                              Comment: {sanitizeDisplayText(ev.decision_comment)}
                            </p>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </>
            )}
          </div>
        </div>
      </div>

      <ApprovalDecisionDialog
        open={dialogMode !== null}
        mode={dialogMode ?? "approve"}
        request={selectedRequest}
        submitting={deciding}
        serverError={decisionError}
        onConfirm={handleConfirmDecision}
        onCancel={() => {
          onClearDecisionError();
          setDialogMode(null);
        }}
      />
    </div>
  );
}

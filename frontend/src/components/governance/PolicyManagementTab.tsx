import { useEffect, useState } from "react";
import type {
  ApprovalPolicyCreatePayload,
  ApprovalPolicyItem,
  ApprovalPolicyUpdatePayload,
  PolicyScopeType,
  RiskLevel,
} from "../../types/api";
import { RiskBadge } from "./governanceBadges";
import {
  formatGovernanceTimestamp,
  MAX_POLICY_TTL_SECONDS,
  MIN_POLICY_TTL_SECONDS,
  validatePolicyFormInput,
} from "./governanceHelpers";

interface PolicyManagementTabProps {
  policies: ApprovalPolicyItem[];
  total: number;
  limit: number;
  offset: number;
  loading: boolean;
  error: string | null;
  includeSystem: boolean;
  scopeFilter: string;
  enabledFilter: string;
  selectedPolicy: ApprovalPolicyItem | null;
  detailLoading: boolean;
  detailError: string | null;
  saving: boolean;
  saveError: string | null;
  onIncludeSystemChange: (value: boolean) => void;
  onScopeFilterChange: (value: string) => void;
  onEnabledFilterChange: (value: string) => void;
  onPageChange: (nextOffset: number) => void;
  onRefresh: () => void;
  onSelectPolicy: (policy: ApprovalPolicyItem) => void;
  onCreatePolicy: (payload: ApprovalPolicyCreatePayload) => Promise<boolean>;
  onUpdatePolicy: (
    policyId: string,
    payload: ApprovalPolicyUpdatePayload
  ) => Promise<boolean>;
  onClearSaveError: () => void;
}

export function PolicyManagementTab({
  policies,
  total,
  limit,
  offset,
  loading,
  error,
  includeSystem,
  scopeFilter,
  enabledFilter,
  selectedPolicy,
  detailLoading,
  detailError,
  saving,
  saveError,
  onIncludeSystemChange,
  onScopeFilterChange,
  onEnabledFilterChange,
  onPageChange,
  onRefresh,
  onSelectPolicy,
  onCreatePolicy,
  onUpdatePolicy,
  onClearSaveError,
}: PolicyManagementTabProps) {
  const [modalMode, setModalMode] = useState<"create" | "edit" | null>(null);
  const [editingPolicy, setEditingPolicy] = useState<ApprovalPolicyItem | null>(null);

  const [scopeType, setScopeType] = useState<PolicyScopeType>("GLOBAL");
  const [scopeKey, setScopeKey] = useState("default");
  const [autoApproveMaxRisk, setAutoApproveMaxRisk] = useState<RiskLevel>("LOW");
  const [requireCommentOnReject, setRequireCommentOnReject] = useState(true);
  const [requireCommentOnCriticalApprove, setRequireCommentOnCriticalApprove] = useState(true);
  const [defaultTtlSeconds, setDefaultTtlSeconds] = useState(3600);
  const [enabled, setEnabled] = useState(true);
  const [validationError, setValidationError] = useState<string | null>(null);

  useEffect(() => {
    if (!modalMode) {
      return;
    }
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !saving) {
        setModalMode(null);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [modalMode, saving]);

  const openCreateModal = () => {
    onClearSaveError();
    setValidationError(null);
    setEditingPolicy(null);
    setScopeType("GLOBAL");
    setScopeKey("default");
    setAutoApproveMaxRisk("LOW");
    setRequireCommentOnReject(true);
    setRequireCommentOnCriticalApprove(true);
    setDefaultTtlSeconds(3600);
    setEnabled(true);
    setModalMode("create");
  };

  const openEditModal = (policy: ApprovalPolicyItem) => {
    if (policy.is_system) {
      return;
    }
    onClearSaveError();
    setValidationError(null);
    setEditingPolicy(policy);
    const normalizedScope: PolicyScopeType =
      policy.scope_type === "TOOL" || policy.scope_type === "ENTITY_TYPE"
        ? policy.scope_type
        : "GLOBAL";
    setScopeType(normalizedScope);
    setScopeKey(policy.scope_key);
    setAutoApproveMaxRisk(policy.auto_approve_max_risk);
    setRequireCommentOnReject(policy.require_comment_on_reject);
    setRequireCommentOnCriticalApprove(policy.require_comment_on_critical_approve);
    setDefaultTtlSeconds(policy.default_ttl_seconds);
    setEnabled(policy.enabled);
    setModalMode("edit");
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const clientValidation = validatePolicyFormInput({
      scope_type: scopeType,
      scope_key: scopeKey,
      auto_approve_max_risk: autoApproveMaxRisk,
      default_ttl_seconds: Number(defaultTtlSeconds),
    });
    if (clientValidation) {
      setValidationError(clientValidation);
      return;
    }
    setValidationError(null);

    if (modalMode === "create") {
      const ok = await onCreatePolicy({
        scope_type: scopeType,
        scope_key: scopeKey.trim(),
        auto_approve_max_risk: autoApproveMaxRisk,
        require_comment_on_reject: requireCommentOnReject,
        require_comment_on_critical_approve: requireCommentOnCriticalApprove,
        default_ttl_seconds: Number(defaultTtlSeconds),
        enabled,
      });
      if (ok) {
        setModalMode(null);
      }
      return;
    }

    if (modalMode === "edit" && editingPolicy && !editingPolicy.is_system) {
      const ok = await onUpdatePolicy(editingPolicy.id, {
        auto_approve_max_risk: autoApproveMaxRisk,
        require_comment_on_reject: requireCommentOnReject,
        require_comment_on_critical_approve: requireCommentOnCriticalApprove,
        default_ttl_seconds: Number(defaultTtlSeconds),
        enabled,
      });
      if (ok) {
        setModalMode(null);
      }
    }
  };

  const systemPolicies = policies.filter((p) => p.is_system);
  const userPolicies = policies.filter((p) => !p.is_system);

  const currentPage = Math.floor(offset / Math.max(limit, 1)) + 1;
  const totalPages = Math.max(1, Math.ceil(total / Math.max(limit, 1)));
  const hasPrev = offset > 0;
  const hasNext = offset + policies.length < total;

  return (
    <div className="space-y-4">
      {/* Mandatory safety floor banner */}
      <div className="rounded-xl border border-indigo-500/30 bg-indigo-500/10 px-4 py-3 text-xs text-indigo-100">
        <span className="font-semibold text-indigo-300">Mandatory Safety Floors Enforced:</span>{" "}
        HIGH and CRITICAL actions, WRITE/DESTRUCTIVE tools, and restricted external HTTP calls
        always require explicit human approval regardless of policy settings. System-default policies
        are immutable and read-only.
      </div>

      {/* Filters and primary actions */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/60 p-4">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div className="flex flex-wrap items-end gap-3">
            <div>
              <label
                htmlFor="policy-scope-filter"
                className="block text-[11px] font-medium text-slate-400 mb-1"
              >
                Scope Type
              </label>
              <select
                id="policy-scope-filter"
                value={scopeFilter}
                onChange={(e) => onScopeFilterChange(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-200 focus:outline-none focus:ring-2 focus:ring-indigo-500"
              >
                <option value="">All Scopes</option>
                <option value="GLOBAL">GLOBAL</option>
                <option value="ENTITY_TYPE">ENTITY_TYPE</option>
                <option value="TOOL">TOOL</option>
              </select>
            </div>

            <div>
              <label
                htmlFor="policy-enabled-filter"
                className="block text-[11px] font-medium text-slate-400 mb-1"
              >
                Status
              </label>
              <select
                id="policy-enabled-filter"
                value={enabledFilter}
                onChange={(e) => onEnabledFilterChange(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-200 focus:outline-none focus:ring-2 focus:ring-indigo-500"
              >
                <option value="">All</option>
                <option value="true">Enabled</option>
                <option value="false">Disabled</option>
              </select>
            </div>

            <label className="inline-flex items-center gap-2 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-1.5 text-xs text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={includeSystem}
                onChange={(e) => onIncludeSystemChange(e.target.checked)}
                className="rounded border-slate-600 bg-slate-900 text-indigo-600 focus:ring-indigo-500"
              />
              Include System Defaults
            </label>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onRefresh}
              disabled={loading}
              className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50 transition-colors cursor-pointer"
            >
              {loading ? "Loading..." : "Refresh"}
            </button>
            <button
              type="button"
              onClick={openCreateModal}
              className="rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 transition-colors cursor-pointer"
            >
              + Create Policy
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

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
        {/* Policies Lists */}
        <div className="lg:col-span-7 space-y-5">
          {/* User Owned Policies */}
          <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-white">Your Governance Policies</h3>
              <span className="text-xs text-slate-400">{userPolicies.length} shown</span>
            </div>

            {loading && policies.length === 0 ? (
              <div className="py-6 text-center text-xs text-slate-400">Loading policies...</div>
            ) : userPolicies.length === 0 ? (
              <div className="rounded-xl border border-dashed border-slate-800 p-5 text-center text-xs text-slate-400">
                No custom user policies configured on this page. Use{" "}
                <span className="text-indigo-300 font-medium">+ Create Policy</span> to define
                user-scoped rules within safety limits.
              </div>
            ) : (
              <div className="space-y-2.5">
                {userPolicies.map((policy) => {
                  const isSelected = selectedPolicy?.id === policy.id;
                  return (
                    <div
                      key={policy.id}
                      className={`rounded-xl border p-3.5 transition-colors ${
                        isSelected
                          ? "border-indigo-500 bg-indigo-950/20"
                          : "border-slate-800 bg-slate-950/50"
                      }`}
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="space-y-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-xs font-semibold text-white">
                              {policy.scope_type} / {policy.scope_key}
                            </span>
                            <span
                              className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${
                                policy.enabled
                                  ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                                  : "border-slate-700 bg-slate-800 text-slate-400"
                              }`}
                            >
                              {policy.enabled ? "Enabled" : "Disabled"}
                            </span>
                            <span className="rounded-md border border-indigo-500/30 bg-indigo-500/10 px-2 py-0.5 text-[10px] text-indigo-200">
                              User Policy v{policy.policy_version}
                            </span>
                          </div>
                          <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
                            <span>Max auto-approve:</span>
                            <RiskBadge risk={policy.auto_approve_max_risk} />
                            <span>• TTL: {policy.default_ttl_seconds}s</span>
                          </div>
                        </div>

                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() => onSelectPolicy(policy)}
                            className="rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:bg-slate-700 transition-colors cursor-pointer"
                          >
                            Inspect
                          </button>
                          <button
                            type="button"
                            onClick={() => openEditModal(policy)}
                            className="rounded-lg border border-indigo-500/40 bg-indigo-500/10 px-2.5 py-1 text-[11px] font-medium text-indigo-200 hover:bg-indigo-500/20 transition-colors cursor-pointer"
                          >
                            Edit
                          </button>
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* System Default Policies */}
          {includeSystem && (
            <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-4 space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-semibold text-white">System Default Policies</h3>
                <span className="rounded-full border border-slate-700 bg-slate-800 px-2 py-0.5 text-[10px] font-medium text-slate-300">
                  Read-Only
                </span>
              </div>

              {systemPolicies.length === 0 ? (
                <p className="text-xs text-slate-400">
                  No system-default policies returned for the current filter.
                </p>
              ) : (
                <div className="space-y-2.5">
                  {systemPolicies.map((policy) => {
                    const isSelected = selectedPolicy?.id === policy.id;
                    return (
                      <div
                        key={policy.id}
                        className={`rounded-xl border p-3.5 transition-colors ${
                          isSelected
                            ? "border-indigo-500 bg-indigo-950/20"
                            : "border-slate-800 bg-slate-950/40"
                        }`}
                      >
                        <div className="flex flex-wrap items-start justify-between gap-2">
                          <div className="space-y-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="text-xs font-semibold text-white">
                                {policy.scope_type} / {policy.scope_key}
                              </span>
                              <span className="rounded-full border border-slate-600 bg-slate-800 px-2 py-0.5 text-[10px] font-medium text-slate-300">
                                System Default (Read-Only)
                              </span>
                              <span className="text-[11px] text-slate-400">
                                v{policy.policy_version}
                              </span>
                            </div>
                            <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
                              <span>Max auto-approve:</span>
                              <RiskBadge risk={policy.auto_approve_max_risk} />
                              <span>• TTL: {policy.default_ttl_seconds}s</span>
                            </div>
                          </div>

                          <button
                            type="button"
                            onClick={() => onSelectPolicy(policy)}
                            className="rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:bg-slate-700 transition-colors cursor-pointer"
                          >
                            Inspect
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          {/* Pagination */}
          <div className="flex items-center justify-between rounded-xl border border-slate-800 bg-slate-900/60 px-4 py-2.5 text-xs text-slate-400">
            <span>
              Total: {total} • Page {currentPage} of {totalPages}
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
        </div>

        {/* Policy Detail Panel */}
        <section className="lg:col-span-5 rounded-2xl border border-slate-800 bg-slate-900/60 p-5">
          {!selectedPolicy ? (
            <div className="py-10 text-center text-xs text-slate-400">
              Select <span className="text-slate-200 font-medium">Inspect</span> on any policy to
              review its version, TTL, comment requirements, and enforcement rules.
            </div>
          ) : (
            <div className="space-y-4">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold text-white">
                    {selectedPolicy.scope_type} / {selectedPolicy.scope_key}
                  </h3>
                  <p className="text-[11px] font-mono text-slate-400 mt-0.5">{selectedPolicy.id}</p>
                </div>
                <span
                  className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
                    selectedPolicy.is_system
                      ? "border-slate-600 bg-slate-800 text-slate-300"
                      : "border-indigo-500/30 bg-indigo-500/15 text-indigo-200"
                  }`}
                >
                  {selectedPolicy.is_system ? "System Read-Only" : "User Editable"}
                </span>
              </div>

              {detailLoading && <p className="text-xs text-indigo-300">Refreshing policy...</p>}
              {detailError && (
                <div
                  role="alert"
                  className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200"
                >
                  {detailError}
                </div>
              )}

              <dl className="grid grid-cols-2 gap-3 rounded-xl border border-slate-800 bg-slate-950/60 p-3.5 text-xs">
                <div>
                  <dt className="text-[11px] text-slate-400">Max Auto-Approve Risk</dt>
                  <dd className="mt-1">
                    <RiskBadge risk={selectedPolicy.auto_approve_max_risk} />
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] text-slate-400">Status</dt>
                  <dd className="mt-1 text-slate-200">
                    {selectedPolicy.enabled ? "Enabled" : "Disabled"}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] text-slate-400">Reject Comment Required</dt>
                  <dd className="mt-1 text-slate-200">
                    {selectedPolicy.require_comment_on_reject ? "Yes" : "No"}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] text-slate-400">CRITICAL Approve Comment</dt>
                  <dd className="mt-1 text-slate-200">
                    {selectedPolicy.require_comment_on_critical_approve ? "Yes" : "No"}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] text-slate-400">Default TTL</dt>
                  <dd className="mt-1 text-slate-200">{selectedPolicy.default_ttl_seconds}s</dd>
                </div>
                <div>
                  <dt className="text-[11px] text-slate-400">Policy Version</dt>
                  <dd className="mt-1 text-slate-200">v{selectedPolicy.policy_version}</dd>
                </div>
                <div>
                  <dt className="text-[11px] text-slate-400">Created</dt>
                  <dd className="mt-1 text-slate-300">
                    {formatGovernanceTimestamp(selectedPolicy.created_at)}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] text-slate-400">Updated</dt>
                  <dd className="mt-1 text-slate-300">
                    {formatGovernanceTimestamp(selectedPolicy.updated_at)}
                  </dd>
                </div>
              </dl>

              {selectedPolicy.is_system ? (
                <p className="text-[11px] text-slate-400">
                  System-default baseline policies cannot be modified or deleted by API clients.
                  Create a user policy above to override safe LOW/MEDIUM defaults within safety
                  floors.
                </p>
              ) : (
                <div className="flex justify-end">
                  <button
                    type="button"
                    onClick={() => openEditModal(selectedPolicy)}
                    className="rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 transition-colors cursor-pointer"
                  >
                    Edit Policy
                  </button>
                </div>
              )}
            </div>
          )}
        </section>
      </div>

      {/* Create / Edit Modal */}
      {modalMode && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 backdrop-blur-sm px-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="policy-modal-title"
        >
          <form
            onSubmit={handleSubmit}
            className="w-full max-w-lg rounded-2xl border border-slate-800 bg-slate-900 p-6 shadow-2xl space-y-4"
          >
            <div className="flex items-start justify-between">
              <div>
                <h3 id="policy-modal-title" className="text-base font-semibold text-white">
                  {modalMode === "create" ? "Create User Approval Policy" : "Update Approval Policy"}
                </h3>
                <p className="text-xs text-slate-400 mt-0.5">
                  Configure human-in-the-loop defaults. Backend safety floors cannot be bypassed.
                </p>
              </div>
              <button
                type="button"
                disabled={saving}
                onClick={() => setModalMode(null)}
                className="text-xs text-slate-400 hover:text-white cursor-pointer"
              >
                Close
              </button>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label
                  htmlFor="policy-form-scope-type"
                  className="block text-xs font-medium text-slate-300 mb-1"
                >
                  Scope Type
                </label>
                {modalMode === "create" ? (
                  <select
                    id="policy-form-scope-type"
                    value={scopeType}
                    onChange={(e) => setScopeType(e.target.value as PolicyScopeType)}
                    disabled={saving}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-200 focus:outline-none focus:ring-2 focus:ring-indigo-500"
                  >
                    <option value="GLOBAL">GLOBAL</option>
                    <option value="ENTITY_TYPE">ENTITY_TYPE</option>
                    <option value="TOOL">TOOL</option>
                  </select>
                ) : (
                  <input
                    id="policy-form-scope-type"
                    type="text"
                    readOnly
                    value={scopeType}
                    className="w-full rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-xs text-slate-400"
                  />
                )}
              </div>

              <div>
                <label
                  htmlFor="policy-form-scope-key"
                  className="block text-xs font-medium text-slate-300 mb-1"
                >
                  Scope Key
                </label>
                <input
                  id="policy-form-scope-key"
                  type="text"
                  value={scopeKey}
                  readOnly={modalMode === "edit"}
                  disabled={saving}
                  onChange={(e) => setScopeKey(e.target.value)}
                  placeholder={
                    scopeType === "GLOBAL"
                      ? "default"
                      : scopeType === "TOOL"
                        ? "e.g. web_search"
                        : "e.g. EXTERNAL_TOOL"
                  }
                  className={`w-full rounded-lg border px-3 py-2 text-xs focus:outline-none ${
                    modalMode === "edit"
                      ? "border-slate-800 bg-slate-950/60 text-slate-400"
                      : "border-slate-700 bg-slate-950 text-slate-200 focus:ring-2 focus:ring-indigo-500"
                  }`}
                />
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label
                  htmlFor="policy-form-max-risk"
                  className="block text-xs font-medium text-slate-300 mb-1"
                >
                  Auto-Approve Ceiling
                </label>
                <select
                  id="policy-form-max-risk"
                  value={autoApproveMaxRisk}
                  disabled={saving}
                  onChange={(e) => setAutoApproveMaxRisk(e.target.value as RiskLevel)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-200 focus:outline-none focus:ring-2 focus:ring-indigo-500"
                >
                  <option value="LOW">LOW (Recommended)</option>
                  <option value="MEDIUM">MEDIUM (Safe read/workflow plans)</option>
                </select>
                <p className="text-[11px] text-slate-500 mt-1">
                  HIGH and CRITICAL always require human approval.
                </p>
              </div>

              <div>
                <label
                  htmlFor="policy-form-ttl"
                  className="block text-xs font-medium text-slate-300 mb-1"
                >
                  Default Expiry TTL (seconds)
                </label>
                <input
                  id="policy-form-ttl"
                  type="number"
                  min={MIN_POLICY_TTL_SECONDS}
                  max={MAX_POLICY_TTL_SECONDS}
                  value={defaultTtlSeconds}
                  disabled={saving}
                  onChange={(e) => setDefaultTtlSeconds(Number(e.target.value))}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-200 focus:outline-none focus:ring-2 focus:ring-indigo-500"
                />
              </div>
            </div>

            <div className="space-y-2 rounded-xl border border-slate-800 bg-slate-950/50 p-3 text-xs text-slate-300">
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={requireCommentOnReject}
                  disabled={saving}
                  onChange={(e) => setRequireCommentOnReject(e.target.checked)}
                  className="rounded border-slate-600 bg-slate-900 text-indigo-600 focus:ring-indigo-500"
                />
                Require comment on rejection
              </label>
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={requireCommentOnCriticalApprove}
                  disabled={saving}
                  onChange={(e) => setRequireCommentOnCriticalApprove(e.target.checked)}
                  className="rounded border-slate-600 bg-slate-900 text-indigo-600 focus:ring-indigo-500"
                />
                Require comment on CRITICAL approval
              </label>
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={enabled}
                  disabled={saving}
                  onChange={(e) => setEnabled(e.target.checked)}
                  className="rounded border-slate-600 bg-slate-900 text-indigo-600 focus:ring-indigo-500"
                />
                Policy enabled
              </label>
            </div>

            {(validationError || saveError) && (
              <div
                role="alert"
                className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200"
              >
                {validationError ?? saveError}
              </div>
            )}

            <div className="flex justify-end gap-2.5 pt-2">
              <button
                type="button"
                disabled={saving}
                onClick={() => setModalMode(null)}
                className="rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={saving}
                className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50 cursor-pointer"
              >
                {saving ? "Saving..." : modalMode === "create" ? "Create Policy" : "Save Changes"}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}

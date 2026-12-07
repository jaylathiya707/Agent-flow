import { useMemo, useState, type FormEvent } from "react";
import { ConfirmDialog } from "./ConfirmDialog";
import type {
  ExecutionRetryPayload,
  ExecutionSession,
  ExecutionSessionSummary,
  ExecutionStartPayload,
  ExecutionStatus,
  PlanningSessionSummary,
  Project,
  Task,
  ToolPermission,
} from "../types/api";

interface ExecutionViewProps {
  activeExecution: ExecutionSession | null;
  history: ExecutionSessionSummary[];
  approvedPlans: PlanningSessionSummary[];
  projects: Project[];
  tasks: Task[];
  historyLoading: boolean;
  starting: boolean;
  cancelling: boolean;
  retrying: boolean;
  deletingExecutionId: string | null;
  clearingHistory: boolean;
  refreshingEvents: boolean;
  error: string | null;
  onStartExecution: (payload: ExecutionStartPayload) => Promise<void>;
  onSelectExecution: (executionId: string) => Promise<void>;
  onRefreshEvents: (executionId: string) => Promise<void>;
  onCancelExecution: (executionId: string) => Promise<void>;
  onRetryExecution: (executionId: string, payload?: ExecutionRetryPayload) => Promise<void>;
  onDeleteExecution: (executionId: string) => Promise<void>;
  onClearHistory: () => Promise<void>;
}

const isTerminalDeletableStatus = (status: ExecutionStatus): boolean =>
  status === "SUCCEEDED" || status === "FAILED" || status === "CANCELLED";

const EXEC_STATUS_BADGE: Record<ExecutionStatus, string> = {
  QUEUED: "border-slate-600 bg-slate-800 text-slate-200",
  RUNNING: "border-sky-500/30 bg-sky-500/10 text-sky-300",
  SUCCEEDED: "border-emerald-500/30 bg-emerald-500/10 text-emerald-300",
  FAILED: "border-rose-500/30 bg-rose-500/10 text-rose-300",
  CANCELLED: "border-amber-500/30 bg-amber-500/10 text-amber-200",
  AWAITING_APPROVAL: "border-purple-500/30 bg-purple-500/10 text-purple-200",
};

const ALL_PERMISSIONS: ToolPermission[] = ["COMPUTE", "TRANSFORM", "READ", "WRITE"];

type TargetKind = "approved_plan" | "project" | "task";
type ToolOverrideMode =
  | "auto"
  | "python_calculate"
  | "workspace_read_file"
  | "workspace_write_file";

export function ExecutionView({
  activeExecution,
  history,
  approvedPlans,
  projects,
  tasks,
  historyLoading,
  starting,
  cancelling,
  retrying,
  deletingExecutionId,
  clearingHistory,
  refreshingEvents,
  error,
  onStartExecution,
  onSelectExecution,
  onRefreshEvents,
  onCancelExecution,
  onRetryExecution,
  onDeleteExecution,
  onClearHistory,
}: ExecutionViewProps) {
  const [targetKind, setTargetKind] = useState<TargetKind>("approved_plan");
  const [selectedPlanId, setSelectedPlanId] = useState("");
  const [selectedProjectId, setSelectedProjectId] = useState("");
  const [selectedTaskId, setSelectedTaskId] = useState("");
  const [permissions, setPermissions] = useState<ToolPermission[]>([
    "COMPUTE",
    "TRANSFORM",
    "READ",
  ]);
  const [humanApproved, setHumanApproved] = useState(false);
  const [maxRetries, setMaxRetries] = useState(3);
  const [toolMode, setToolMode] = useState<ToolOverrideMode>("auto");
  const [calcExpr, setCalcExpr] = useState("round((12.5 + 7.5) * 2, 2)");
  const [workspacePath, setWorkspacePath] = useState("notes/summary.md");
  const [writeContent, setWriteContent] = useState("# AgentFlow Execution Output\nVerified.");
  const [formError, setFormError] = useState<string | null>(null);

  // Confirm dialogs for sensitive actions
  const [pendingSensitiveStart, setPendingSensitiveStart] =
    useState<ExecutionStartPayload | null>(null);
  const [confirmCancelOpen, setConfirmCancelOpen] = useState(false);
  const [confirmRetryOpen, setConfirmRetryOpen] = useState(false);
  const [executionPendingDelete, setExecutionPendingDelete] =
    useState<ExecutionSessionSummary | null>(null);
  const [confirmClearHistoryOpen, setConfirmClearHistoryOpen] = useState(false);

  const eligibleHistoryCount = useMemo(
    () => history.filter((item) => isTerminalDeletableStatus(item.status)).length,
    [history]
  );

  const effectiveTargetId = useMemo(() => {
    if (targetKind === "approved_plan") {
      return selectedPlanId || approvedPlans[0]?.id || "";
    }
    if (targetKind === "project") {
      return selectedProjectId || projects[0]?.id || "";
    }
    return selectedTaskId || tasks[0]?.id || "";
  }, [targetKind, selectedPlanId, approvedPlans, selectedProjectId, projects, selectedTaskId, tasks]);

  const togglePermission = (perm: ToolPermission) => {
    setPermissions((prev) =>
      prev.includes(perm) ? prev.filter((p) => p !== perm) : [...prev, perm]
    );
  };

  const buildStartPayload = (): ExecutionStartPayload | null => {
    if (!effectiveTargetId) {
      setFormError(
        targetKind === "approved_plan"
          ? "Select or approve a Planner session first before executing."
          : targetKind === "project"
            ? "Select an owned project with at least one task."
            : "Select an authorized task to execute."
      );
      return null;
    }

    const base: ExecutionStartPayload = {
      granted_permissions: permissions,
      human_approved: humanApproved,
      max_retries: maxRetries,
    };

    if (targetKind === "approved_plan") {
      base.planning_session_id = effectiveTargetId;
    } else if (targetKind === "project") {
      base.project_id = effectiveTargetId;
    } else {
      base.task_id = effectiveTargetId;
    }

    if (toolMode === "python_calculate") {
      base.task_overrides = [
        {
          tool_name: "python_calculate",
          tool_arguments: { expression: calcExpr.trim(), precision: 4 },
        },
      ];
    } else if (toolMode === "workspace_read_file") {
      base.task_overrides = [
        {
          tool_name: "workspace_read_file",
          tool_arguments: { relative_path: workspacePath.trim() },
        },
      ];
    } else if (toolMode === "workspace_write_file") {
      base.task_overrides = [
        {
          tool_name: "workspace_write_file",
          tool_arguments: {
            relative_path: workspacePath.trim(),
            content: writeContent,
            overwrite: true,
          },
          requires_human_approval: true,
        },
      ];
    }

    return base;
  };

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setFormError(null);
    const payload = buildStartPayload();
    if (!payload) {
      return;
    }

    // Require explicit confirmation modal when sensitive WRITE / human-approved action is configured
    if (permissions.includes("WRITE") || humanApproved || toolMode === "workspace_write_file") {
      setPendingSensitiveStart(payload);
      return;
    }

    await onStartExecution(payload);
  };

  const handleConfirmSensitiveStart = async () => {
    if (!pendingSensitiveStart) {
      return;
    }
    try {
      await onStartExecution(pendingSensitiveStart);
    } finally {
      setPendingSensitiveStart(null);
    }
  };

  const handleConfirmCancel = async () => {
    if (!activeExecution) {
      return;
    }
    try {
      await onCancelExecution(activeExecution.id);
    } finally {
      setConfirmCancelOpen(false);
    }
  };

  const handleConfirmRetry = async () => {
    if (!activeExecution) {
      return;
    }
    try {
      const payload: ExecutionRetryPayload =
        activeExecution.status === "AWAITING_APPROVAL" ? { human_approved: true } : {};
      await onRetryExecution(activeExecution.id, payload);
    } finally {
      setConfirmRetryOpen(false);
    }
  };

  const handleConfirmDeleteExecution = async () => {
    if (!executionPendingDelete) {
      return;
    }
    try {
      await onDeleteExecution(executionPendingDelete.id);
    } finally {
      setExecutionPendingDelete(null);
    }
  };

  const handleConfirmClearHistory = async () => {
    try {
      await onClearHistory();
    } finally {
      setConfirmClearHistoryOpen(false);
    }
  };

  const canCancel =
    activeExecution !== null &&
    (activeExecution.status === "QUEUED" ||
      activeExecution.status === "RUNNING" ||
      activeExecution.status === "AWAITING_APPROVAL");

  const canRetry =
    activeExecution !== null &&
    ((activeExecution.status === "FAILED" &&
      activeExecution.retry_count < activeExecution.max_retries) ||
      activeExecution.status === "AWAITING_APPROVAL" ||
      activeExecution.status === "QUEUED");

  return (
    <div className="space-y-8">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight text-white">
            Execution Agent Workspace
          </h2>
          <p className="text-sm text-slate-400">
            Execute approved plans or authorized project tasks using deterministic, allowlisted
            workspace tools with step attempts, audit logs, retry limits, and human approval gates.
          </p>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-4 text-sm text-rose-200">
          {error}
        </div>
      )}

      {/* Start Execution + Execution History */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <form
          onSubmit={(e) => void handleSubmit(e)}
          className="lg:col-span-2 rounded-2xl border border-slate-800 bg-slate-900/60 p-6 space-y-4"
        >
          <h3 className="text-sm font-semibold uppercase tracking-wider text-slate-300">
            1. Configure Authorized Execution
          </h3>

          {formError && (
            <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
              {formError}
            </div>
          )}

          {/* Target Type */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div className="space-y-1.5">
              <label htmlFor="exec-target-kind" className="block text-xs font-medium text-slate-300">
                Target Scope
              </label>
              <select
                id="exec-target-kind"
                value={targetKind}
                onChange={(e) => setTargetKind(e.target.value as TargetKind)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
              >
                <option value="approved_plan">Approved Planner Session</option>
                <option value="project">Owned Project Tasks</option>
                <option value="task">Single Authorized Task</option>
              </select>
            </div>

            <div className="space-y-1.5">
              <label htmlFor="exec-target-id" className="block text-xs font-medium text-slate-300">
                {targetKind === "approved_plan"
                  ? "Approved Plan"
                  : targetKind === "project"
                    ? "Project"
                    : "Task"}
              </label>
              {targetKind === "approved_plan" ? (
                <select
                  id="exec-target-id"
                  value={effectiveTargetId}
                  onChange={(e) => setSelectedPlanId(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
                >
                  {approvedPlans.length === 0 ? (
                    <option value="">No approved plans available</option>
                  ) : (
                    approvedPlans.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.plan_title} ({p.task_count} tasks)
                      </option>
                    ))
                  )}
                </select>
              ) : targetKind === "project" ? (
                <select
                  id="exec-target-id"
                  value={effectiveTargetId}
                  onChange={(e) => setSelectedProjectId(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
                >
                  {projects.length === 0 ? (
                    <option value="">No projects available</option>
                  ) : (
                    projects.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name} ({p.task_count} tasks)
                      </option>
                    ))
                  )}
                </select>
              ) : (
                <select
                  id="exec-target-id"
                  value={effectiveTargetId}
                  onChange={(e) => setSelectedTaskId(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
                >
                  {tasks.length === 0 ? (
                    <option value="">No tasks available</option>
                  ) : (
                    tasks.map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.title} ({t.status})
                      </option>
                    ))
                  )}
                </select>
              )}
            </div>
          </div>

          {/* Tool Mode & Retry Policy */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
            <div className="sm:col-span-2 space-y-1.5">
              <label htmlFor="exec-tool-mode" className="block text-xs font-medium text-slate-300">
                First-Task Safe Tool Mode
              </label>
              <select
                id="exec-tool-mode"
                value={toolMode}
                onChange={(e) => setToolMode(e.target.value as ToolOverrideMode)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
              >
                <option value="auto">Automatic deterministic JSON summary (Default)</option>
                <option value="python_calculate">python_calculate (Pure arithmetic AST)</option>
                <option value="workspace_read_file">workspace_read_file (Sandboxed read)</option>
                <option value="workspace_write_file">
                  workspace_write_file (Approval-gated write)
                </option>
              </select>
            </div>

            <div className="space-y-1.5">
              <label htmlFor="exec-max-retries" className="block text-xs font-medium text-slate-300">
                Max Retries (0–5)
              </label>
              <input
                id="exec-max-retries"
                type="number"
                min={0}
                max={5}
                value={maxRetries}
                onChange={(e) => setMaxRetries(Number.parseInt(e.target.value, 10) || 0)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
              />
            </div>
          </div>

          {toolMode === "python_calculate" && (
            <div className="space-y-1.5">
              <label htmlFor="exec-calc-expr" className="block text-xs font-medium text-slate-300">
                Arithmetic Expression
              </label>
              <input
                id="exec-calc-expr"
                type="text"
                value={calcExpr}
                onChange={(e) => setCalcExpr(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
              />
            </div>
          )}

          {(toolMode === "workspace_read_file" || toolMode === "workspace_write_file") && (
            <div className="space-y-3">
              <div className="space-y-1.5">
                <label htmlFor="exec-rel-path" className="block text-xs font-medium text-slate-300">
                  Relative Workspace Path (.txt, .md, .json, .csv, .log, .yaml)
                </label>
                <input
                  id="exec-rel-path"
                  type="text"
                  value={workspacePath}
                  onChange={(e) => setWorkspacePath(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
                />
              </div>
              {toolMode === "workspace_write_file" && (
                <div className="space-y-1.5">
                  <label
                    htmlFor="exec-write-content"
                    className="block text-xs font-medium text-slate-300"
                  >
                    File Content
                  </label>
                  <textarea
                    id="exec-write-content"
                    rows={3}
                    value={writeContent}
                    onChange={(e) => setWriteContent(e.target.value)}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
                  />
                </div>
              )}
            </div>
          )}

          {/* Permissions & Human Approval Gate */}
          <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-4 space-y-3">
            <div className="flex flex-wrap items-center gap-4">
              <span className="text-xs font-medium text-slate-300">Granted Tool Permissions:</span>
              {ALL_PERMISSIONS.map((perm) => (
                <label key={perm} className="inline-flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={permissions.includes(perm)}
                    onChange={() => togglePermission(perm)}
                    className="rounded border-slate-600 bg-slate-900 text-indigo-500 focus:ring-indigo-500"
                  />
                  {perm}
                </label>
              ))}
            </div>

            <label className="inline-flex items-center gap-2 text-xs text-amber-200 cursor-pointer">
              <input
                type="checkbox"
                checked={humanApproved}
                onChange={(e) => setHumanApproved(e.target.checked)}
                className="rounded border-slate-600 bg-slate-900 text-indigo-500 focus:ring-indigo-500"
              />
              Explicitly grant human approval for approval-gated tasks or workspace writes
            </label>
          </div>

          <div className="flex items-center justify-between pt-2">
            <p className="text-xs text-slate-400">
              Unapproved DRAFT/REJECTED plans and unsafe shell/path operations are strictly blocked.
            </p>
            <button
              type="submit"
              disabled={starting}
              className="rounded-lg bg-indigo-600 px-5 py-2.5 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50 cursor-pointer shrink-0"
            >
              {starting ? "Starting..." : "Start Execution"}
            </button>
          </div>
        </form>

        {/* Execution History Sidebar */}
        <aside className="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 space-y-4">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Execution History
              </h3>
              <span className="text-xs text-slate-500">{history.length} runs</span>
            </div>
            {eligibleHistoryCount > 0 && (
              <button
                type="button"
                onClick={() => setConfirmClearHistoryOpen(true)}
                disabled={historyLoading || clearingHistory || Boolean(deletingExecutionId)}
                className="rounded-md border border-rose-500/30 bg-rose-500/10 px-2.5 py-1 text-[11px] font-medium text-rose-300 hover:bg-rose-500/20 disabled:opacity-50 cursor-pointer"
              >
                {clearingHistory ? "Clearing..." : "Clear History"}
              </button>
            )}
          </div>

          {historyLoading ? (
            <div className="space-y-2">
              {Array.from({ length: 3 }).map((_, idx) => (
                <div
                  key={idx}
                  className="h-16 animate-pulse rounded-xl border border-slate-800 bg-slate-950/60"
                />
              ))}
            </div>
          ) : history.length === 0 ? (
            <p className="text-xs text-slate-500 py-6 text-center">
              No execution runs yet. Start an execution from an approved plan or authorized task.
            </p>
          ) : (
            <div className="space-y-2 max-h-96 overflow-y-auto pr-1">
              {history.map((item) => {
                const isSelected = activeExecution?.id === item.id;
                const isEligibleDelete = isTerminalDeletableStatus(item.status);
                const isDeletingThis = deletingExecutionId === item.id;
                return (
                  <div
                    key={item.id}
                    className={`flex items-start gap-2 rounded-xl border p-3 transition-colors ${
                      isSelected
                        ? "border-indigo-500/60 bg-indigo-500/10"
                        : "border-slate-800 bg-slate-950/60 hover:bg-slate-900"
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => void onSelectExecution(item.id)}
                      disabled={isDeletingThis || clearingHistory}
                      className="flex-1 min-w-0 text-left space-y-1.5 cursor-pointer disabled:opacity-50"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-medium text-white truncate">
                          {item.project_name ?? "Workspace Execution"}
                        </span>
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[10px] font-medium shrink-0 ${
                            EXEC_STATUS_BADGE[item.status]
                          }`}
                        >
                          {item.status}
                        </span>
                      </div>
                      <div className="flex items-center justify-between text-[11px] text-slate-400">
                        <span>
                          {item.completed_tasks}/{item.total_tasks} tasks
                        </span>
                        <span>
                          Retries {item.retry_count}/{item.max_retries}
                        </span>
                      </div>
                    </button>
                    {isEligibleDelete && (
                      <button
                        type="button"
                        onClick={() => setExecutionPendingDelete(item)}
                        disabled={Boolean(deletingExecutionId) || clearingHistory}
                        aria-label={`Delete execution ${item.project_name ?? item.id}`}
                        title="Delete execution record"
                        className="shrink-0 rounded-lg p-1.5 text-slate-400 hover:bg-rose-500/15 hover:text-rose-300 disabled:opacity-40 cursor-pointer transition-colors"
                      >
                        <svg
                          xmlns="http://www.w3.org/2000/svg"
                          viewBox="0 0 20 20"
                          fill="currentColor"
                          className="h-4 w-4"
                          aria-hidden="true"
                        >
                          <path
                            fillRule="evenodd"
                            d="M8.75 1A2.75 2.75 0 0 0 6 3.75v.443c-.795.077-1.584.176-2.365.298a.75.75 0 1 0 .23 1.482l.149-.022.841 10.518A2.75 2.75 0 0 0 7.596 19h4.807a2.75 2.75 0 0 0 2.742-2.53l.841-10.52.149.023a.75.75 0 0 0 .23-1.482A41.03 41.03 0 0 0 14 4.193V3.75A2.75 2.75 0 0 0 11.25 1h-2.5ZM10 4c.84 0 1.673.025 2.5.075V3.75c0-.69-.56-1.25-1.25-1.25h-2.5c-.69 0-1.25.56-1.25 1.25v.325C8.327 4.025 9.16 4 10 4ZM8.58 7.72a.75.75 0 0 0-1.5.06l.3 7.5a.75.75 0 1 0 1.5-.06l-.3-7.5Zm4.34.06a.75.75 0 1 0-1.5-.06l-.3 7.5a.75.75 0 1 0 1.5.06l.3-7.5Z"
                            clipRule="evenodd"
                          />
                        </svg>
                      </button>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </aside>
      </div>

      {/* Active Execution Workspace */}
      {activeExecution && (
        <section className="space-y-6">
          {/* Status Header + Controls */}
          <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-6 space-y-4">
            <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
              <div className="space-y-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={`rounded-full border px-2.5 py-0.5 text-xs font-medium ${
                      EXEC_STATUS_BADGE[activeExecution.status]
                    }`}
                  >
                    {activeExecution.status}
                  </span>
                  <span className="rounded-full border border-slate-700 bg-slate-800 px-2.5 py-0.5 text-xs text-slate-300">
                    Progress: {activeExecution.completed_tasks}/{activeExecution.total_tasks} tasks
                  </span>
                  <span className="rounded-full border border-slate-700 bg-slate-800 px-2.5 py-0.5 text-xs text-slate-300">
                    Retries: {activeExecution.retry_count}/{activeExecution.max_retries}
                  </span>
                  <span className="rounded-full border border-slate-700 bg-slate-950 px-2.5 py-0.5 text-xs text-slate-400">
                    Permissions: {activeExecution.granted_permissions.join(", ") || "None"}
                  </span>
                </div>
                <h3 className="text-lg font-semibold text-white">
                  {activeExecution.project_name ?? "Execution Session"}
                </h3>
                <p className="text-xs text-slate-400">
                  ID: {activeExecution.id}
                  {activeExecution.started_at
                    ? ` • Started: ${new Date(activeExecution.started_at).toLocaleString()}`
                    : ""}
                  {activeExecution.completed_at
                    ? ` • Completed: ${new Date(activeExecution.completed_at).toLocaleString()}`
                    : ""}
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-2.5">
                <button
                  type="button"
                  onClick={() => void onRefreshEvents(activeExecution.id)}
                  disabled={refreshingEvents}
                  className="rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50 cursor-pointer"
                >
                  {refreshingEvents ? "Refreshing..." : "Refresh Logs"}
                </button>

                {canCancel && (
                  <button
                    type="button"
                    onClick={() => setConfirmCancelOpen(true)}
                    disabled={cancelling}
                    className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3.5 py-2 text-xs font-medium text-rose-200 hover:bg-rose-500/20 disabled:opacity-50 cursor-pointer"
                  >
                    {cancelling ? "Cancelling..." : "Cancel Execution"}
                  </button>
                )}

                {canRetry && (
                  <button
                    type="button"
                    onClick={() => setConfirmRetryOpen(true)}
                    disabled={retrying}
                    className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50 cursor-pointer"
                  >
                    {retrying
                      ? "Retrying..."
                      : activeExecution.status === "AWAITING_APPROVAL"
                        ? "Approve & Resume"
                        : "Retry Execution"}
                  </button>
                )}
              </div>
            </div>

            {activeExecution.error_message && (
              <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-4 text-xs text-rose-200 space-y-1">
                <p className="font-semibold">Error Details</p>
                <p>{activeExecution.error_message}</p>
              </div>
            )}
          </div>

          {/* Task Timeline + Execution Logs */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            {/* Task Execution Timeline */}
            <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5 space-y-4">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Task Execution Timeline ({activeExecution.attempts.length} attempt records)
              </h4>

              {activeExecution.attempts.length === 0 ? (
                <p className="text-xs text-slate-500 py-4">No task attempts recorded yet.</p>
              ) : (
                <div className="space-y-3 max-h-96 overflow-y-auto pr-1">
                  {activeExecution.attempts.map((att) => (
                    <div
                      key={att.id}
                      className="rounded-xl border border-slate-800 bg-slate-950/70 p-3.5 space-y-2"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="min-w-0">
                          <span className="text-xs font-semibold text-white truncate block">
                            #{att.execution_order} {att.task_title}
                          </span>
                          <span className="text-[11px] text-slate-400">
                            Attempt {att.attempt_number}
                            {att.tool_name ? ` • Tool: ${att.tool_name}` : ""}
                          </span>
                        </div>
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[10px] font-medium shrink-0 ${
                            EXEC_STATUS_BADGE[att.status]
                          }`}
                        >
                          {att.status}
                        </span>
                      </div>

                      {att.error_message && (
                        <p className="text-xs text-rose-300">{att.error_message}</p>
                      )}

                      {Object.keys(att.tool_output).length > 0 && (
                        <pre className="rounded-lg border border-slate-800 bg-slate-900 p-2 text-[11px] text-slate-300 overflow-x-auto">
                          {JSON.stringify(att.tool_output, null, 2)}
                        </pre>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Execution Logs */}
            <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5 space-y-4">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Execution Logs ({activeExecution.events.length})
              </h4>

              {activeExecution.events.length === 0 ? (
                <p className="text-xs text-slate-500 py-4">No execution logs emitted yet.</p>
              ) : (
                <div className="space-y-2 max-h-96 overflow-y-auto pr-1 font-mono text-xs">
                  {activeExecution.events.map((ev) => (
                    <div
                      key={ev.id}
                      className="rounded-lg border border-slate-800 bg-slate-950/80 px-3 py-2 space-y-0.5"
                    >
                      <div className="flex items-center justify-between gap-2 text-[11px]">
                        <span
                          className={
                            ev.level === "ERROR"
                              ? "text-rose-400 font-semibold"
                              : ev.level === "WARNING"
                                ? "text-amber-300 font-semibold"
                                : "text-emerald-400 font-semibold"
                          }
                        >
                          #{ev.sequence_no} [{ev.level}] {ev.event_type}
                        </span>
                        <span className="text-slate-500">
                          {new Date(ev.created_at).toLocaleTimeString()}
                        </span>
                      </div>
                      <p className="text-slate-200">{ev.message}</p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* Structured Output & Tool Records */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5 space-y-3">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Structured Output Viewer
              </h4>
              <pre className="rounded-xl border border-slate-800 bg-slate-950 p-4 text-xs text-slate-200 overflow-x-auto max-h-80">
                {JSON.stringify(activeExecution.structured_output, null, 2)}
              </pre>
            </div>

            <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5 space-y-3">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Tool Execution Records ({activeExecution.tool_records.length})
              </h4>
              {activeExecution.tool_records.length === 0 ? (
                <p className="text-xs text-slate-500 py-4">No tool calls recorded yet.</p>
              ) : (
                <div className="space-y-2.5 max-h-80 overflow-y-auto pr-1">
                  {activeExecution.tool_records.map((rec) => (
                    <div
                      key={rec.id}
                      className="rounded-xl border border-slate-800 bg-slate-950/70 p-3 space-y-1.5 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-white">
                          {rec.tool_name} ({rec.permission})
                        </span>
                        <span
                          className={`text-[11px] font-medium ${
                            rec.success ? "text-emerald-300" : "text-rose-300"
                          }`}
                        >
                          {rec.success ? "SUCCESS" : "FAILED"} • {rec.duration_ms}ms
                        </span>
                      </div>
                      <p className="text-[11px] text-slate-400">
                        Approval required: {rec.requires_approval ? "Yes" : "No"} • Human approved:{" "}
                        {rec.human_approved ? "Yes" : "No"}
                      </p>
                      {rec.error_message && (
                        <p className="text-xs text-rose-300">{rec.error_message}</p>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </section>
      )}

      {/* Confirmation Dialogs */}
      <ConfirmDialog
        open={Boolean(pendingSensitiveStart)}
        title="Confirm Sensitive Execution"
        message="This execution includes WRITE permission or explicit human approval for guarded operations inside the sandboxed workspace. Proceed with execution?"
        confirmLabel="Confirm & Execute"
        submitting={starting}
        onCancel={() => setPendingSensitiveStart(null)}
        onConfirm={() => void handleConfirmSensitiveStart()}
      />

      <ConfirmDialog
        open={confirmCancelOpen}
        title="Cancel Execution Session"
        message="Cancel this execution session? Any remaining tasks will not run."
        confirmLabel="Cancel Execution"
        submitting={cancelling}
        onCancel={() => setConfirmCancelOpen(false)}
        onConfirm={() => void handleConfirmCancel()}
      />

      <ConfirmDialog
        open={confirmRetryOpen}
        title={
          activeExecution?.status === "AWAITING_APPROVAL"
            ? "Approve & Resume Execution"
            : "Retry Execution Session"
        }
        message={
          activeExecution?.status === "AWAITING_APPROVAL"
            ? "Grant explicit human approval and resume execution for this session?"
            : `Start retry attempt ${(activeExecution?.retry_count ?? 0) + 1} of ${activeExecution?.max_retries ?? 0}?`
        }
        confirmLabel={
          activeExecution?.status === "AWAITING_APPROVAL" ? "Approve & Resume" : "Retry Execution"
        }
        submitting={retrying}
        onCancel={() => setConfirmRetryOpen(false)}
        onConfirm={() => void handleConfirmRetry()}
      />

      <ConfirmDialog
        open={Boolean(executionPendingDelete)}
        title="Delete Execution Record"
        message={
          executionPendingDelete
            ? `Delete execution record for "${executionPendingDelete.project_name ?? "Workspace Execution"}" (${executionPendingDelete.status}) and its task attempts, logs, and tool records? Your Projects, Tasks, Plans, and Research reports will remain untouched.`
            : ""
        }
        confirmLabel="Delete Execution"
        submitting={Boolean(
          executionPendingDelete && deletingExecutionId === executionPendingDelete.id
        )}
        onCancel={() => setExecutionPendingDelete(null)}
        onConfirm={() => void handleConfirmDeleteExecution()}
      />

      <ConfirmDialog
        open={confirmClearHistoryOpen}
        title="Clear Execution History"
        message={`Delete ${eligibleHistoryCount} completed/failed/cancelled execution record(s) from your history? Any active/running executions, Projects, Tasks, Plans, and Research reports will remain untouched.`}
        confirmLabel="Clear History"
        submitting={clearingHistory}
        onCancel={() => setConfirmClearHistoryOpen(false)}
        onConfirm={() => void handleConfirmClearHistory()}
      />
    </div>
  );
}

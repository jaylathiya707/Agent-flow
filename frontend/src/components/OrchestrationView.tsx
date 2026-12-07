import { useMemo, useState, type FormEvent } from "react";
import { ConfirmDialog } from "./ConfirmDialog";
import type {
  ToolPermission,
  WorkflowApprovePayload,
  WorkflowRun,
  WorkflowRunSummary,
  WorkflowStartPayload,
  WorkflowStatus,
} from "../types/api";

interface OrchestrationViewProps {
  activeWorkflow: WorkflowRun | null;
  history: WorkflowRunSummary[];
  historyLoading: boolean;
  starting: boolean;
  approving: boolean;
  rejecting: boolean;
  resuming: boolean;
  cancelling: boolean;
  deletingWorkflowId: string | null;
  clearingHistory: boolean;
  error: string | null;
  onStartWorkflow: (payload: WorkflowStartPayload) => Promise<void>;
  onSelectWorkflow: (workflowId: string) => Promise<void>;
  onApproveWorkflow: (workflowId: string, payload?: WorkflowApprovePayload) => Promise<void>;
  onRejectWorkflow: (workflowId: string, reason?: string) => Promise<void>;
  onResumeWorkflow: (workflowId: string) => Promise<void>;
  onCancelWorkflow: (workflowId: string) => Promise<void>;
  onDeleteWorkflow: (workflowId: string) => Promise<void>;
  onClearHistory: () => Promise<void>;
  onOpenApprovedProject: (projectId: string) => void;
}

const isTerminalDeletableWorkflowStatus = (status: WorkflowStatus): boolean =>
  status === "COMPLETED" ||
  status === "FAILED" ||
  status === "REJECTED" ||
  status === "CANCELLED";

const WORKFLOW_STATUS_BADGE: Record<WorkflowStatus, string> = {
  PENDING: "border-slate-600 bg-slate-800 text-slate-200",
  RUNNING: "border-sky-500/30 bg-sky-500/10 text-sky-300",
  AWAITING_APPROVAL: "border-purple-500/30 bg-purple-500/10 text-purple-200",
  APPROVED: "border-indigo-500/30 bg-indigo-500/10 text-indigo-200",
  REJECTED: "border-rose-500/30 bg-rose-500/10 text-rose-300",
  COMPLETED: "border-emerald-500/30 bg-emerald-500/10 text-emerald-300",
  FAILED: "border-rose-500/30 bg-rose-500/10 text-rose-300",
  CANCELLED: "border-amber-500/30 bg-amber-500/10 text-amber-200",
};

const PIPELINE_STAGES: Array<{ key: string; label: string }> = [
  { key: "INPUT_VALIDATION", label: "1. Input Validation" },
  { key: "RESEARCH", label: "2. Research Agent" },
  { key: "PLANNING", label: "3. Planner Agent" },
  { key: "PLAN_VALIDATION", label: "4. Plan Validation" },
  { key: "HUMAN_APPROVAL", label: "5. Human Approval" },
  { key: "EXECUTION", label: "6. Execution Agent" },
  { key: "RESULT_VERIFICATION", label: "7. Verification" },
  { key: "FINAL_RESPONSE", label: "8. Final Result" },
];

const ALL_PERMISSIONS: ToolPermission[] = ["COMPUTE", "TRANSFORM", "READ", "WRITE"];

export function OrchestrationView({
  activeWorkflow,
  history,
  historyLoading,
  starting,
  approving,
  rejecting,
  resuming,
  cancelling,
  deletingWorkflowId,
  clearingHistory,
  error,
  onStartWorkflow,
  onSelectWorkflow,
  onApproveWorkflow,
  onRejectWorkflow,
  onResumeWorkflow,
  onCancelWorkflow,
  onDeleteWorkflow,
  onClearHistory,
  onOpenApprovedProject,
}: OrchestrationViewProps) {
  const [goal, setGoal] = useState("");
  const [constraints, setConstraints] = useState("");
  const [preferredStack, setPreferredStack] = useState("");
  const [maxTasks, setMaxTasks] = useState(6);
  const [maxRetries, setMaxRetries] = useState(2);
  const [permissions, setPermissions] = useState<ToolPermission[]>([
    "COMPUTE",
    "TRANSFORM",
    "READ",
  ]);
  const [formError, setFormError] = useState<string | null>(null);
  const [rejectReason, setRejectReason] = useState("");

  // Confirm dialogs
  const [confirmApproveOpen, setConfirmApproveOpen] = useState(false);
  const [confirmRejectOpen, setConfirmRejectOpen] = useState(false);
  const [confirmCancelOpen, setConfirmCancelOpen] = useState(false);
  const [workflowPendingDelete, setWorkflowPendingDelete] =
    useState<WorkflowRunSummary | null>(null);
  const [confirmClearHistoryOpen, setConfirmClearHistoryOpen] = useState(false);

  const eligibleHistoryCount = useMemo(
    () =>
      history.filter((item) => isTerminalDeletableWorkflowStatus(item.workflow_status)).length,
    [history]
  );

  const togglePermission = (perm: ToolPermission) => {
    setPermissions((prev) =>
      prev.includes(perm) ? prev.filter((p) => p !== perm) : [...prev, perm]
    );
  };

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const trimmed = goal.trim();
    if (trimmed.length < 10) {
      setFormError("Please enter a project goal of at least 10 characters.");
      return;
    }
    setFormError(null);
    await onStartWorkflow({
      goal: trimmed,
      constraints: constraints.trim() || null,
      preferred_tech_stack: preferredStack.trim() || null,
      max_tasks: maxTasks,
      max_retries: maxRetries,
      granted_permissions: permissions,
    });
  };

  const completedStagesSet = new Set(
    (activeWorkflow?.stage_history ?? [])
      .filter((entry) => entry.status === "COMPLETED" || entry.status === "APPROVED" || entry.status === "SUCCEEDED")
      .map((entry) => entry.stage)
  );

  const canApproveOrReject = activeWorkflow?.workflow_status === "AWAITING_APPROVAL";
  const canResume =
    activeWorkflow?.workflow_status === "APPROVED" ||
    (activeWorkflow?.workflow_status === "FAILED" &&
      activeWorkflow.execution_session_id !== null &&
      activeWorkflow.retry_count < activeWorkflow.max_retries);
  const canCancel =
    activeWorkflow !== null &&
    (activeWorkflow.workflow_status === "PENDING" ||
      activeWorkflow.workflow_status === "RUNNING" ||
      activeWorkflow.workflow_status === "AWAITING_APPROVAL" ||
      activeWorkflow.workflow_status === "APPROVED");

  return (
    <div className="space-y-8">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight text-white">
            Multi-Agent LangGraph Orchestration
          </h2>
          <p className="text-sm text-slate-400">
            Coordinate Research → Planner → Human Approval → Execution → Result Verification with
            checkpointed pause/resume and strict ownership safety.
          </p>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-4 text-sm text-rose-200">
          {error}
        </div>
      )}

      {/* Workflow Creation Form + History Sidebar */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <form
          onSubmit={(e) => void handleSubmit(e)}
          className="lg:col-span-2 rounded-2xl border border-slate-800 bg-slate-900/60 p-6 space-y-4"
        >
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-semibold uppercase tracking-wider text-slate-300">
              1. Launch Multi-Agent Workflow
            </h3>
            <button
              type="button"
              onClick={() =>
                setGoal(
                  "Build an e-commerce website with user authentication, product management, shopping cart and admin dashboard."
                )
              }
              className="text-xs text-indigo-400 hover:text-indigo-300 cursor-pointer"
            >
              Load example goal
            </button>
          </div>

          {formError && (
            <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
              {formError}
            </div>
          )}

          <div className="space-y-1.5">
            <label htmlFor="wf-goal" className="block text-xs font-medium text-slate-300">
              Project Objective <span className="text-rose-400">*</span>
            </label>
            <textarea
              id="wf-goal"
              rows={3}
              maxLength={2000}
              value={goal}
              onChange={(e) => setGoal(e.target.value)}
              placeholder="Describe the project objective to research, plan, review, and execute..."
              className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3.5 py-2.5 text-sm text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
            />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-4 gap-4">
            <div className="sm:col-span-1 space-y-1.5">
              <label htmlFor="wf-stack" className="block text-xs font-medium text-slate-300">
                Preferred Stack
              </label>
              <input
                id="wf-stack"
                type="text"
                value={preferredStack}
                onChange={(e) => setPreferredStack(e.target.value)}
                placeholder="React, FastAPI"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>
            <div className="sm:col-span-1 space-y-1.5">
              <label htmlFor="wf-constraints" className="block text-xs font-medium text-slate-300">
                Constraints
              </label>
              <input
                id="wf-constraints"
                type="text"
                value={constraints}
                onChange={(e) => setConstraints(e.target.value)}
                placeholder="MVP in 4 weeks"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>
            <div className="space-y-1.5">
              <label htmlFor="wf-max-tasks" className="block text-xs font-medium text-slate-300">
                Max Tasks
              </label>
              <input
                id="wf-max-tasks"
                type="number"
                min={1}
                max={30}
                value={maxTasks}
                onChange={(e) => setMaxTasks(Number.parseInt(e.target.value, 10) || 6)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
              />
            </div>
            <div className="space-y-1.5">
              <label htmlFor="wf-max-retries" className="block text-xs font-medium text-slate-300">
                Max Retries
              </label>
              <input
                id="wf-max-retries"
                type="number"
                min={0}
                max={5}
                value={maxRetries}
                onChange={(e) => setMaxRetries(Number.parseInt(e.target.value, 10) || 0)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-4 pt-1">
            <div className="flex flex-wrap items-center gap-3 text-xs text-slate-300">
              <span className="font-medium text-slate-400">Tool Permissions:</span>
              {ALL_PERMISSIONS.map((perm) => (
                <label key={perm} className="inline-flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={permissions.includes(perm)}
                    onChange={() => togglePermission(perm)}
                    className="rounded border-slate-600 bg-slate-900 text-indigo-500"
                  />
                  {perm}
                </label>
              ))}
            </div>
            <button
              type="submit"
              disabled={starting}
              className="rounded-lg bg-indigo-600 px-5 py-2.5 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50 cursor-pointer shrink-0"
            >
              {starting ? "Starting Workflow..." : "Start Orchestration"}
            </button>
          </div>
        </form>

        {/* Workflow History Sidebar */}
        <aside className="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 space-y-4">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Workflow History
              </h3>
              <span className="text-xs text-slate-500">{history.length} runs</span>
            </div>
            {eligibleHistoryCount > 0 && (
              <button
                type="button"
                onClick={() => setConfirmClearHistoryOpen(true)}
                disabled={historyLoading || clearingHistory || Boolean(deletingWorkflowId)}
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
              No workflows started yet. Launch a workflow to coordinate all agents end-to-end.
            </p>
          ) : (
            <div className="space-y-2 max-h-80 overflow-y-auto pr-1">
              {history.map((item) => {
                const isSelected = activeWorkflow?.id === item.id;
                const isEligibleDelete = isTerminalDeletableWorkflowStatus(item.workflow_status);
                const isDeletingThis = deletingWorkflowId === item.id;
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
                      onClick={() => void onSelectWorkflow(item.id)}
                      disabled={isDeletingThis || clearingHistory}
                      className="flex-1 min-w-0 text-left space-y-1.5 cursor-pointer disabled:opacity-50"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-medium text-white truncate">
                          {item.original_goal}
                        </span>
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[10px] font-medium shrink-0 ${
                            WORKFLOW_STATUS_BADGE[item.workflow_status]
                          }`}
                        >
                          {item.workflow_status}
                        </span>
                      </div>
                      <div className="flex items-center justify-between text-[11px] text-slate-400">
                        <span>Stage: {item.current_stage}</span>
                        <span>
                          Retries {item.retry_count}/{item.max_retries}
                        </span>
                      </div>
                    </button>
                    {isEligibleDelete && (
                      <button
                        type="button"
                        onClick={() => setWorkflowPendingDelete(item)}
                        disabled={Boolean(deletingWorkflowId) || clearingHistory}
                        aria-label={`Delete workflow ${item.original_goal}`}
                        title="Delete workflow history entry"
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

      {/* Active Workflow Workspace */}
      {activeWorkflow && (
        <section className="space-y-6">
          {/* Status & HITL Controls Card */}
          <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-6 space-y-5">
            <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
              <div className="space-y-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={`rounded-full border px-2.5 py-0.5 text-xs font-medium ${
                      WORKFLOW_STATUS_BADGE[activeWorkflow.workflow_status]
                    }`}
                  >
                    {activeWorkflow.workflow_status}
                  </span>
                  <span className="rounded-full border border-slate-700 bg-slate-800 px-2.5 py-0.5 text-xs text-slate-300">
                    Stage: {activeWorkflow.current_stage}
                  </span>
                  <span className="rounded-full border border-slate-700 bg-slate-950 px-2.5 py-0.5 text-xs text-slate-300">
                    Retries: {activeWorkflow.retry_count}/{activeWorkflow.max_retries}
                  </span>
                  {activeWorkflow.approved_project_id && (
                    <button
                      type="button"
                      onClick={() =>
                        onOpenApprovedProject(activeWorkflow.approved_project_id!)
                      }
                      className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 text-xs font-medium text-emerald-300 hover:bg-emerald-500/20 cursor-pointer"
                    >
                      Open Approved Project →
                    </button>
                  )}
                </div>
                <h3 className="text-lg font-semibold text-white">{activeWorkflow.original_goal}</h3>
                <p className="text-xs text-slate-400">Workflow ID: {activeWorkflow.id}</p>
              </div>

              <div className="flex flex-wrap items-center gap-2.5">
                {canApproveOrReject && (
                  <>
                    <button
                      type="button"
                      onClick={() => setConfirmApproveOpen(true)}
                      disabled={approving}
                      className="rounded-lg bg-emerald-600 px-4 py-2 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-50 cursor-pointer"
                    >
                      {approving ? "Approving..." : "Approve Plan"}
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmRejectOpen(true)}
                      disabled={rejecting}
                      className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-4 py-2 text-xs font-medium text-rose-200 hover:bg-rose-500/20 disabled:opacity-50 cursor-pointer"
                    >
                      {rejecting ? "Rejecting..." : "Reject Plan"}
                    </button>
                  </>
                )}

                {canResume && (
                  <button
                    type="button"
                    onClick={() => void onResumeWorkflow(activeWorkflow.id)}
                    disabled={resuming}
                    className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50 cursor-pointer"
                  >
                    {resuming
                      ? "Running..."
                      : activeWorkflow.workflow_status === "FAILED"
                        ? "Retry Execution Stage"
                        : "Resume Execution →"}
                  </button>
                )}

                {canCancel && (
                  <button
                    type="button"
                    onClick={() => setConfirmCancelOpen(true)}
                    disabled={cancelling}
                    className="rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50 cursor-pointer"
                  >
                    {cancelling ? "Cancelling..." : "Cancel Workflow"}
                  </button>
                )}
              </div>
            </div>

            {/* 8-Stage Pipeline Progress Strip */}
            <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-8 gap-2 pt-2">
              {PIPELINE_STAGES.map((stage) => {
                const isCurrent = activeWorkflow.current_stage === stage.key;
                const isDone = completedStagesSet.has(stage.key);
                return (
                  <div
                    key={stage.key}
                    className={`rounded-lg border px-2.5 py-2 text-[11px] font-medium ${
                      isCurrent
                        ? "border-indigo-500/60 bg-indigo-500/15 text-indigo-200"
                        : isDone
                          ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                          : "border-slate-800 bg-slate-950/60 text-slate-500"
                    }`}
                  >
                    {stage.label}
                  </div>
                );
              })}
            </div>

            {activeWorkflow.errors.length > 0 && (
              <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-4 space-y-1 text-xs text-rose-200">
                <p className="font-semibold">Workflow Errors</p>
                <ul className="list-disc list-inside space-y-0.5">
                  {activeWorkflow.errors.map((errMsg, idx) => (
                    <li key={idx}>{errMsg}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>

          {/* Research, Plan, & Execution Summaries */}
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
            <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5 space-y-2">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Research Agent Summary
              </h4>
              {activeWorkflow.research_summary ? (
                <div className="space-y-1.5 text-xs text-slate-300">
                  <p className="font-semibold text-white">
                    {String(activeWorkflow.research_summary.report_title ?? "")}
                  </p>
                  <p className="text-indigo-300">
                    Domain: {String(activeWorkflow.research_summary.domain ?? "N/A")}
                  </p>
                  <p className="leading-relaxed text-slate-400">
                    {String(activeWorkflow.research_summary.executive_summary ?? "")}
                  </p>
                </div>
              ) : (
                <p className="text-xs text-slate-500">Research has not run yet.</p>
              )}
            </div>

            <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5 space-y-2">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Planner Agent Summary
              </h4>
              {activeWorkflow.plan_summary ? (
                <div className="space-y-1.5 text-xs text-slate-300">
                  <p className="font-semibold text-white">
                    {String(activeWorkflow.plan_summary.plan_title ?? "")}
                  </p>
                  <p className="text-indigo-300">
                    Status: {String(activeWorkflow.plan_summary.status ?? "DRAFT")} •{" "}
                    {String(activeWorkflow.plan_summary.task_count ?? 0)} tasks (~
                    {String(activeWorkflow.plan_summary.total_estimated_hours ?? 0)}h)
                  </p>
                  <p className="leading-relaxed text-slate-400">
                    {String(activeWorkflow.plan_summary.plan_summary ?? "")}
                  </p>
                </div>
              ) : (
                <p className="text-xs text-slate-500">Planner has not generated a plan yet.</p>
              )}
            </div>

            <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5 space-y-2">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Execution Progress
              </h4>
              {activeWorkflow.execution_summary ? (
                <div className="space-y-1.5 text-xs text-slate-300">
                  <p className="font-semibold text-white">
                    Status: {String(activeWorkflow.execution_summary.status ?? "")}
                  </p>
                  <p className="text-emerald-300">
                    Tasks: {String(activeWorkflow.execution_summary.completed_tasks ?? 0)}/
                    {String(activeWorkflow.execution_summary.total_tasks ?? 0)} completed
                  </p>
                  <p className="text-slate-400">
                    Retries: {String(activeWorkflow.execution_summary.retry_count ?? 0)}/
                    {String(activeWorkflow.execution_summary.max_retries ?? 0)}
                  </p>
                </div>
              ) : (
                <p className="text-xs text-slate-500">
                  Execution starts only after explicit human plan approval and resume.
                </p>
              )}
            </div>
          </div>

          {/* Stage Timeline & Final Result */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5 space-y-3">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Stage Timeline & Agent Logs ({activeWorkflow.stage_history.length})
              </h4>
              <div className="space-y-2 max-h-80 overflow-y-auto pr-1">
                {activeWorkflow.stage_history.map((entry, idx) => (
                  <div
                    key={idx}
                    className="rounded-lg border border-slate-800 bg-slate-950/70 px-3 py-2 text-xs space-y-0.5"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-indigo-300">
                        {entry.stage} [{entry.status}]
                      </span>
                      <span className="text-[11px] text-slate-500">
                        {new Date(entry.timestamp).toLocaleTimeString()}
                      </span>
                    </div>
                    <p className="text-slate-300">{entry.message}</p>
                  </div>
                ))}
              </div>
            </div>

            <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5 space-y-3">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Final Workflow Result
              </h4>
              <pre className="rounded-xl border border-slate-800 bg-slate-950 p-4 text-xs text-slate-200 overflow-x-auto max-h-80">
                {JSON.stringify(activeWorkflow.final_result, null, 2)}
              </pre>
            </div>
          </div>
        </section>
      )}

      {/* Confirm Dialogs */}
      <ConfirmDialog
        open={confirmApproveOpen}
        title="Approve Plan in Workflow"
        message="Approve and revalidate this draft plan to materialize Project & Task records? Afterward you can resume execution."
        confirmLabel="Approve Plan"
        submitting={approving}
        onCancel={() => setConfirmApproveOpen(false)}
        onConfirm={() => {
          if (activeWorkflow) {
            void onApproveWorkflow(activeWorkflow.id).finally(() =>
              setConfirmApproveOpen(false)
            );
          }
        }}
      />

      <ConfirmDialog
        open={confirmRejectOpen}
        title="Reject Workflow Plan"
        message={`Reject this draft plan${rejectReason.trim() ? ` (${rejectReason.trim()})` : ""}? Execution will be prevented.`}
        confirmLabel="Reject Plan"
        submitting={rejecting}
        onCancel={() => {
          setConfirmRejectOpen(false);
          setRejectReason("");
        }}
        onConfirm={() => {
          if (activeWorkflow) {
            void onRejectWorkflow(
              activeWorkflow.id,
              rejectReason.trim() || "Rejected by user during workflow approval."
            ).finally(() => {
              setConfirmRejectOpen(false);
              setRejectReason("");
            });
          }
        }}
      />

      <ConfirmDialog
        open={confirmCancelOpen}
        title="Cancel Orchestration Workflow"
        message="Cancel this workflow? Any active stages or pending execution will stop cleanly."
        confirmLabel="Cancel Workflow"
        submitting={cancelling}
        onCancel={() => setConfirmCancelOpen(false)}
        onConfirm={() => {
          if (activeWorkflow) {
            void onCancelWorkflow(activeWorkflow.id).finally(() =>
              setConfirmCancelOpen(false)
            );
          }
        }}
      />

      <ConfirmDialog
        open={Boolean(workflowPendingDelete)}
        title="Delete Workflow History"
        message={
          workflowPendingDelete
            ? `Delete workflow "${workflowPendingDelete.original_goal}" (${workflowPendingDelete.workflow_status}) and its LangGraph checkpoints? Linked Projects, Tasks, Research reports, Plans, and Executions will remain untouched.`
            : ""
        }
        confirmLabel="Delete Workflow"
        submitting={Boolean(
          workflowPendingDelete && deletingWorkflowId === workflowPendingDelete.id
        )}
        onCancel={() => setWorkflowPendingDelete(null)}
        onConfirm={() => {
          if (workflowPendingDelete) {
            void onDeleteWorkflow(workflowPendingDelete.id).finally(() =>
              setWorkflowPendingDelete(null)
            );
          }
        }}
      />

      <ConfirmDialog
        open={confirmClearHistoryOpen}
        title="Clear Workflow History"
        message={`Delete ${eligibleHistoryCount} terminal workflow(s) (COMPLETED, FAILED, REJECTED, CANCELLED) and their LangGraph checkpoints? Active or awaiting-approval workflows, Projects, Tasks, Research, Plans, and Executions will remain untouched.`}
        confirmLabel="Clear History"
        submitting={clearingHistory}
        onCancel={() => setConfirmClearHistoryOpen(false)}
        onConfirm={() => {
          void onClearHistory().finally(() => setConfirmClearHistoryOpen(false));
        }}
      />
    </div>
  );
}

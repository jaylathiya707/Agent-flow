import { useEffect, useState, type FormEvent } from "react";
import { ConfirmDialog } from "./ConfirmDialog";
import type {
  PlanApprovePayload,
  PlanValidationReport,
  PlannerGeneratePayload,
  PlannerTask,
  PlanningSession,
  PlanningSessionSummary,
  ResearchReport,
  TaskPriority,
} from "../types/api";

interface PlannerViewProps {
  activePlan: PlanningSession | null;
  history: PlanningSessionSummary[];
  linkedResearch: ResearchReport | null;
  historyLoading: boolean;
  generating: boolean;
  validating: boolean;
  approving: boolean;
  rejecting: boolean;
  deletingPlanId: string | null;
  clearingHistory: boolean;
  error: string | null;
  onGenerate: (payload: PlannerGeneratePayload) => Promise<void>;
  onSelectPlan: (planId: string) => Promise<void>;
  onValidateDraft: (
    plan: PlanningSession,
    editedTitle: string,
    editedSummary: string,
    editedTasks: PlannerTask[]
  ) => Promise<PlanValidationReport | null>;
  onApprove: (planId: string, payload: PlanApprovePayload) => Promise<void>;
  onReject: (planId: string, reason?: string) => Promise<void>;
  onDeletePlan: (planId: string) => Promise<void>;
  onClearHistory: () => Promise<void>;
  onClearLinkedResearch: () => void;
  onOpenApprovedProject: (projectId: string) => void;
}

const PRIORITY_BADGE: Record<TaskPriority, string> = {
  LOW: "border-slate-700 bg-slate-800 text-slate-300",
  MEDIUM: "border-sky-500/30 bg-sky-500/10 text-sky-300",
  HIGH: "border-amber-500/30 bg-amber-500/10 text-amber-300",
  URGENT: "border-rose-500/30 bg-rose-500/10 text-rose-300",
};

const PLAN_STATUS_BADGE: Record<PlanningSession["status"], string> = {
  DRAFT: "border-amber-500/30 bg-amber-500/10 text-amber-200",
  APPROVED: "border-emerald-500/30 bg-emerald-500/10 text-emerald-300",
  REJECTED: "border-rose-500/30 bg-rose-500/10 text-rose-300",
};

export function PlannerView({
  activePlan,
  history,
  linkedResearch,
  historyLoading,
  generating,
  validating,
  approving,
  rejecting,
  deletingPlanId,
  clearingHistory,
  error,
  onGenerate,
  onSelectPlan,
  onValidateDraft,
  onApprove,
  onReject,
  onDeletePlan,
  onClearHistory,
  onClearLinkedResearch,
  onOpenApprovedProject,
}: PlannerViewProps) {
  // Goal input form
  const [goal, setGoal] = useState("");
  const [constraints, setConstraints] = useState("");
  const [preferredStack, setPreferredStack] = useState("");
  const [maxTasksInput, setMaxTasksInput] = useState("10");
  const [formError, setFormError] = useState<string | null>(null);

  // Editable draft state
  const [editedTitle, setEditedTitle] = useState("");
  const [editedSummary, setEditedSummary] = useState("");
  const [editedTasks, setEditedTasks] = useState<PlannerTask[]>([]);
  const [editingTaskId, setEditingTaskId] = useState<string | null>(null);
  const [validationReport, setValidationReport] = useState<PlanValidationReport | null>(null);

  // Confirmation dialogs
  const [confirmApproveOpen, setConfirmApproveOpen] = useState(false);
  const [confirmRejectOpen, setConfirmRejectOpen] = useState(false);
  const [planPendingDelete, setPlanPendingDelete] =
    useState<PlanningSessionSummary | null>(null);
  const [confirmClearHistoryOpen, setConfirmClearHistoryOpen] = useState(false);

  useEffect(() => {
    if (!activePlan) {
      setEditedTitle("");
      setEditedSummary("");
      setEditedTasks([]);
      setEditingTaskId(null);
      setValidationReport(null);
      return;
    }
    setEditedTitle(activePlan.plan_title);
    setEditedSummary(activePlan.plan_summary);
    setEditedTasks(activePlan.tasks.map((t) => ({ ...t, dependencies: [...t.dependencies] })));
    setEditingTaskId(null);
    setValidationReport(null);
  }, [activePlan]);

  useEffect(() => {
    if (!linkedResearch) {
      return;
    }
    setGoal(linkedResearch.goal);
    setConstraints(linkedResearch.constraints ?? "");
    setPreferredStack(linkedResearch.preferred_tech_stack ?? "");
  }, [linkedResearch]);

  const handleGenerateSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const trimmed = goal.trim();
    if (trimmed.length < 10) {
      setFormError("Please enter a goal of at least 10 characters.");
      return;
    }
    const parsedMaxTasks = Number.parseInt(maxTasksInput, 10);
    if (Number.isNaN(parsedMaxTasks) || parsedMaxTasks < 1 || parsedMaxTasks > 30) {
      setFormError("Max tasks must be a whole number between 1 and 30.");
      return;
    }
    setFormError(null);
    await onGenerate({
      goal: trimmed,
      constraints: constraints.trim() || null,
      preferred_tech_stack: preferredStack.trim() || null,
      max_tasks: parsedMaxTasks,
      research_report_id: linkedResearch?.id ?? null,
    });
  };

  const handleRegenerate = async () => {
    if (!activePlan) {
      return;
    }
    setGoal(activePlan.goal);
    setConstraints(activePlan.constraints ?? "");
    setPreferredStack(activePlan.preferred_tech_stack ?? "");
    setMaxTasksInput(String(activePlan.max_tasks));
    await onGenerate({
      goal: activePlan.goal,
      constraints: activePlan.constraints,
      preferred_tech_stack: activePlan.preferred_tech_stack,
      max_tasks: activePlan.max_tasks,
    });
  };

  const updateDraftTask = (tempId: string, patch: Partial<PlannerTask>) => {
    setEditedTasks((prev) =>
      prev.map((task) => (task.temp_id === tempId ? { ...task, ...patch } : task))
    );
    setValidationReport(null);
  };

  const handleToggleDependency = (taskTempId: string, depTempId: string) => {
    setEditedTasks((prev) =>
      prev.map((task) => {
        if (task.temp_id !== taskTempId) {
          return task;
        }
        const exists = task.dependencies.includes(depTempId);
        return {
          ...task,
          dependencies: exists
            ? task.dependencies.filter((d) => d !== depTempId)
            : [...task.dependencies, depTempId],
        };
      })
    );
    setValidationReport(null);
  };

  const handleValidateClick = async () => {
    if (!activePlan) {
      return;
    }
    const report = await onValidateDraft(activePlan, editedTitle, editedSummary, editedTasks);
    if (report) {
      setValidationReport(report);
    }
  };

  const handleConfirmApprove = async () => {
    if (!activePlan) {
      return;
    }
    const report = await onValidateDraft(activePlan, editedTitle, editedSummary, editedTasks);
    if (report && !report.is_valid) {
      setValidationReport(report);
      setConfirmApproveOpen(false);
      return;
    }

    await onApprove(activePlan.id, {
      project_name: editedTitle.trim() || activePlan.plan_title,
      project_description: editedSummary.trim() || activePlan.plan_summary,
      tasks: editedTasks.map((t) => ({
        temp_id: t.temp_id,
        title: t.title,
        description: t.description,
        priority: t.priority,
        estimated_hours: Number(t.estimated_hours) || 1,
        milestone_key: t.milestone_key || "M1",
        dependencies: t.dependencies,
        execution_order: t.execution_order,
        requires_human_approval: t.requires_human_approval,
        subtasks: t.subtasks,
      })),
    });
    setConfirmApproveOpen(false);
  };

  const handleConfirmReject = async () => {
    if (!activePlan) {
      return;
    }
    await onReject(activePlan.id, "Rejected by user during plan review.");
    setConfirmRejectOpen(false);
  };

  const handleConfirmDeletePlan = async () => {
    if (!planPendingDelete) {
      return;
    }
    try {
      await onDeletePlan(planPendingDelete.id);
    } finally {
      setPlanPendingDelete(null);
    }
  };

  const handleConfirmClearHistory = async () => {
    try {
      await onClearHistory();
    } finally {
      setConfirmClearHistoryOpen(false);
    }
  };

  const totalDraftHours = editedTasks.reduce(
    (acc, item) => acc + (Number(item.estimated_hours) > 0 ? Number(item.estimated_hours) : 0),
    0
  );
  const isDraft = activePlan?.status === "DRAFT";
  const taskTitleByTempId = new Map(editedTasks.map((t) => [t.temp_id, t.title]));

  return (
    <div className="space-y-8">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight text-white">
            Intelligent Planner Agent
          </h2>
          <p className="text-sm text-slate-400">
            Turn a natural-language objective into a validated DAG execution plan before
            creating any Project or Task records.
          </p>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-4 text-sm text-rose-200">
          {error}
        </div>
      )}

      {/* Goal Input + Saved History */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <form
          onSubmit={(e) => void handleGenerateSubmit(e)}
          className="lg:col-span-2 rounded-2xl border border-slate-800 bg-slate-900/60 p-6 space-y-4"
        >
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-semibold uppercase tracking-wider text-slate-300">
              1. Describe Project Objective
            </h3>
            <button
              type="button"
              onClick={() =>
                setGoal(
                  "Build an e-commerce website with user authentication, product management, payment integration, shopping cart and admin dashboard."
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

          {linkedResearch && (
            <div className="rounded-lg border border-indigo-500/30 bg-indigo-500/10 px-3.5 py-2.5 flex items-center justify-between gap-3">
              <div className="text-xs text-indigo-100">
                <span className="font-semibold">Attached Research Context: </span>
                <span>
                  {linkedResearch.report_title} ({linkedResearch.domain})
                </span>
              </div>
              <button
                type="button"
                onClick={onClearLinkedResearch}
                className="text-xs font-medium text-indigo-300 hover:text-white cursor-pointer shrink-0"
              >
                Detach
              </button>
            </div>
          )}

          <div className="space-y-1.5">
            <label htmlFor="planner-goal" className="block text-xs font-medium text-slate-300">
              Natural-Language Goal <span className="text-rose-400">*</span>
            </label>
            <textarea
              id="planner-goal"
              rows={4}
              maxLength={2000}
              value={goal}
              onChange={(e) => setGoal(e.target.value)}
              placeholder="e.g. Build an e-commerce website with user authentication, product management, payment integration, shopping cart and admin dashboard."
              className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3.5 py-2.5 text-sm text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
            />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
            <div className="sm:col-span-1 space-y-1.5">
              <label htmlFor="planner-stack" className="block text-xs font-medium text-slate-300">
                Preferred Tech Stack
              </label>
              <input
                id="planner-stack"
                type="text"
                maxLength={255}
                value={preferredStack}
                onChange={(e) => setPreferredStack(e.target.value)}
                placeholder="e.g. React, FastAPI, PostgreSQL"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div className="sm:col-span-1 space-y-1.5">
              <label
                htmlFor="planner-constraints"
                className="block text-xs font-medium text-slate-300"
              >
                Constraints (Optional)
              </label>
              <input
                id="planner-constraints"
                type="text"
                maxLength={1000}
                value={constraints}
                onChange={(e) => setConstraints(e.target.value)}
                placeholder="e.g. Must finish MVP in 3 weeks"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div className="sm:col-span-1 space-y-1.5">
              <label htmlFor="planner-max-tasks" className="block text-xs font-medium text-slate-300">
                Max Tasks (1–30)
              </label>
              <input
                id="planner-max-tasks"
                type="number"
                min={1}
                max={30}
                value={maxTasksInput}
                onChange={(e) => setMaxTasksInput(e.target.value)}
                onBlur={() => {
                  const parsed = Number.parseInt(maxTasksInput, 10);
                  if (!Number.isNaN(parsed)) {
                    setMaxTasksInput(String(Math.min(30, Math.max(1, parsed))));
                  } else {
                    setMaxTasksInput("10");
                  }
                }}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
              />
            </div>
          </div>

          <div className="flex items-center justify-between gap-4 pt-1">
            <p className="text-xs text-slate-400">
              No Project or Task records are created until you explicitly approve a generated plan.
            </p>
            <button
              type="submit"
              disabled={generating}
              className="rounded-lg bg-indigo-600 px-5 py-2.5 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50 transition-colors cursor-pointer shrink-0"
            >
              {generating ? "Generating Plan..." : "Generate Plan"}
            </button>
          </div>
        </form>

        {/* Plan History Sidebar */}
        <aside className="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 space-y-4">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Saved Plan History
              </h3>
              <span className="text-xs text-slate-500">{history.length} plans</span>
            </div>
            {history.length > 0 && (
              <button
                type="button"
                onClick={() => setConfirmClearHistoryOpen(true)}
                disabled={historyLoading || clearingHistory || Boolean(deletingPlanId)}
                className="rounded-md border border-rose-500/30 bg-rose-500/10 px-2.5 py-1 text-[11px] font-medium text-rose-300 hover:bg-rose-500/20 disabled:opacity-50 cursor-pointer"
              >
                {clearingHistory ? "Clearing..." : "Clear History"}
              </button>
            )}
          </div>

          {historyLoading ? (
            <div className="space-y-2.5">
              {[1, 2, 3].map((i) => (
                <div key={i} className="h-14 rounded-lg bg-slate-800/70" />
              ))}
            </div>
          ) : history.length === 0 ? (
            <p className="text-xs text-slate-400 py-6 text-center">
              No saved planning sessions yet. Generate your first plan to review it here.
            </p>
          ) : (
            <div className="space-y-2 max-h-72 overflow-y-auto pr-1">
              {history.map((item) => {
                const isSelected = activePlan?.id === item.id;
                const isDeletingThis = deletingPlanId === item.id;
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
                      onClick={() => void onSelectPlan(item.id)}
                      disabled={isDeletingThis || clearingHistory}
                      className="flex-1 min-w-0 text-left space-y-1.5 cursor-pointer disabled:opacity-50"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-medium text-white truncate">
                          {item.plan_title}
                        </span>
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[10px] font-medium shrink-0 ${
                            PLAN_STATUS_BADGE[item.status]
                          }`}
                        >
                          {item.status}
                        </span>
                      </div>
                      <div className="flex items-center justify-between text-[11px] text-slate-400">
                        <span>
                          {item.task_count} generated (max {item.max_tasks}) • ~
                          {item.total_estimated_hours}h
                        </span>
                        <span>{item.is_fallback ? "Fallback" : item.generation_provider}</span>
                      </div>
                    </button>
                    <button
                      type="button"
                      onClick={() => setPlanPendingDelete(item)}
                      disabled={Boolean(deletingPlanId) || clearingHistory}
                      aria-label={`Delete plan ${item.plan_title}`}
                      title="Delete planning session"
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
                  </div>
                );
              })}
            </div>
          )}
        </aside>
      </div>

      {/* Plan Preview & Review */}
      {activePlan && (
        <section className="space-y-6">
          {/* Approval Warning / Status Banner */}
          <div
            className={`rounded-xl border p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 ${
              activePlan.status === "DRAFT"
                ? "border-amber-500/30 bg-amber-500/10 text-amber-100"
                : activePlan.status === "APPROVED"
                  ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-100"
                  : "border-rose-500/30 bg-rose-500/10 text-rose-100"
            }`}
          >
            <div className="space-y-0.5 text-xs">
              <p className="font-semibold">
                {activePlan.status === "DRAFT"
                  ? "Draft Preview — Human-in-the-Loop Approval Required"
                  : activePlan.status === "APPROVED"
                    ? "Plan Approved & Materialized"
                    : "Plan Rejected"}
              </p>
              <p className="opacity-90">
                {activePlan.status === "DRAFT"
                  ? "No Project or Task records exist in your workspace yet. Review or edit tasks below, then click Approve Plan."
                  : activePlan.status === "APPROVED"
                    ? "Project and Task records have been created transactionally in PostgreSQL."
                    : "This draft was rejected. No Project or Task records were created."}
              </p>
            </div>

            {activePlan.approved_project_id && (
              <button
                type="button"
                onClick={() => onOpenApprovedProject(activePlan.approved_project_id!)}
                className="rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-emerald-500 cursor-pointer shrink-0"
              >
                Open Created Project Tasks →
              </button>
            )}
          </div>

          {/* Plan Summary & Metadata Card */}
          <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-6 space-y-5">
            <div className="flex flex-col lg:flex-row lg:items-start lg:justify-between gap-4">
              <div className="space-y-2 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={`rounded-full border px-2.5 py-0.5 text-xs font-medium ${
                      PLAN_STATUS_BADGE[activePlan.status]
                    }`}
                  >
                    {activePlan.status}
                  </span>
                  <span className="rounded-full border border-slate-700 bg-slate-800 px-2.5 py-0.5 text-xs text-slate-300">
                    Domain: {activePlan.goal_analysis.domain}
                  </span>
                  {activePlan.research_report_id && (
                    <span className="rounded-full border border-sky-500/30 bg-sky-500/10 px-2.5 py-0.5 text-xs font-medium text-sky-300">
                      Research-Grounded
                    </span>
                  )}
                  <span
                    className={`rounded-full border px-2.5 py-0.5 text-xs font-medium ${
                      activePlan.is_fallback
                        ? "border-indigo-500/30 bg-indigo-500/10 text-indigo-300"
                        : "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                    }`}
                  >
                    Provider: {activePlan.generation_provider}
                    {activePlan.model_name ? ` (${activePlan.model_name})` : ""}
                  </span>
                  <span className="rounded-full border border-slate-700 bg-slate-950 px-2.5 py-0.5 text-xs text-slate-200">
                    Generated: {editedTasks.length} tasks (Max requested: {activePlan.max_tasks})
                  </span>
                  <span className="rounded-full border border-slate-700 bg-slate-950 px-2.5 py-0.5 text-xs text-slate-300">
                    ~{Math.round(totalDraftHours * 10) / 10}h approximate total
                  </span>
                </div>

                {isDraft ? (
                  <div className="space-y-2 pt-1">
                    <input
                      type="text"
                      value={editedTitle}
                      onChange={(e) => setEditedTitle(e.target.value)}
                      aria-label="Editable plan title"
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-lg font-semibold text-white focus:border-indigo-500 focus:outline-none"
                    />
                    <textarea
                      rows={2}
                      value={editedSummary}
                      onChange={(e) => setEditedSummary(e.target.value)}
                      aria-label="Editable plan summary"
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-300 focus:border-indigo-500 focus:outline-none"
                    />
                  </div>
                ) : (
                  <>
                    <h3 className="text-xl font-semibold text-white">{activePlan.plan_title}</h3>
                    <p className="text-sm text-slate-300">{activePlan.plan_summary}</p>
                  </>
                )}

                {activePlan.fallback_reason && (
                  <p className="text-xs text-slate-400">
                    Note: {activePlan.fallback_reason}
                  </p>
                )}
              </div>

              {/* Action Buttons */}
              <div className="flex flex-wrap items-center gap-2.5 shrink-0">
                <button
                  type="button"
                  onClick={() => void handleRegenerate()}
                  disabled={generating}
                  className="rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50 cursor-pointer"
                >
                  {generating ? "Regenerating..." : "Regenerate"}
                </button>
                {isDraft && (
                  <>
                    <button
                      type="button"
                      onClick={() => void handleValidateClick()}
                      disabled={validating}
                      className="rounded-lg border border-indigo-500/40 bg-indigo-500/10 px-3.5 py-2 text-xs font-medium text-indigo-300 hover:bg-indigo-500/20 disabled:opacity-50 cursor-pointer"
                    >
                      {validating ? "Validating..." : "Validate DAG"}
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmRejectOpen(true)}
                      disabled={rejecting || approving}
                      className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3.5 py-2 text-xs font-medium text-rose-300 hover:bg-rose-500/20 disabled:opacity-50 cursor-pointer"
                    >
                      Reject Plan
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmApproveOpen(true)}
                      disabled={approving || rejecting}
                      className="rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50 cursor-pointer"
                    >
                      {approving ? "Approving..." : "Approve & Create Project"}
                    </button>
                  </>
                )}
              </div>
            </div>

            {/* Validation Report / Warnings */}
            {(activePlan.validation_warnings.length > 0 || validationReport) && (
              <div className="space-y-2">
                {validationReport && !validationReport.is_valid && (
                  <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-3.5 text-xs text-rose-200 space-y-1">
                    <p className="font-semibold">Validation Errors</p>
                    <ul className="list-disc pl-4 space-y-0.5">
                      {validationReport.errors.map((err) => (
                        <li key={err}>{err}</li>
                      ))}
                    </ul>
                  </div>
                )}
                {validationReport && validationReport.is_valid && (
                  <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-3 text-xs text-emerald-200">
                    Plan structure and DAG dependency ordering validated cleanly.
                  </div>
                )}
                {(validationReport?.warnings.length
                  ? validationReport.warnings
                  : activePlan.validation_warnings
                ).length > 0 && (
                  <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-200 space-y-1">
                    <p className="font-semibold">Validation Warnings</p>
                    <ul className="list-disc pl-4 space-y-0.5">
                      {(validationReport?.warnings.length
                        ? validationReport.warnings
                        : activePlan.validation_warnings
                      ).map((w) => (
                        <li key={w}>{w}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            )}

            {/* Goal Analysis, Risks & Assumptions */}
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4 pt-2 border-t border-slate-800/80 text-xs">
              <div className="space-y-1.5">
                <h4 className="font-semibold uppercase tracking-wider text-slate-400">
                  Functional Requirements
                </h4>
                <ul className="list-disc pl-4 text-slate-300 space-y-1">
                  {activePlan.goal_analysis.functional_requirements.map((req) => (
                    <li key={req}>{req}</li>
                  ))}
                </ul>
              </div>
              <div className="space-y-1.5">
                <h4 className="font-semibold uppercase tracking-wider text-slate-400">
                  Potential Risks
                </h4>
                <ul className="list-disc pl-4 text-slate-300 space-y-1">
                  {activePlan.risks.map((risk) => (
                    <li key={risk}>{risk}</li>
                  ))}
                </ul>
              </div>
              <div className="space-y-1.5">
                <h4 className="font-semibold uppercase tracking-wider text-slate-400">
                  Assumptions & Gaps
                </h4>
                <ul className="list-disc pl-4 text-slate-300 space-y-1">
                  {activePlan.assumptions.map((a) => (
                    <li key={a}>{a}</li>
                  ))}
                  {activePlan.goal_analysis.missing_information.map((m) => (
                    <li key={m} className="text-amber-300">
                      Gap: {m}
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          </div>

          {/* Milestones */}
          <div className="space-y-3">
            <h3 className="text-sm font-semibold uppercase tracking-wider text-slate-400">
              Milestones
            </h3>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
              {activePlan.milestones.map((m) => {
                const count = editedTasks.filter((t) => t.milestone_key === m.milestone_key).length;
                return (
                  <div
                    key={m.milestone_key}
                    className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 space-y-1.5"
                  >
                    <div className="flex items-center justify-between text-xs">
                      <span className="font-mono text-indigo-400 font-semibold">
                        {m.milestone_key}
                      </span>
                      <span className="text-slate-400">{count} tasks</span>
                    </div>
                    <h4 className="text-sm font-semibold text-white">{m.title}</h4>
                    <p className="text-xs text-slate-400">{m.description}</p>
                  </div>
                );
              })}
            </div>
          </div>

          {/* Dependency DAG Sequence Visualization */}
          <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-5 space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold uppercase tracking-wider text-slate-400">
                Recommended Execution Sequence (DAG)
              </h3>
              <span className="text-xs text-slate-500">{activePlan.effort_note}</span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {editedTasks.map((t, idx) => (
                <div key={t.temp_id} className="flex items-center gap-2">
                  <div className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs">
                    <span className="font-mono text-indigo-400 mr-1.5">{t.temp_id}</span>
                    <span className="text-slate-200">{t.title}</span>
                    {t.dependencies.length > 0 && (
                      <span className="ml-2 text-[11px] text-slate-400">
                        (after {t.dependencies.join(", ")})
                      </span>
                    )}
                  </div>
                  {idx < editedTasks.length - 1 && (
                    <span className="text-slate-500 text-xs">→</span>
                  )}
                </div>
              ))}
            </div>
          </div>

          {/* Decomposed Tasks (Editable when DRAFT) */}
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-sm font-semibold uppercase tracking-wider text-slate-400">
                Decomposed Tasks ({editedTasks.length} generated / max {activePlan.max_tasks} requested)
              </h3>
              <span className="text-xs text-slate-500">
                Task count adapts to goal complexity within your requested maximum
              </span>
            </div>
            <div className="space-y-3">
              {editedTasks.map((task) => {
                const isEditing = isDraft && editingTaskId === task.temp_id;
                return (
                  <div
                    key={task.temp_id}
                    className="rounded-xl border border-slate-800 bg-slate-900/50 p-5 space-y-3"
                  >
                    <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-3">
                      <div className="space-y-1 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-xs text-indigo-300">
                            #{task.execution_order} • {task.temp_id}
                          </span>
                          {task.milestone_key && (
                            <span className="rounded border border-slate-700 px-2 py-0.5 text-[11px] text-slate-300">
                              {task.milestone_key}
                            </span>
                          )}
                          <span
                            className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${
                              PRIORITY_BADGE[task.priority]
                            }`}
                          >
                            {task.priority}
                          </span>
                          <span className="text-xs text-slate-400">
                            ~{task.estimated_hours}h approx.
                          </span>
                          {task.requires_human_approval && (
                            <span className="rounded-full border border-indigo-500/30 bg-indigo-500/10 px-2 py-0.5 text-[10px] font-medium text-indigo-300">
                              HITL Review
                            </span>
                          )}
                        </div>

                        {isEditing ? (
                          <div className="space-y-3 pt-2">
                            <input
                              type="text"
                              value={task.title}
                              onChange={(e) =>
                                updateDraftTask(task.temp_id, { title: e.target.value })
                              }
                              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-white focus:border-indigo-500 focus:outline-none"
                            />
                            <textarea
                              rows={2}
                              value={task.description}
                              onChange={(e) =>
                                updateDraftTask(task.temp_id, { description: e.target.value })
                              }
                              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-200 focus:border-indigo-500 focus:outline-none"
                            />
                            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                              <select
                                value={task.priority}
                                onChange={(e) =>
                                  updateDraftTask(task.temp_id, {
                                    priority: e.target.value as TaskPriority,
                                  })
                                }
                                className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
                              >
                                <option value="LOW">LOW</option>
                                <option value="MEDIUM">MEDIUM</option>
                                <option value="HIGH">HIGH</option>
                                <option value="URGENT">URGENT</option>
                              </select>

                              <input
                                type="number"
                                step="0.5"
                                min="0.5"
                                value={task.estimated_hours}
                                onChange={(e) =>
                                  updateDraftTask(task.temp_id, {
                                    estimated_hours: Number(e.target.value) || 0.5,
                                  })
                                }
                                className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white"
                              />

                              <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
                                <input
                                  type="checkbox"
                                  checked={task.requires_human_approval}
                                  onChange={(e) =>
                                    updateDraftTask(task.temp_id, {
                                      requires_human_approval: e.target.checked,
                                    })
                                  }
                                  className="h-4 w-4 rounded border-slate-700 bg-slate-950"
                                />
                                Requires Human Approval
                              </label>
                            </div>

                            <div className="space-y-1">
                              <p className="text-[11px] font-medium text-slate-400">
                                Dependencies (Prerequisites):
                              </p>
                              <div className="flex flex-wrap gap-2">
                                {editedTasks
                                  .filter((other) => other.temp_id !== task.temp_id)
                                  .map((other) => {
                                    const checked = task.dependencies.includes(other.temp_id);
                                    return (
                                      <label
                                        key={other.temp_id}
                                        className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-[11px] cursor-pointer ${
                                          checked
                                            ? "border-indigo-500/50 bg-indigo-500/15 text-indigo-200"
                                            : "border-slate-700 bg-slate-950 text-slate-400"
                                        }`}
                                      >
                                        <input
                                          type="checkbox"
                                          checked={checked}
                                          onChange={() =>
                                            handleToggleDependency(task.temp_id, other.temp_id)
                                          }
                                          className="sr-only"
                                        />
                                        <span className="font-mono">{other.temp_id}</span>
                                      </label>
                                    );
                                  })}
                              </div>
                            </div>
                          </div>
                        ) : (
                          <>
                            <h4 className="text-base font-medium text-white">{task.title}</h4>
                            <p className="text-sm text-slate-300">{task.description}</p>
                          </>
                        )}
                      </div>

                      {isDraft && (
                        <div className="flex items-center gap-2 shrink-0">
                          <select
                            aria-label={`Draft priority for ${task.temp_id}`}
                            value={task.priority}
                            onChange={(e) =>
                              updateDraftTask(task.temp_id, {
                                priority: e.target.value as TaskPriority,
                              })
                            }
                            className="rounded-md border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200"
                          >
                            <option value="LOW">LOW</option>
                            <option value="MEDIUM">MEDIUM</option>
                            <option value="HIGH">HIGH</option>
                            <option value="URGENT">URGENT</option>
                          </select>
                          <button
                            type="button"
                            onClick={() =>
                              setEditingTaskId(isEditing ? null : task.temp_id)
                            }
                            className="rounded-md border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs font-medium text-slate-200 hover:bg-slate-700 cursor-pointer"
                          >
                            {isEditing ? "Done" : "Edit"}
                          </button>
                        </div>
                      )}
                    </div>

                    {/* Dependencies & Subtasks Summary */}
                    <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 pt-2 border-t border-slate-800/70 text-xs text-slate-400">
                      <div>
                        <span className="font-medium text-slate-300">Depends on: </span>
                        {task.dependencies.length === 0
                          ? "None (Ready to start)"
                          : task.dependencies
                              .map((d) => `${d} (${taskTitleByTempId.get(d) ?? d})`)
                              .join(", ")}
                      </div>
                      {task.subtasks.length > 0 && (
                        <span>
                          {task.subtasks.length} subtask(s):{" "}
                          {task.subtasks.map((s) => `${s.title} (~${s.estimated_hours}h)`).join(" • ")}
                        </span>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </section>
      )}

      <ConfirmDialog
        open={confirmApproveOpen}
        title="Approve Plan & Create Project"
        message={`Approve "${editedTitle || activePlan?.plan_title || "Plan"}" and create 1 Project with ${editedTasks.length} Tasks in your workspace?`}
        confirmLabel="Approve & Create"
        submitting={approving}
        onCancel={() => setConfirmApproveOpen(false)}
        onConfirm={() => void handleConfirmApprove()}
      />

      <ConfirmDialog
        open={confirmRejectOpen}
        title="Reject Execution Plan"
        message="Reject this draft plan? No Project or Task records will be created."
        confirmLabel="Reject Plan"
        submitting={rejecting}
        onCancel={() => setConfirmRejectOpen(false)}
        onConfirm={() => void handleConfirmReject()}
      />

      <ConfirmDialog
        open={Boolean(planPendingDelete)}
        title="Delete Planning Session"
        message={
          planPendingDelete
            ? `Delete "${planPendingDelete.plan_title}" from planner history? Any Project or Task records already created from an approved plan will remain untouched.`
            : ""
        }
        confirmLabel="Delete Plan"
        submitting={Boolean(planPendingDelete && deletingPlanId === planPendingDelete.id)}
        onCancel={() => setPlanPendingDelete(null)}
        onConfirm={() => void handleConfirmDeletePlan()}
      />

      <ConfirmDialog
        open={confirmClearHistoryOpen}
        title="Clear All Planner History"
        message={`All ${history.length} saved planner history entry/entries for your account will be permanently deleted. Any Project or Task records already created from approved plans will remain untouched.`}
        confirmLabel="Clear History"
        submitting={clearingHistory}
        onCancel={() => setConfirmClearHistoryOpen(false)}
        onConfirm={() => void handleConfirmClearHistory()}
      />
    </div>
  );
}

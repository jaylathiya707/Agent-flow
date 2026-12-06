import { useEffect, useState, type FormEvent } from "react";
import type {
  Project,
  Task,
  TaskCreatePayload,
  TaskPriority,
  TaskStatus,
  TaskUpdatePayload,
} from "../types/api";

interface TaskModalProps {
  open: boolean;
  task: Task | null;
  projects: Project[];
  defaultProjectId: string;
  submitting: boolean;
  onClose: () => void;
  onSubmit: (
    projectId: string,
    payload: TaskCreatePayload | TaskUpdatePayload
  ) => Promise<void>;
}

function toDatetimeLocalValue(isoValue: string | null): string {
  if (!isoValue) {
    return "";
  }
  const date = new Date(isoValue);
  if (Number.isNaN(date.getTime())) {
    return "";
  }
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(
    date.getHours()
  )}:${pad(date.getMinutes())}`;
}

export function TaskModal({
  open,
  task,
  projects,
  defaultProjectId,
  submitting,
  onClose,
  onSubmit,
}: TaskModalProps) {
  const [projectId, setProjectId] = useState("");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [status, setStatus] = useState<TaskStatus>("TODO");
  const [priority, setPriority] = useState<TaskPriority>("MEDIUM");
  const [dueDate, setDueDate] = useState("");
  const [requiresHumanApproval, setRequiresHumanApproval] = useState(false);
  const [validationError, setValidationError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) {
      return;
    }
    setProjectId(task?.project_id ?? (defaultProjectId || projects[0]?.id || ""));
    setTitle(task?.title ?? "");
    setDescription(task?.description ?? "");
    setStatus(task?.status ?? "TODO");
    setPriority(task?.priority ?? "MEDIUM");
    setDueDate(toDatetimeLocalValue(task?.due_date ?? null));
    setRequiresHumanApproval(task?.requires_human_approval ?? false);
    setValidationError(null);
  }, [open, task, defaultProjectId, projects]);

  if (!open) {
    return null;
  }

  const isEdit = Boolean(task);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const trimmedTitle = title.trim();
    if (!isEdit && !projectId) {
      setValidationError("Please select a project for this task.");
      return;
    }
    if (!trimmedTitle) {
      setValidationError("Task title is required.");
      return;
    }
    if (trimmedTitle.length > 200) {
      setValidationError("Task title must be 200 characters or fewer.");
      return;
    }
    setValidationError(null);

    const trimmedDesc = description.trim();
    const isoDueDate = dueDate ? new Date(dueDate).toISOString() : null;

    await onSubmit(projectId, {
      title: trimmedTitle,
      description: trimmedDesc ? trimmedDesc : null,
      status,
      priority,
      due_date: isoDueDate,
      requires_human_approval: requiresHumanApproval,
    });
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-labelledby="task-modal-title"
    >
      <div className="w-full max-w-xl rounded-2xl border border-slate-800 bg-slate-900 p-6 shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-800 pb-4">
          <h3 id="task-modal-title" className="text-lg font-semibold text-white">
            {isEdit ? "Edit Task" : "Create Task"}
          </h3>
          <button
            type="button"
            onClick={onClose}
            disabled={submitting}
            className="rounded-md px-2 py-1 text-sm text-slate-400 hover:bg-slate-800 hover:text-white cursor-pointer"
          >
            Close
          </button>
        </div>

        <form onSubmit={(e) => void handleSubmit(e)} className="mt-5 space-y-4">
          {validationError && (
            <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
              {validationError}
            </div>
          )}

          {!isEdit && (
            <div className="space-y-1.5">
              <label htmlFor="task-project" className="block text-xs font-medium text-slate-300">
                Project <span className="text-rose-400">*</span>
              </label>
              <select
                id="task-project"
                value={projectId}
                onChange={(e) => setProjectId(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
              >
                {projects.length === 0 ? (
                  <option value="">No projects available</option>
                ) : (
                  projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))
                )}
              </select>
            </div>
          )}

          <div className="space-y-1.5">
            <label htmlFor="task-title" className="block text-xs font-medium text-slate-300">
              Title <span className="text-rose-400">*</span>
            </label>
            <input
              id="task-title"
              type="text"
              maxLength={200}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="e.g. Validate tool schema adapter"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
              autoFocus
            />
          </div>

          <div className="space-y-1.5">
            <label htmlFor="task-description" className="block text-xs font-medium text-slate-300">
              Description
            </label>
            <textarea
              id="task-description"
              rows={3}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Add acceptance criteria or execution notes..."
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
            />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div className="space-y-1.5">
              <label htmlFor="task-status" className="block text-xs font-medium text-slate-300">
                Status
              </label>
              <select
                id="task-status"
                value={status}
                onChange={(e) => setStatus(e.target.value as TaskStatus)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
              >
                <option value="TODO">TODO</option>
                <option value="IN_PROGRESS">IN_PROGRESS</option>
                <option value="COMPLETED">COMPLETED</option>
              </select>
            </div>

            <div className="space-y-1.5">
              <label htmlFor="task-priority" className="block text-xs font-medium text-slate-300">
                Priority
              </label>
              <select
                id="task-priority"
                value={priority}
                onChange={(e) => setPriority(e.target.value as TaskPriority)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
              >
                <option value="LOW">LOW</option>
                <option value="MEDIUM">MEDIUM</option>
                <option value="HIGH">HIGH</option>
                <option value="URGENT">URGENT</option>
              </select>
            </div>
          </div>

          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <label htmlFor="task-due-date" className="block text-xs font-medium text-slate-300">
                Due Date
              </label>
              {dueDate && (
                <button
                  type="button"
                  onClick={() => setDueDate("")}
                  className="text-xs text-slate-400 hover:text-slate-200 cursor-pointer"
                >
                  Clear date
                </button>
              )}
            </div>
            <input
              id="task-due-date"
              type="datetime-local"
              value={dueDate}
              onChange={(e) => setDueDate(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
            />
          </div>

          <label className="flex items-center gap-2.5 text-sm text-slate-300 cursor-pointer pt-1">
            <input
              type="checkbox"
              checked={requiresHumanApproval}
              onChange={(e) => setRequiresHumanApproval(e.target.checked)}
              className="h-4 w-4 rounded border-slate-700 bg-slate-950 text-indigo-500"
            />
            Requires human-in-the-loop approval before completion
          </label>

          <div className="flex items-center justify-end gap-3 pt-2">
            <button
              type="button"
              onClick={onClose}
              disabled={submitting}
              className="rounded-lg border border-slate-700 bg-slate-800 px-4 py-2 text-sm font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50 cursor-pointer"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting || (!isEdit && projects.length === 0)}
              className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50 cursor-pointer"
            >
              {submitting ? "Saving..." : isEdit ? "Save Changes" : "Create Task"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

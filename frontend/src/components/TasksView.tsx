import type { Project, Task, TaskPriority, TaskStatus } from "../types/api";

interface TasksViewProps {
  tasks: Task[];
  total: number;
  projects: Project[];
  loading: boolean;
  error: string | null;
  selectedProjectId: string;
  search: string;
  statusFilter: TaskStatus | "";
  priorityFilter: TaskPriority | "";
  sortBy: "created_at" | "due_date";
  sortOrder: "asc" | "desc";
  limit: number;
  offset: number;
  updatingTaskId: string | null;
  onProjectFilterChange: (projectId: string) => void;
  onSearchChange: (value: string) => void;
  onStatusFilterChange: (value: TaskStatus | "") => void;
  onPriorityFilterChange: (value: TaskPriority | "") => void;
  onSortChange: (sortBy: "created_at" | "due_date", sortOrder: "asc" | "desc") => void;
  onPageChange: (nextOffset: number) => void;
  onCreateTask: () => void;
  onEditTask: (task: Task) => void;
  onDeleteTask: (task: Task) => void;
  onQuickStatusChange: (task: Task, status: TaskStatus) => void;
  onQuickPriorityChange: (task: Task, priority: TaskPriority) => void;
}

const PRIORITY_STYLES: Record<TaskPriority, string> = {
  LOW: "border-slate-700 bg-slate-800 text-slate-300",
  MEDIUM: "border-sky-500/30 bg-sky-500/10 text-sky-300",
  HIGH: "border-amber-500/30 bg-amber-500/10 text-amber-300",
  URGENT: "border-rose-500/30 bg-rose-500/10 text-rose-300",
};

const STATUS_STYLES: Record<TaskStatus, string> = {
  TODO: "border-slate-700 bg-slate-800 text-slate-200",
  IN_PROGRESS: "border-indigo-500/30 bg-indigo-500/10 text-indigo-300",
  COMPLETED: "border-emerald-500/30 bg-emerald-500/10 text-emerald-300",
};

function formatDueDate(isoValue: string | null): string {
  if (!isoValue) {
    return "No due date";
  }
  const date = new Date(isoValue);
  if (Number.isNaN(date.getTime())) {
    return "Invalid date";
  }
  return date.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function TasksView({
  tasks,
  total,
  projects,
  loading,
  error,
  selectedProjectId,
  search,
  statusFilter,
  priorityFilter,
  sortBy,
  sortOrder,
  limit,
  offset,
  updatingTaskId,
  onProjectFilterChange,
  onSearchChange,
  onStatusFilterChange,
  onPriorityFilterChange,
  onSortChange,
  onPageChange,
  onCreateTask,
  onEditTask,
  onDeleteTask,
  onQuickStatusChange,
  onQuickPriorityChange,
}: TasksViewProps) {
  const hasFilters = Boolean(selectedProjectId || search || statusFilter || priorityFilter);
  const currentSortValue = `${sortBy}:${sortOrder}`;
  const showingFrom = total === 0 ? 0 : offset + 1;
  const showingTo = Math.min(offset + tasks.length, total);

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight text-white">Tasks</h2>
          <p className="text-sm text-slate-400">
            Create, filter, prioritize, and track execution tasks across projects.
          </p>
        </div>

        <button
          type="button"
          onClick={onCreateTask}
          disabled={projects.length === 0}
          title={projects.length === 0 ? "Create a project first" : "Create a new task"}
          className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50 transition-colors cursor-pointer self-start sm:self-auto"
        >
          + New Task
        </button>
      </div>

      {/* Filters & Search Bar */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
        <input
          type="search"
          value={search}
          onChange={(e) => onSearchChange(e.target.value)}
          placeholder="Search tasks by title..."
          aria-label="Search tasks by title"
          className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
        />

        <select
          value={selectedProjectId}
          onChange={(e) => onProjectFilterChange(e.target.value)}
          aria-label="Filter by project"
          className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
        >
          <option value="">All Projects</option>
          {projects.map((project) => (
            <option key={project.id} value={project.id}>
              {project.name}
            </option>
          ))}
        </select>

        <select
          value={statusFilter}
          onChange={(e) => onStatusFilterChange(e.target.value as TaskStatus | "")}
          aria-label="Filter by status"
          className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
        >
          <option value="">All Statuses</option>
          <option value="TODO">TODO</option>
          <option value="IN_PROGRESS">IN_PROGRESS</option>
          <option value="COMPLETED">COMPLETED</option>
        </select>

        <select
          value={priorityFilter}
          onChange={(e) => onPriorityFilterChange(e.target.value as TaskPriority | "")}
          aria-label="Filter by priority"
          className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
        >
          <option value="">All Priorities</option>
          <option value="LOW">LOW</option>
          <option value="MEDIUM">MEDIUM</option>
          <option value="HIGH">HIGH</option>
          <option value="URGENT">URGENT</option>
        </select>

        <select
          value={currentSortValue}
          onChange={(e) => {
            const [nextBy, nextOrder] = e.target.value.split(":") as [
              "created_at" | "due_date",
              "asc" | "desc",
            ];
            onSortChange(nextBy, nextOrder);
          }}
          aria-label="Sort tasks"
          className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
        >
          <option value="created_at:desc">Newest First</option>
          <option value="created_at:asc">Oldest First</option>
          <option value="due_date:asc">Due Date (Earliest)</option>
          <option value="due_date:desc">Due Date (Latest)</option>
        </select>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-4 text-sm text-rose-200">
          {error}
        </div>
      )}

      {loading ? (
        <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-6 space-y-3">
          {[1, 2, 3].map((row) => (
            <div key={row} className="h-12 w-full rounded-lg bg-slate-800/70" />
          ))}
        </div>
      ) : tasks.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-800 bg-slate-900/30 p-10 text-center space-y-3">
          <h3 className="text-base font-medium text-white">
            {hasFilters ? "No tasks match your filters" : "No tasks created yet"}
          </h3>
          <p className="text-sm text-slate-400 max-w-md mx-auto">
            {projects.length === 0
              ? "Create a project on the Projects page before adding tasks."
              : hasFilters
                ? "Try clearing search or filter criteria."
                : "Create your first task to start tracking progress, priorities, and due dates."}
          </p>
          {projects.length > 0 && !hasFilters && (
            <button
              type="button"
              onClick={onCreateTask}
              className="mt-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 cursor-pointer"
            >
              Create First Task
            </button>
          )}
        </div>
      ) : (
        <>
          {/* Desktop Table */}
          <div className="hidden md:block overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/50">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-800 bg-slate-950/60 text-xs uppercase tracking-wider text-slate-400">
                <tr>
                  <th className="px-4 py-3 font-medium">Task</th>
                  <th className="px-4 py-3 font-medium">Project</th>
                  <th className="px-4 py-3 font-medium">Status</th>
                  <th className="px-4 py-3 font-medium">Priority</th>
                  <th className="px-4 py-3 font-medium">Due Date</th>
                  <th className="px-4 py-3 font-medium text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/80">
                {tasks.map((task) => {
                  const isBusy = updatingTaskId === task.id;
                  return (
                    <tr key={task.id} className="hover:bg-slate-900/80">
                      <td className="px-4 py-3.5 max-w-sm">
                        <div className="flex items-center gap-2 flex-wrap">
                          <span className="font-medium text-white">{task.title}</span>
                          {task.requires_human_approval && (
                            <span className="rounded-full border border-indigo-500/30 bg-indigo-500/10 px-2 py-0.5 text-[10px] font-medium text-indigo-300">
                              HITL
                            </span>
                          )}
                        </div>
                        {task.description && (
                          <p className="mt-0.5 text-xs text-slate-400 line-clamp-1">
                            {task.description}
                          </p>
                        )}
                      </td>

                      <td className="px-4 py-3.5 text-xs text-slate-300 whitespace-nowrap">
                        {task.project_name || "Unknown Project"}
                      </td>

                      <td className="px-4 py-3.5 whitespace-nowrap">
                        <select
                          aria-label={`Status for ${task.title}`}
                          value={task.status}
                          disabled={isBusy}
                          onChange={(e) =>
                            onQuickStatusChange(task, e.target.value as TaskStatus)
                          }
                          className={`rounded-md border px-2 py-1 text-xs font-medium focus:outline-none cursor-pointer ${
                            STATUS_STYLES[task.status]
                          }`}
                        >
                          <option value="TODO">TODO</option>
                          <option value="IN_PROGRESS">IN_PROGRESS</option>
                          <option value="COMPLETED">COMPLETED</option>
                        </select>
                      </td>

                      <td className="px-4 py-3.5 whitespace-nowrap">
                        <select
                          aria-label={`Priority for ${task.title}`}
                          value={task.priority}
                          disabled={isBusy}
                          onChange={(e) =>
                            onQuickPriorityChange(task, e.target.value as TaskPriority)
                          }
                          className={`rounded-md border px-2 py-1 text-xs font-medium focus:outline-none cursor-pointer ${
                            PRIORITY_STYLES[task.priority]
                          }`}
                        >
                          <option value="LOW">LOW</option>
                          <option value="MEDIUM">MEDIUM</option>
                          <option value="HIGH">HIGH</option>
                          <option value="URGENT">URGENT</option>
                        </select>
                      </td>

                      <td className="px-4 py-3.5 text-xs whitespace-nowrap">
                        <span
                          className={
                            task.is_overdue ? "text-rose-300 font-medium" : "text-slate-300"
                          }
                        >
                          {formatDueDate(task.due_date)}
                        </span>
                        {task.is_overdue && (
                          <span className="ml-2 rounded bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-rose-300">
                            Overdue
                          </span>
                        )}
                      </td>

                      <td className="px-4 py-3.5 text-right whitespace-nowrap">
                        <div className="inline-flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() => onEditTask(task)}
                            className="rounded-md border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs font-medium text-slate-200 hover:bg-slate-700 cursor-pointer"
                          >
                            Edit
                          </button>
                          <button
                            type="button"
                            onClick={() => onDeleteTask(task)}
                            className="rounded-md border border-rose-500/30 bg-rose-500/10 px-2.5 py-1 text-xs font-medium text-rose-300 hover:bg-rose-500/20 cursor-pointer"
                          >
                            Delete
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* Mobile Card Layout */}
          <div className="md:hidden space-y-3">
            {tasks.map((task) => {
              const isBusy = updatingTaskId === task.id;
              return (
                <div
                  key={task.id}
                  className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 space-y-3"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <h3 className="font-medium text-white">{task.title}</h3>
                      <p className="text-xs text-slate-400">
                        {task.project_name || "Unknown Project"}
                      </p>
                    </div>
                    {task.requires_human_approval && (
                      <span className="rounded-full border border-indigo-500/30 bg-indigo-500/10 px-2 py-0.5 text-[10px] font-medium text-indigo-300">
                        HITL
                      </span>
                    )}
                  </div>

                  {task.description && (
                    <p className="text-xs text-slate-300">{task.description}</p>
                  )}

                  <div className="grid grid-cols-2 gap-2">
                    <select
                      aria-label={`Mobile status for ${task.title}`}
                      value={task.status}
                      disabled={isBusy}
                      onChange={(e) =>
                        onQuickStatusChange(task, e.target.value as TaskStatus)
                      }
                      className={`rounded-md border px-2 py-1.5 text-xs font-medium ${
                        STATUS_STYLES[task.status]
                      }`}
                    >
                      <option value="TODO">TODO</option>
                      <option value="IN_PROGRESS">IN_PROGRESS</option>
                      <option value="COMPLETED">COMPLETED</option>
                    </select>

                    <select
                      aria-label={`Mobile priority for ${task.title}`}
                      value={task.priority}
                      disabled={isBusy}
                      onChange={(e) =>
                        onQuickPriorityChange(task, e.target.value as TaskPriority)
                      }
                      className={`rounded-md border px-2 py-1.5 text-xs font-medium ${
                        PRIORITY_STYLES[task.priority]
                      }`}
                    >
                      <option value="LOW">LOW</option>
                      <option value="MEDIUM">MEDIUM</option>
                      <option value="HIGH">HIGH</option>
                      <option value="URGENT">URGENT</option>
                    </select>
                  </div>

                  <div className="flex items-center justify-between pt-2 border-t border-slate-800 text-xs">
                    <span className={task.is_overdue ? "text-rose-300" : "text-slate-400"}>
                      {formatDueDate(task.due_date)}
                    </span>
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => onEditTask(task)}
                        className="rounded-md border border-slate-700 bg-slate-800 px-2.5 py-1 font-medium text-slate-200 cursor-pointer"
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        onClick={() => onDeleteTask(task)}
                        className="rounded-md border border-rose-500/30 bg-rose-500/10 px-2.5 py-1 font-medium text-rose-300 cursor-pointer"
                      >
                        Delete
                      </button>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>

          {/* Pagination */}
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>
              Showing {showingFrom}–{showingTo} of {total} tasks
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={offset === 0}
                onClick={() => onPageChange(Math.max(0, offset - limit))}
                className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-slate-200 hover:bg-slate-800 disabled:opacity-40 cursor-pointer"
              >
                Previous
              </button>
              <button
                type="button"
                disabled={offset + limit >= total}
                onClick={() => onPageChange(offset + limit)}
                className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-slate-200 hover:bg-slate-800 disabled:opacity-40 cursor-pointer"
              >
                Next
              </button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}

import { useCallback, useEffect, useState } from "react";
import { ConfirmDialog } from "./components/ConfirmDialog";
import { DashboardView } from "./components/DashboardView";
import { ProjectModal } from "./components/ProjectModal";
import { ProjectsView } from "./components/ProjectsView";
import { TaskModal } from "./components/TaskModal";
import { TasksView } from "./components/TasksView";
import {
  createProject,
  createTask,
  deleteProject,
  deleteTask,
  fetchDashboardStats,
  fetchDbHealthStatus,
  fetchHealthStatus,
  fetchProjects,
  fetchTasks,
  updateProject,
  updateTask,
} from "./lib/api";
import type {
  DashboardStats,
  DatabaseHealthResponse,
  HealthResponse,
  Project,
  ProjectCreatePayload,
  ProjectUpdatePayload,
  Task,
  TaskCreatePayload,
  TaskPriority,
  TaskStatus,
  TaskUpdatePayload,
} from "./types/api";

type ActiveTab = "dashboard" | "projects" | "tasks";

interface NotificationState {
  type: "success" | "error";
  message: string;
}

const TASKS_PAGE_SIZE = 10;

export function App() {
  const [activeTab, setActiveTab] = useState<ActiveTab>("dashboard");
  const [notification, setNotification] = useState<NotificationState | null>(null);

  // Health state
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [dbHealth, setDbHealth] = useState<DatabaseHealthResponse | null>(null);
  const [healthLoading, setHealthLoading] = useState(true);
  const [healthError, setHealthError] = useState<string | null>(null);

  // Dashboard stats state
  const [stats, setStats] = useState<DashboardStats | null>(null);
  const [statsLoading, setStatsLoading] = useState(true);
  const [statsError, setStatsError] = useState<string | null>(null);

  // Projects state
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectsLoading, setProjectsLoading] = useState(true);
  const [projectsError, setProjectsError] = useState<string | null>(null);
  const [projectSearch, setProjectSearch] = useState("");

  // Tasks state
  const [tasks, setTasks] = useState<Task[]>([]);
  const [tasksTotal, setTasksTotal] = useState(0);
  const [tasksLoading, setTasksLoading] = useState(true);
  const [tasksError, setTasksError] = useState<string | null>(null);
  const [selectedProjectId, setSelectedProjectId] = useState("");
  const [taskSearch, setTaskSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<TaskStatus | "">("");
  const [priorityFilter, setPriorityFilter] = useState<TaskPriority | "">("");
  const [sortBy, setSortBy] = useState<"created_at" | "due_date">("created_at");
  const [sortOrder, setSortOrder] = useState<"asc" | "desc">("desc");
  const [taskOffset, setTaskOffset] = useState(0);
  const [updatingTaskId, setUpdatingTaskId] = useState<string | null>(null);

  // Modal & confirmation state
  const [projectModalOpen, setProjectModalOpen] = useState(false);
  const [editingProject, setEditingProject] = useState<Project | null>(null);
  const [projectSubmitting, setProjectSubmitting] = useState(false);

  const [taskModalOpen, setTaskModalOpen] = useState(false);
  const [editingTask, setEditingTask] = useState<Task | null>(null);
  const [taskSubmitting, setTaskSubmitting] = useState(false);

  const [deletingProject, setDeletingProject] = useState<Project | null>(null);
  const [deletingTask, setDeletingTask] = useState<Task | null>(null);
  const [deleteSubmitting, setDeleteSubmitting] = useState(false);

  const notify = useCallback((type: "success" | "error", message: string) => {
    setNotification({ type, message });
  }, []);

  useEffect(() => {
    if (!notification) {
      return;
    }
    const timer = window.setTimeout(() => setNotification(null), 5000);
    return () => window.clearTimeout(timer);
  }, [notification]);

  const loadHealth = useCallback(async (signal?: AbortSignal) => {
    setHealthLoading(true);
    setHealthError(null);
    try {
      const [apiStatus, databaseStatus] = await Promise.all([
        fetchHealthStatus(signal),
        fetchDbHealthStatus(signal),
      ]);
      setHealth(apiStatus);
      setDbHealth(databaseStatus);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setHealth(null);
      setDbHealth(null);
      setHealthError(err instanceof Error ? err.message : "Unable to reach backend API");
    } finally {
      setHealthLoading(false);
    }
  }, []);

  const loadStats = useCallback(async (signal?: AbortSignal) => {
    setStatsLoading(true);
    setStatsError(null);
    try {
      const data = await fetchDashboardStats(signal);
      setStats(data);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setStatsError(err instanceof Error ? err.message : "Failed to load dashboard stats");
    } finally {
      setStatsLoading(false);
    }
  }, []);

  const loadProjects = useCallback(
    async (searchQuery: string, signal?: AbortSignal) => {
      setProjectsLoading(true);
      setProjectsError(null);
      try {
        const data = await fetchProjects({ search: searchQuery, limit: 100 }, signal);
        setProjects(data.items);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
        setProjectsError(err instanceof Error ? err.message : "Failed to load projects");
      } finally {
        setProjectsLoading(false);
      }
    },
    []
  );

  const loadTasks = useCallback(
    async (signal?: AbortSignal) => {
      setTasksLoading(true);
      setTasksError(null);
      try {
        const data = await fetchTasks(
          {
            project_id: selectedProjectId || undefined,
            status: statusFilter,
            priority: priorityFilter,
            search: taskSearch,
            sort_by: sortBy,
            sort_order: sortOrder,
            limit: TASKS_PAGE_SIZE,
            offset: taskOffset,
          },
          signal
        );
        setTasks(data.items);
        setTasksTotal(data.total);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
        setTasksError(err instanceof Error ? err.message : "Failed to load tasks");
      } finally {
        setTasksLoading(false);
      }
    },
    [selectedProjectId, statusFilter, priorityFilter, taskSearch, sortBy, sortOrder, taskOffset]
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadHealth(controller.signal);
    void loadStats(controller.signal);
    return () => controller.abort();
  }, [loadHealth, loadStats]);

  useEffect(() => {
    const controller = new AbortController();
    void loadProjects(projectSearch, controller.signal);
    return () => controller.abort();
  }, [loadProjects, projectSearch]);

  useEffect(() => {
    const controller = new AbortController();
    void loadTasks(controller.signal);
    return () => controller.abort();
  }, [loadTasks]);

  const refreshWorkspace = useCallback(async () => {
    await Promise.all([
      loadStats(),
      loadProjects(projectSearch),
      loadTasks(),
    ]);
  }, [loadStats, loadProjects, projectSearch, loadTasks]);

  const handleProjectSubmit = async (
    payload: ProjectCreatePayload | ProjectUpdatePayload
  ) => {
    setProjectSubmitting(true);
    try {
      if (editingProject) {
        await updateProject(editingProject.id, payload);
        notify("success", `Project "${payload.name ?? editingProject.name}" updated.`);
      } else {
        const created = await createProject(payload as ProjectCreatePayload);
        notify("success", `Project "${created.name}" created.`);
      }
      setProjectModalOpen(false);
      setEditingProject(null);
      await refreshWorkspace();
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Unable to save project.");
    } finally {
      setProjectSubmitting(false);
    }
  };

  const handleConfirmDeleteProject = async () => {
    if (!deletingProject) {
      return;
    }
    setDeleteSubmitting(true);
    try {
      await deleteProject(deletingProject.id);
      if (selectedProjectId === deletingProject.id) {
        setSelectedProjectId("");
        setTaskOffset(0);
      }
      notify("success", `Project "${deletingProject.name}" deleted.`);
      setDeletingProject(null);
      await refreshWorkspace();
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Unable to delete project.");
    } finally {
      setDeleteSubmitting(false);
    }
  };

  const handleTaskSubmit = async (
    targetProjectId: string,
    payload: TaskCreatePayload | TaskUpdatePayload
  ) => {
    setTaskSubmitting(true);
    try {
      if (editingTask) {
        await updateTask(editingTask.id, payload);
        notify("success", `Task "${payload.title ?? editingTask.title}" updated.`);
      } else {
        const created = await createTask(targetProjectId, payload as TaskCreatePayload);
        notify("success", `Task "${created.title}" created.`);
      }
      setTaskModalOpen(false);
      setEditingTask(null);
      await refreshWorkspace();
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Unable to save task.");
    } finally {
      setTaskSubmitting(false);
    }
  };

  const handleConfirmDeleteTask = async () => {
    if (!deletingTask) {
      return;
    }
    setDeleteSubmitting(true);
    try {
      await deleteTask(deletingTask.id);
      notify("success", `Task "${deletingTask.title}" deleted.`);
      setDeletingTask(null);
      if (tasks.length === 1 && taskOffset > 0) {
        setTaskOffset(Math.max(0, taskOffset - TASKS_PAGE_SIZE));
      }
      await refreshWorkspace();
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Unable to delete task.");
    } finally {
      setDeleteSubmitting(false);
    }
  };

  const handleQuickStatusChange = async (task: Task, nextStatus: TaskStatus) => {
    setUpdatingTaskId(task.id);
    try {
      await updateTask(task.id, { status: nextStatus });
      notify("success", `Updated "${task.title}" to ${nextStatus}.`);
      await Promise.all([loadTasks(), loadStats()]);
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Failed to update task status.");
    } finally {
      setUpdatingTaskId(null);
    }
  };

  const handleQuickPriorityChange = async (task: Task, nextPriority: TaskPriority) => {
    setUpdatingTaskId(task.id);
    try {
      await updateTask(task.id, { priority: nextPriority });
      notify("success", `Updated "${task.title}" priority to ${nextPriority}.`);
      await Promise.all([loadTasks(), loadStats()]);
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Failed to update task priority.");
    } finally {
      setUpdatingTaskId(null);
    }
  };

  const isBackendHealthy = health?.status === "ok" && !healthError;
  const isDbHealthy = Boolean(dbHealth?.connected);

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col">
      {/* Top Navigation */}
      <header className="border-b border-slate-800/80 bg-slate-950/90 backdrop-blur sticky top-0 z-30">
        <div className="mx-auto max-w-6xl px-6 py-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div className="flex items-center justify-between gap-4">
            <div className="flex items-center gap-3">
              <div className="h-9 w-9 rounded-lg bg-indigo-500/15 border border-indigo-400/30 flex items-center justify-center text-indigo-400 font-semibold text-sm">
                AF
              </div>
              <div>
                <h1 className="text-lg font-semibold tracking-tight text-white">AgentFlow</h1>
                <p className="text-xs text-slate-400">
                  Reliability-Aware Multi-Agent AI Orchestration Platform
                </p>
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between sm:justify-end gap-3">
            <nav className="flex items-center rounded-lg border border-slate-800 bg-slate-900/80 p-1" aria-label="Main navigation">
              {(
                [
                  { id: "dashboard", label: "Dashboard" },
                  { id: "projects", label: "Projects" },
                  { id: "tasks", label: "Tasks" },
                ] as const
              ).map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setActiveTab(item.id)}
                  className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
                    activeTab === item.id
                      ? "bg-indigo-600 text-white"
                      : "text-slate-300 hover:text-white hover:bg-slate-800"
                  }`}
                >
                  {item.label}
                </button>
              ))}
            </nav>

            <span
              className={`inline-flex items-center gap-2 rounded-full px-3 py-1 text-xs font-medium border ${
                healthLoading
                  ? "bg-slate-900 text-slate-300 border-slate-700"
                  : isBackendHealthy && isDbHealthy
                    ? "bg-emerald-500/10 text-emerald-300 border-emerald-500/30"
                    : "bg-amber-500/10 text-amber-300 border-amber-500/30"
              }`}
            >
              <span
                className={`h-2 w-2 rounded-full ${
                  healthLoading
                    ? "bg-slate-400"
                    : isBackendHealthy && isDbHealthy
                      ? "bg-emerald-400"
                      : "bg-amber-400"
                }`}
              />
              {healthLoading
                ? "Checking..."
                : isBackendHealthy && isDbHealthy
                  ? "API & DB Connected"
                  : isBackendHealthy
                    ? "API Up • DB Offline"
                    : "Backend Unreachable"}
            </span>
          </div>
        </div>
      </header>

      {/* Notification Banner */}
      {notification && (
        <div className="mx-auto w-full max-w-6xl px-6 pt-4">
          <div
            role="status"
            className={`rounded-xl border px-4 py-3 text-sm flex items-center justify-between gap-4 ${
              notification.type === "success"
                ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-200"
                : "border-rose-500/30 bg-rose-500/10 text-rose-200"
            }`}
          >
            <span>{notification.message}</span>
            <button
              type="button"
              onClick={() => setNotification(null)}
              className="text-xs opacity-80 hover:opacity-100 cursor-pointer"
            >
              Dismiss
            </button>
          </div>
        </div>
      )}

      {/* Main Content */}
      <main className="flex-1 mx-auto w-full max-w-6xl px-6 py-8">
        {activeTab === "dashboard" && (
          <DashboardView
            stats={stats}
            statsLoading={statsLoading}
            statsError={statsError}
            health={health}
            dbHealth={dbHealth}
            healthLoading={healthLoading}
            healthError={healthError}
            onRefresh={() => {
              void loadHealth();
              void loadStats();
            }}
            onCreateProject={() => {
              setEditingProject(null);
              setProjectModalOpen(true);
            }}
            onCreateTask={() => {
              if (projects.length === 0) {
                notify("error", "Create a project first before adding tasks.");
                setActiveTab("projects");
                return;
              }
              setEditingTask(null);
              setTaskModalOpen(true);
            }}
            onNavigate={(tab) => setActiveTab(tab)}
          />
        )}

        {activeTab === "projects" && (
          <ProjectsView
            projects={projects}
            loading={projectsLoading}
            error={projectsError}
            search={projectSearch}
            onSearchChange={setProjectSearch}
            onCreateProject={() => {
              setEditingProject(null);
              setProjectModalOpen(true);
            }}
            onEditProject={(project) => {
              setEditingProject(project);
              setProjectModalOpen(true);
            }}
            onDeleteProject={(project) => setDeletingProject(project)}
            onOpenProjectTasks={(project) => {
              setSelectedProjectId(project.id);
              setTaskOffset(0);
              setActiveTab("tasks");
            }}
          />
        )}

        {activeTab === "tasks" && (
          <TasksView
            tasks={tasks}
            total={tasksTotal}
            projects={projects}
            loading={tasksLoading}
            error={tasksError}
            selectedProjectId={selectedProjectId}
            search={taskSearch}
            statusFilter={statusFilter}
            priorityFilter={priorityFilter}
            sortBy={sortBy}
            sortOrder={sortOrder}
            limit={TASKS_PAGE_SIZE}
            offset={taskOffset}
            updatingTaskId={updatingTaskId}
            onProjectFilterChange={(id) => {
              setSelectedProjectId(id);
              setTaskOffset(0);
            }}
            onSearchChange={(val) => {
              setTaskSearch(val);
              setTaskOffset(0);
            }}
            onStatusFilterChange={(val) => {
              setStatusFilter(val);
              setTaskOffset(0);
            }}
            onPriorityFilterChange={(val) => {
              setPriorityFilter(val);
              setTaskOffset(0);
            }}
            onSortChange={(nextBy, nextOrder) => {
              setSortBy(nextBy);
              setSortOrder(nextOrder);
              setTaskOffset(0);
            }}
            onPageChange={(nextOffset) => setTaskOffset(nextOffset)}
            onCreateTask={() => {
              setEditingTask(null);
              setTaskModalOpen(true);
            }}
            onEditTask={(task) => {
              setEditingTask(task);
              setTaskModalOpen(true);
            }}
            onDeleteTask={(task) => setDeletingTask(task)}
            onQuickStatusChange={(task, nextStatus) =>
              void handleQuickStatusChange(task, nextStatus)
            }
            onQuickPriorityChange={(task, nextPriority) =>
              void handleQuickPriorityChange(task, nextPriority)
            }
          />
        )}
      </main>

      {/* Footer */}
      <footer className="border-t border-slate-800/80 py-4 px-6 text-center text-xs text-slate-500">
        AgentFlow • Phase 3 Project & Task Management
      </footer>

      {/* Modals */}
      <ProjectModal
        open={projectModalOpen}
        project={editingProject}
        submitting={projectSubmitting}
        onClose={() => {
          setProjectModalOpen(false);
          setEditingProject(null);
        }}
        onSubmit={handleProjectSubmit}
      />

      <TaskModal
        open={taskModalOpen}
        task={editingTask}
        projects={projects}
        defaultProjectId={selectedProjectId}
        submitting={taskSubmitting}
        onClose={() => {
          setTaskModalOpen(false);
          setEditingTask(null);
        }}
        onSubmit={handleTaskSubmit}
      />

      <ConfirmDialog
        open={Boolean(deletingProject)}
        title="Delete Project"
        message={
          deletingProject
            ? `Are you sure you want to delete "${deletingProject.name}"? This will permanently delete its ${deletingProject.task_count} associated task(s).`
            : ""
        }
        confirmLabel="Delete Project"
        submitting={deleteSubmitting}
        onCancel={() => setDeletingProject(null)}
        onConfirm={() => void handleConfirmDeleteProject()}
      />

      <ConfirmDialog
        open={Boolean(deletingTask)}
        title="Delete Task"
        message={
          deletingTask
            ? `Are you sure you want to permanently delete "${deletingTask.title}"?`
            : ""
        }
        confirmLabel="Delete Task"
        submitting={deleteSubmitting}
        onCancel={() => setDeletingTask(null)}
        onConfirm={() => void handleConfirmDeleteTask()}
      />
    </div>
  );
}

export default App;

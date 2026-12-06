import type {
  DashboardStats,
  DatabaseHealthResponse,
  HealthResponse,
} from "../types/api";

interface DashboardViewProps {
  stats: DashboardStats | null;
  statsLoading: boolean;
  statsError: string | null;
  health: HealthResponse | null;
  dbHealth: DatabaseHealthResponse | null;
  healthLoading: boolean;
  healthError: string | null;
  onRefresh: () => void;
  onCreateProject: () => void;
  onCreateTask: () => void;
  onNavigate: (tab: "projects" | "tasks") => void;
}

export function DashboardView({
  stats,
  statsLoading,
  statsError,
  health,
  dbHealth,
  healthLoading,
  healthError,
  onRefresh,
  onCreateProject,
  onCreateTask,
  onNavigate,
}: DashboardViewProps) {
  const statCards = [
    {
      label: "Total Projects",
      value: stats?.total_projects ?? 0,
      accent: "text-white",
      border: "border-slate-800",
    },
    {
      label: "Total Tasks",
      value: stats?.total_tasks ?? 0,
      accent: "text-indigo-300",
      border: "border-slate-800",
    },
    {
      label: "Pending (TODO)",
      value: stats?.pending_tasks ?? 0,
      accent: "text-slate-200",
      border: "border-slate-800",
    },
    {
      label: "In Progress",
      value: stats?.in_progress_tasks ?? 0,
      accent: "text-sky-300",
      border: "border-sky-500/20",
    },
    {
      label: "Completed",
      value: stats?.completed_tasks ?? 0,
      accent: "text-emerald-300",
      border: "border-emerald-500/20",
    },
    {
      label: "High / Urgent",
      value: stats?.high_priority_tasks ?? 0,
      accent: "text-amber-300",
      border: "border-amber-500/20",
    },
    {
      label: "Overdue",
      value: stats?.overdue_tasks ?? 0,
      accent: (stats?.overdue_tasks ?? 0) > 0 ? "text-rose-300" : "text-slate-300",
      border: (stats?.overdue_tasks ?? 0) > 0 ? "border-rose-500/30" : "border-slate-800",
    },
  ];

  return (
    <div className="space-y-8">
      {/* Hero & Quick Actions */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/60 p-6 sm:p-8 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-6">
        <div className="space-y-2.5 max-w-2xl">
          <span className="inline-flex items-center rounded-md bg-indigo-500/10 px-2.5 py-1 text-xs font-medium text-indigo-300 ring-1 ring-inset ring-indigo-500/25">
            Phase 3 — Project & Task Management
          </span>
          <h2 className="text-2xl sm:text-3xl font-semibold tracking-tight text-white">
            Orchestration Operations Overview
          </h2>
          <p className="text-sm sm:text-base text-slate-300 leading-relaxed">
            Manage AgentFlow projects, prioritize execution tasks, track human-in-the-loop
            verification requirements, and monitor live PostgreSQL metrics.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={onCreateProject}
            className="rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-medium text-white hover:bg-indigo-500 transition-colors cursor-pointer"
          >
            + New Project
          </button>
          <button
            type="button"
            onClick={onCreateTask}
            className="rounded-lg border border-slate-700 bg-slate-800 px-4 py-2.5 text-sm font-medium text-slate-100 hover:bg-slate-700 transition-colors cursor-pointer"
          >
            + New Task
          </button>
          <button
            type="button"
            onClick={onRefresh}
            disabled={statsLoading || healthLoading}
            className="rounded-lg border border-slate-700 bg-slate-900 px-3.5 py-2.5 text-sm font-medium text-slate-300 hover:bg-slate-800 disabled:opacity-50 cursor-pointer"
          >
            {statsLoading ? "Refreshing..." : "Refresh"}
          </button>
        </div>
      </section>

      {/* Live PostgreSQL Statistics */}
      <section className="space-y-4">
        <div className="flex items-center justify-between gap-4">
          <h3 className="text-sm font-semibold uppercase tracking-wider text-slate-400">
            Live Workspace Statistics
          </h3>
          <div className="flex items-center gap-3 text-xs">
            <button
              type="button"
              onClick={() => onNavigate("projects")}
              className="text-indigo-400 hover:text-indigo-300 cursor-pointer"
            >
              Browse Projects →
            </button>
            <button
              type="button"
              onClick={() => onNavigate("tasks")}
              className="text-indigo-400 hover:text-indigo-300 cursor-pointer"
            >
              Manage Tasks →
            </button>
          </div>
        </div>

        {statsError ? (
          <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-4 text-sm text-rose-200">
            <p className="font-medium">Unable to load dashboard statistics</p>
            <p className="mt-1 text-xs text-rose-300">{statsError}</p>
          </div>
        ) : statsLoading && !stats ? (
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-7 gap-4">
            {statCards.map((card) => (
              <div
                key={card.label}
                className="rounded-xl border border-slate-800 bg-slate-900/40 p-4 space-y-3"
              >
                <div className="h-3 w-20 rounded bg-slate-800" />
                <div className="h-7 w-12 rounded bg-slate-800" />
              </div>
            ))}
          </div>
        ) : (
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-7 gap-4">
            {statCards.map((card) => (
              <div
                key={card.label}
                className={`rounded-xl border ${card.border} bg-slate-900/50 p-4 space-y-1.5`}
              >
                <p className="text-xs font-medium text-slate-400">{card.label}</p>
                <p className={`text-2xl font-semibold tabular-nums ${card.accent}`}>
                  {card.value}
                </p>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Platform Health Telemetry */}
      <section className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              FastAPI Service Health
            </h3>
            <span className="font-mono text-xs text-slate-400">/api/health</span>
          </div>
          {healthError ? (
            <p className="text-xs text-rose-300">{healthError}</p>
          ) : health ? (
            <dl className="grid grid-cols-2 gap-y-2 text-xs">
              <dt className="text-slate-400">Status</dt>
              <dd className="font-mono text-emerald-400 text-right">{health.status}</dd>
              <dt className="text-slate-400">Service</dt>
              <dd className="text-slate-200 text-right">{health.service}</dd>
              <dt className="text-slate-400">Version</dt>
              <dd className="font-mono text-slate-200 text-right">{health.version}</dd>
              <dt className="text-slate-400">Environment</dt>
              <dd className="text-slate-200 text-right">{health.environment}</dd>
            </dl>
          ) : (
            <p className="text-xs text-slate-400">Checking backend...</p>
          )}
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              PostgreSQL Database Health
            </h3>
            <span className="font-mono text-xs text-slate-400">/api/health/db</span>
          </div>
          {dbHealth ? (
            <dl className="grid grid-cols-2 gap-y-2 text-xs">
              <dt className="text-slate-400">Status</dt>
              <dd
                className={`font-mono text-right ${
                  dbHealth.connected ? "text-emerald-400" : "text-rose-400"
                }`}
              >
                {dbHealth.connected ? "connected" : "disconnected"}
              </dd>
              <dt className="text-slate-400">Engine</dt>
              <dd className="text-slate-200 text-right">{dbHealth.database}</dd>
              <dt className="text-slate-400">Latency</dt>
              <dd className="font-mono text-slate-200 text-right">
                {dbHealth.latency_ms !== null ? `${dbHealth.latency_ms} ms` : "—"}
              </dd>
              <dt className="text-slate-400">Detail</dt>
              <dd className="text-slate-300 text-right truncate" title={dbHealth.detail}>
                {dbHealth.detail}
              </dd>
            </dl>
          ) : (
            <p className="text-xs text-slate-400">Checking database...</p>
          )}
        </div>
      </section>
    </div>
  );
}

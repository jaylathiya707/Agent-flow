import type { Project } from "../types/api";

interface ProjectsViewProps {
  projects: Project[];
  loading: boolean;
  error: string | null;
  search: string;
  onSearchChange: (value: string) => void;
  onCreateProject: () => void;
  onEditProject: (project: Project) => void;
  onDeleteProject: (project: Project) => void;
  onOpenProjectTasks: (project: Project) => void;
}

export function ProjectsView({
  projects,
  loading,
  error,
  search,
  onSearchChange,
  onCreateProject,
  onEditProject,
  onDeleteProject,
  onOpenProjectTasks,
}: ProjectsViewProps) {
  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight text-white">Projects</h2>
          <p className="text-sm text-slate-400">
            Organize orchestration objectives and track task counts per workspace.
          </p>
        </div>

        <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-3">
          <input
            type="search"
            value={search}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="Search projects..."
            aria-label="Search projects"
            className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none sm:w-60"
          />
          <button
            type="button"
            onClick={onCreateProject}
            className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 transition-colors cursor-pointer"
          >
            + New Project
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-4 text-sm text-rose-200">
          {error}
        </div>
      )}

      {loading ? (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {[1, 2, 3].map((item) => (
            <div
              key={item}
              className="rounded-xl border border-slate-800 bg-slate-900/40 p-5 space-y-4"
            >
              <div className="h-5 w-40 rounded bg-slate-800" />
              <div className="h-4 w-full rounded bg-slate-800" />
              <div className="h-8 w-24 rounded bg-slate-800" />
            </div>
          ))}
        </div>
      ) : projects.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-800 bg-slate-900/30 p-10 text-center space-y-3">
          <h3 className="text-base font-medium text-white">
            {search ? "No matching projects" : "No projects yet"}
          </h3>
          <p className="text-sm text-slate-400 max-w-md mx-auto">
            {search
              ? "Try adjusting your project search query."
              : "Create your first AgentFlow project to start organizing and tracking tasks."}
          </p>
          {!search && (
            <button
              type="button"
              onClick={onCreateProject}
              className="mt-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 cursor-pointer"
            >
              Create First Project
            </button>
          )}
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {projects.map((project) => (
            <article
              key={project.id}
              className="rounded-xl border border-slate-800 bg-slate-900/50 p-5 flex flex-col justify-between gap-5"
            >
              <div className="space-y-3">
                <div className="flex items-start justify-between gap-2">
                  <h3 className="text-base font-semibold text-white leading-snug">
                    {project.name}
                  </h3>
                  <div className="flex items-center gap-1.5 shrink-0">
                    {project.is_archived && (
                      <span className="rounded-full border border-slate-700 bg-slate-800 px-2 py-0.5 text-[11px] font-medium text-slate-300">
                        Archived
                      </span>
                    )}
                    <span className="rounded-full border border-indigo-500/30 bg-indigo-500/10 px-2.5 py-0.5 text-xs font-medium text-indigo-300">
                      {project.task_count} {project.task_count === 1 ? "task" : "tasks"}
                    </span>
                  </div>
                </div>

                <p className="text-sm text-slate-400 line-clamp-3 min-h-[2.5rem]">
                  {project.description || "No description provided."}
                </p>
              </div>

              <div className="border-t border-slate-800/80 pt-4 flex items-center justify-between gap-2">
                <button
                  type="button"
                  onClick={() => onOpenProjectTasks(project)}
                  className="text-xs font-medium text-indigo-400 hover:text-indigo-300 cursor-pointer"
                >
                  View Tasks →
                </button>

                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => onEditProject(project)}
                    className="rounded-md border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs font-medium text-slate-200 hover:bg-slate-700 cursor-pointer"
                  >
                    Edit
                  </button>
                  <button
                    type="button"
                    onClick={() => onDeleteProject(project)}
                    className="rounded-md border border-rose-500/30 bg-rose-500/10 px-2.5 py-1 text-xs font-medium text-rose-300 hover:bg-rose-500/20 cursor-pointer"
                  >
                    Delete
                  </button>
                </div>
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}

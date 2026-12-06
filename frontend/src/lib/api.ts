import type {
  DashboardStats,
  DatabaseHealthResponse,
  HealthResponse,
  Project,
  ProjectCreatePayload,
  ProjectListResponse,
  ProjectUpdatePayload,
  Task,
  TaskCreatePayload,
  TaskListResponse,
  TaskQueryParams,
  TaskUpdatePayload,
} from "../types/api";

export type { HealthResponse } from "../types/api";

const configuredBaseUrl = (import.meta.env.VITE_API_BASE_URL ?? "").trim().replace(/\/+$/, "");

/**
 * Resolve API endpoint path against optional VITE_API_BASE_URL.
 * When unset, relative `/api/...` paths use Vite's dev proxy to FastAPI.
 */
function buildApiUrl(path: string, query?: Record<string, string | number | undefined>): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const base = configuredBaseUrl ? `${configuredBaseUrl}${normalizedPath}` : normalizedPath;

  if (!query) {
    return base;
  }

  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== "") {
      params.set(key, String(value));
    }
  }
  const qs = params.toString();
  return qs ? `${base}?${qs}` : base;
}

async function parseErrorMessage(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as {
      detail?: string | Array<{ msg?: string; loc?: Array<string | number> }>;
    };
    if (typeof body.detail === "string" && body.detail.trim()) {
      return body.detail;
    }
    if (Array.isArray(body.detail) && body.detail.length > 0) {
      return body.detail
        .map((item) => item.msg || "Validation error")
        .join("; ");
    }
  } catch {
    // Fall back to HTTP status string if body is not JSON.
  }
  return `Request failed with HTTP ${response.status}`;
}

async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
  query?: Record<string, string | number | undefined>
): Promise<T> {
  const headers = new Headers(options.headers);
  headers.set("Accept", "application/json");
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const response = await fetch(buildApiUrl(path, query), {
    ...options,
    headers,
  });

  if (!response.ok) {
    throw new Error(await parseErrorMessage(response));
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

export async function fetchHealthStatus(signal?: AbortSignal): Promise<HealthResponse> {
  return apiRequest<HealthResponse>("/api/health", { method: "GET", signal });
}

export async function fetchDbHealthStatus(
  signal?: AbortSignal
): Promise<DatabaseHealthResponse> {
  const response = await fetch(buildApiUrl("/api/health/db"), {
    method: "GET",
    headers: { Accept: "application/json" },
    signal,
  });
  // Both 200 and 503 return structured DatabaseHealthResponse payloads.
  if (response.status === 200 || response.status === 503) {
    return (await response.json()) as DatabaseHealthResponse;
  }
  throw new Error(await parseErrorMessage(response));
}

export async function fetchDashboardStats(signal?: AbortSignal): Promise<DashboardStats> {
  return apiRequest<DashboardStats>("/api/dashboard/stats", { method: "GET", signal });
}

export async function fetchProjects(
  params: { search?: string; limit?: number; offset?: number } = {},
  signal?: AbortSignal
): Promise<ProjectListResponse> {
  return apiRequest<ProjectListResponse>(
    "/api/projects",
    { method: "GET", signal },
    {
      search: params.search,
      limit: params.limit,
      offset: params.offset,
    }
  );
}

export async function createProject(payload: ProjectCreatePayload): Promise<Project> {
  return apiRequest<Project>("/api/projects", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateProject(
  projectId: string,
  payload: ProjectUpdatePayload
): Promise<Project> {
  return apiRequest<Project>(`/api/projects/${projectId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function deleteProject(projectId: string): Promise<void> {
  return apiRequest<void>(`/api/projects/${projectId}`, { method: "DELETE" });
}

export async function fetchTasks(
  params: TaskQueryParams = {},
  signal?: AbortSignal
): Promise<TaskListResponse> {
  const endpoint = params.project_id
    ? `/api/projects/${params.project_id}/tasks`
    : "/api/tasks";
  return apiRequest<TaskListResponse>(
    endpoint,
    { method: "GET", signal },
    {
      status: params.status,
      priority: params.priority,
      search: params.search,
      sort_by: params.sort_by,
      sort_order: params.sort_order,
      limit: params.limit,
      offset: params.offset,
    }
  );
}

export async function createTask(
  projectId: string,
  payload: TaskCreatePayload
): Promise<Task> {
  return apiRequest<Task>(`/api/projects/${projectId}/tasks`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateTask(
  taskId: string,
  payload: TaskUpdatePayload
): Promise<Task> {
  return apiRequest<Task>(`/api/tasks/${taskId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function deleteTask(taskId: string): Promise<void> {
  return apiRequest<void>(`/api/tasks/${taskId}`, { method: "DELETE" });
}

import type {
  AgentMemoryCreatePayload,
  AgentMemoryItem,
  AgentMemoryListResponse,
  ApprovalApprovePayload,
  ApprovalAuditLogListResponse,
  ApprovalDecisionResponse,
  ApprovalPolicyCreatePayload,
  ApprovalPolicyItem,
  ApprovalPolicyListResponse,
  ApprovalPolicyUpdatePayload,
  ApprovalRejectPayload,
  ApprovalRequestItem,
  ApprovalRequestListResponse,
  CircuitBreakerListResponse,
  CircuitBreakerResetPayload,
  CircuitBreakerResetResponse,
  DashboardStats,
  DatabaseHealthResponse,
  ExecutionEventsResponse,
  ExecutionHistoryClearResponse,
  ExecutionListResponse,
  ExecutionRetryPayload,
  ExecutionSession,
  ExecutionStartPayload,
  ExecutionStatus,
  ExternalToolDefinition,
  ExternalToolExecutePayload,
  ExternalToolExecution,
  ExternalToolExecutionListResponse,
  ExternalToolListResponse,
  FailureAnalyticsListResponse,
  GovernanceNotificationItem,
  GovernanceNotificationListResponse,
  GovernanceNotificationReadAllResponse,
  HealthResponse,
  KnowledgeDocumentDetail,
  KnowledgeDocumentListResponse,
  LoginPayload,
  MemoryCapabilities,
  MemoryScope,
  MemorySearchResponse,
  MetricsInterval,
  PlanApprovePayload,
  PlanApproveResponse,
  PlanStatus,
  PlanValidationReport,
  PlannerGeneratePayload,
  PlanningHistoryClearResponse,
  PlanningHistoryResponse,
  PlanningSession,
  Project,
  ProjectCreatePayload,
  ProjectListResponse,
  ProjectUpdatePayload,
  RAGRetrieveResponse,
  ReadinessResponse,
  RegisterPayload,
  ReliabilityAlertAcknowledgeResponse,
  ReliabilityAlertListResponse,
  ReliabilityMetricsResponse,
  ReliabilityOverviewResponse,
  ResearchGeneratePayload,
  ResearchHistoryResponse,
  ResearchReport,
  StaleExecutionListResponse,
  StaleExecutionRecoverPayload,
  StaleExecutionRecoverResponse,
  Task,
  TaskCreatePayload,
  TaskListResponse,
  TaskQueryParams,
  TaskUpdatePayload,
  TokenResponse,
  User,
  WorkflowApprovePayload,
  WorkflowHistoryClearResponse,
  WorkflowListResponse,
  WorkflowRun,
  WorkflowStartPayload,
  WorkflowStatus,
} from "../types/api";

export type { HealthResponse } from "../types/api";

const configuredBaseUrl = (import.meta.env?.VITE_API_BASE_URL ?? "").trim().replace(/\/+$/, "");

// Access token is kept strictly in memory (never localStorage or sessionStorage).
let inMemoryAccessToken: string | null = null;
let inFlightRefresh: Promise<TokenResponse | null> | null = null;
let sessionExpiredCallback: (() => void) | null = null;

export function setAccessToken(token: string | null): void {
  inMemoryAccessToken = token;
}

export function clearAccessToken(): void {
  inMemoryAccessToken = null;
}

export function setSessionExpiredHandler(handler: (() => void) | null): void {
  sessionExpiredCallback = handler;
}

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
      return body.detail.map((item) => item.msg || "Validation error").join("; ");
    }
  } catch {
    // Fall back to HTTP status string if body is not JSON.
  }
  return `Request failed with HTTP ${response.status}`;
}

async function performRefreshRequest(): Promise<TokenResponse | null> {
  if (inFlightRefresh) {
    return inFlightRefresh;
  }

  inFlightRefresh = (async () => {
    try {
      const response = await fetch(buildApiUrl("/api/auth/refresh"), {
        method: "POST",
        credentials: "include",
        headers: { Accept: "application/json" },
      });
      if (!response.ok) {
        clearAccessToken();
        return null;
      }
      const data = (await response.json()) as TokenResponse;
      setAccessToken(data.access_token);
      return data;
    } catch {
      clearAccessToken();
      return null;
    } finally {
      inFlightRefresh = null;
    }
  })();

  return inFlightRefresh;
}

interface ApiRequestConfig {
  auth?: boolean;
  retryOnUnauthorized?: boolean;
}

async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
  query?: Record<string, string | number | undefined>,
  config: ApiRequestConfig = { auth: true, retryOnUnauthorized: true }
): Promise<T> {
  const headers = new Headers(options.headers);
  headers.set("Accept", "application/json");
  if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (config.auth !== false && inMemoryAccessToken) {
    headers.set("Authorization", `Bearer ${inMemoryAccessToken}`);
  }

  const response = await fetch(buildApiUrl(path, query), {
    ...options,
    credentials: "include",
    headers,
  });

  if (
    response.status === 401 &&
    config.auth !== false &&
    config.retryOnUnauthorized !== false &&
    !options.signal?.aborted
  ) {
    const refreshed = await performRefreshRequest();
    if (refreshed) {
      return apiRequest<T>(path, options, query, {
        ...config,
        retryOnUnauthorized: false,
      });
    }
    sessionExpiredCallback?.();
  }

  if (!response.ok) {
    throw new Error(await parseErrorMessage(response));
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

export async function fetchHealthStatus(signal?: AbortSignal): Promise<HealthResponse> {
  return apiRequest<HealthResponse>(
    "/api/health",
    { method: "GET", signal },
    undefined,
    { auth: false, retryOnUnauthorized: false }
  );
}

export async function fetchDbHealthStatus(
  signal?: AbortSignal
): Promise<DatabaseHealthResponse> {
  const response = await fetch(buildApiUrl("/api/health/db"), {
    method: "GET",
    credentials: "include",
    headers: { Accept: "application/json" },
    signal,
  });
  if (response.status === 200 || response.status === 503) {
    return (await response.json()) as DatabaseHealthResponse;
  }
  throw new Error(await parseErrorMessage(response));
}

export async function registerUser(payload: RegisterPayload): Promise<User> {
  return apiRequest<User>(
    "/api/auth/register",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    undefined,
    { auth: false, retryOnUnauthorized: false }
  );
}

export async function loginUser(payload: LoginPayload): Promise<TokenResponse> {
  const result = await apiRequest<TokenResponse>(
    "/api/auth/login",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    undefined,
    { auth: false, retryOnUnauthorized: false }
  );
  setAccessToken(result.access_token);
  return result;
}

export async function refreshSession(): Promise<TokenResponse | null> {
  return performRefreshRequest();
}

export async function logoutUser(): Promise<void> {
  try {
    await apiRequest<{ detail: string }>(
      "/api/auth/logout",
      { method: "POST" },
      undefined,
      { auth: false, retryOnUnauthorized: false }
    );
  } finally {
    clearAccessToken();
  }
}

export async function fetchCurrentUser(signal?: AbortSignal): Promise<User> {
  return apiRequest<User>("/api/auth/me", { method: "GET", signal });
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

export async function generatePlan(
  payload: PlannerGeneratePayload
): Promise<PlanningSession> {
  return apiRequest<PlanningSession>("/api/planner/generate", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function validatePlan(payload: {
  plan_title: string;
  plan_summary: string;
  objective: string;
  goal_analysis: PlanningSession["goal_analysis"];
  milestones: PlanningSession["milestones"];
  tasks: Array<{
    temp_id: string;
    title: string;
    description: string;
    priority: string;
    estimated_hours: number;
    milestone_key: string;
    dependencies: string[];
    execution_order: number;
    requires_human_approval: boolean;
    subtasks: PlanningSession["tasks"][number]["subtasks"];
  }>;
  risks: string[];
  assumptions: string[];
}): Promise<PlanValidationReport> {
  return apiRequest<PlanValidationReport>("/api/planner/validate", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchPlanningHistory(
  params: { status?: PlanStatus | ""; limit?: number; offset?: number } = {},
  signal?: AbortSignal
): Promise<PlanningHistoryResponse> {
  return apiRequest<PlanningHistoryResponse>(
    "/api/planner/history",
    { method: "GET", signal },
    {
      status: params.status,
      limit: params.limit,
      offset: params.offset,
    }
  );
}

export async function fetchPlanningSession(
  planId: string,
  signal?: AbortSignal
): Promise<PlanningSession> {
  return apiRequest<PlanningSession>(`/api/planner/${planId}`, {
    method: "GET",
    signal,
  });
}

export async function approvePlan(
  planId: string,
  payload?: PlanApprovePayload
): Promise<PlanApproveResponse> {
  return apiRequest<PlanApproveResponse>(`/api/planner/${planId}/approve`, {
    method: "POST",
    body: payload ? JSON.stringify(payload) : undefined,
  });
}

export async function rejectPlan(
  planId: string,
  reason?: string
): Promise<PlanningSession> {
  return apiRequest<PlanningSession>(`/api/planner/${planId}/reject`, {
    method: "POST",
    body: reason ? JSON.stringify({ reason }) : undefined,
  });
}

export async function deletePlan(planId: string): Promise<void> {
  return apiRequest<void>(`/api/planner/${planId}`, { method: "DELETE" });
}

export async function clearPlanHistory(): Promise<PlanningHistoryClearResponse> {
  return apiRequest<PlanningHistoryClearResponse>("/api/planner/history", {
    method: "DELETE",
  });
}

export async function generateResearch(
  payload: ResearchGeneratePayload
): Promise<ResearchReport> {
  return apiRequest<ResearchReport>("/api/research/generate", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchResearchHistory(
  params: { limit?: number; offset?: number } = {},
  signal?: AbortSignal
): Promise<ResearchHistoryResponse> {
  return apiRequest<ResearchHistoryResponse>(
    "/api/research/history",
    { method: "GET", signal },
    {
      limit: params.limit,
      offset: params.offset,
    }
  );
}

export async function fetchResearchReport(
  researchId: string,
  signal?: AbortSignal
): Promise<ResearchReport> {
  return apiRequest<ResearchReport>(`/api/research/${researchId}`, {
    method: "GET",
    signal,
  });
}

export async function deleteResearchReport(researchId: string): Promise<void> {
  return apiRequest<void>(`/api/research/${researchId}`, { method: "DELETE" });
}

export async function startExecution(
  payload: ExecutionStartPayload
): Promise<ExecutionSession> {
  return apiRequest<ExecutionSession>("/api/executions/start", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchExecutions(
  params: {
    status?: ExecutionStatus | "";
    project_id?: string;
    limit?: number;
    offset?: number;
  } = {},
  signal?: AbortSignal
): Promise<ExecutionListResponse> {
  return apiRequest<ExecutionListResponse>(
    "/api/executions",
    { method: "GET", signal },
    {
      status: params.status,
      project_id: params.project_id,
      limit: params.limit,
      offset: params.offset,
    }
  );
}

export async function fetchExecutionSession(
  executionId: string,
  signal?: AbortSignal
): Promise<ExecutionSession> {
  return apiRequest<ExecutionSession>(`/api/executions/${executionId}`, {
    method: "GET",
    signal,
  });
}

export async function fetchExecutionEvents(
  executionId: string,
  signal?: AbortSignal
): Promise<ExecutionEventsResponse> {
  return apiRequest<ExecutionEventsResponse>(
    `/api/executions/${executionId}/events`,
    { method: "GET", signal }
  );
}

export async function cancelExecution(executionId: string): Promise<ExecutionSession> {
  return apiRequest<ExecutionSession>(`/api/executions/${executionId}/cancel`, {
    method: "POST",
  });
}

export async function retryExecution(
  executionId: string,
  payload?: ExecutionRetryPayload
): Promise<ExecutionSession> {
  return apiRequest<ExecutionSession>(`/api/executions/${executionId}/retry`, {
    method: "POST",
    body: payload ? JSON.stringify(payload) : undefined,
  });
}

export async function deleteExecution(executionId: string): Promise<void> {
  return apiRequest<void>(`/api/executions/${executionId}`, { method: "DELETE" });
}

export async function clearExecutionHistory(): Promise<ExecutionHistoryClearResponse> {
  return apiRequest<ExecutionHistoryClearResponse>("/api/executions", {
    method: "DELETE",
  });
}

export async function startWorkflow(
  payload: WorkflowStartPayload
): Promise<WorkflowRun> {
  return apiRequest<WorkflowRun>("/api/orchestration/start", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchWorkflows(
  params: { status?: WorkflowStatus | ""; limit?: number; offset?: number } = {},
  signal?: AbortSignal
): Promise<WorkflowListResponse> {
  return apiRequest<WorkflowListResponse>(
    "/api/orchestration",
    { method: "GET", signal },
    {
      status: params.status,
      limit: params.limit,
      offset: params.offset,
    }
  );
}

export async function fetchWorkflow(
  workflowId: string,
  signal?: AbortSignal
): Promise<WorkflowRun> {
  return apiRequest<WorkflowRun>(`/api/orchestration/${workflowId}`, {
    method: "GET",
    signal,
  });
}

export async function approveWorkflow(
  workflowId: string,
  payload?: WorkflowApprovePayload
): Promise<WorkflowRun> {
  return apiRequest<WorkflowRun>(`/api/orchestration/${workflowId}/approve`, {
    method: "POST",
    body: payload ? JSON.stringify(payload) : undefined,
  });
}

export async function rejectWorkflow(
  workflowId: string,
  reason?: string
): Promise<WorkflowRun> {
  return apiRequest<WorkflowRun>(`/api/orchestration/${workflowId}/reject`, {
    method: "POST",
    body: reason ? JSON.stringify({ reason }) : undefined,
  });
}

export async function resumeWorkflow(workflowId: string): Promise<WorkflowRun> {
  return apiRequest<WorkflowRun>(`/api/orchestration/${workflowId}/resume`, {
    method: "POST",
  });
}

export async function cancelWorkflow(workflowId: string): Promise<WorkflowRun> {
  return apiRequest<WorkflowRun>(`/api/orchestration/${workflowId}/cancel`, {
    method: "POST",
  });
}

export async function deleteWorkflow(workflowId: string): Promise<void> {
  return apiRequest<void>(`/api/orchestration/${workflowId}`, { method: "DELETE" });
}

export async function clearWorkflowHistory(): Promise<WorkflowHistoryClearResponse> {
  return apiRequest<WorkflowHistoryClearResponse>("/api/orchestration", {
    method: "DELETE",
  });
}

export async function fetchMemoryCapabilities(
  signal?: AbortSignal
): Promise<MemoryCapabilities> {
  return apiRequest<MemoryCapabilities>("/api/memory/capabilities", {
    method: "GET",
    signal,
  });
}

export async function uploadKnowledgeDocument(payload: {
  file: File;
  title?: string;
  project_id?: string | null;
}): Promise<KnowledgeDocumentDetail> {
  const form = new FormData();
  form.append("file", payload.file);
  if (payload.title && payload.title.trim()) {
    form.append("title", payload.title.trim());
  }
  if (payload.project_id) {
    form.append("project_id", payload.project_id);
  }
  return apiRequest<KnowledgeDocumentDetail>("/api/memory/documents", {
    method: "POST",
    body: form,
  });
}

export async function fetchKnowledgeDocuments(
  params: { project_id?: string; limit?: number; offset?: number } = {},
  signal?: AbortSignal
): Promise<KnowledgeDocumentListResponse> {
  return apiRequest<KnowledgeDocumentListResponse>(
    "/api/memory/documents",
    { method: "GET", signal },
    {
      project_id: params.project_id,
      limit: params.limit,
      offset: params.offset,
    }
  );
}

export async function fetchKnowledgeDocumentDetail(
  documentId: string,
  signal?: AbortSignal
): Promise<KnowledgeDocumentDetail> {
  return apiRequest<KnowledgeDocumentDetail>(`/api/memory/documents/${documentId}`, {
    method: "GET",
    signal,
  });
}

export async function deleteKnowledgeDocument(documentId: string): Promise<void> {
  await apiRequest<unknown>(`/api/memory/documents/${documentId}`, { method: "DELETE" });
}

export async function retrieveKnowledgeContext(payload: {
  query: string;
  project_id?: string | null;
  top_k?: number;
  include_memories?: boolean;
  strict_project_scope?: boolean;
}): Promise<RAGRetrieveResponse> {
  return apiRequest<RAGRetrieveResponse>("/api/memory/retrieve", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchMemories(
  params: { project_id?: string; scope?: MemoryScope | ""; limit?: number; offset?: number } = {},
  signal?: AbortSignal
): Promise<AgentMemoryListResponse> {
  return apiRequest<AgentMemoryListResponse>(
    "/api/memory/memories",
    { method: "GET", signal },
    {
      project_id: params.project_id,
      scope: params.scope,
      limit: params.limit,
      offset: params.offset,
    }
  );
}

export async function createMemoryEntry(
  payload: AgentMemoryCreatePayload
): Promise<AgentMemoryItem> {
  return apiRequest<AgentMemoryItem>("/api/memory/memories", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateMemoryEntry(
  memoryId: string,
  payload: Partial<AgentMemoryCreatePayload>
): Promise<AgentMemoryItem> {
  return apiRequest<AgentMemoryItem>(`/api/memory/memories/${memoryId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function deleteMemoryEntry(memoryId: string): Promise<void> {
  await apiRequest<unknown>(`/api/memory/memories/${memoryId}`, { method: "DELETE" });
}

export async function searchMemories(payload: {
  query: string;
  project_id?: string | null;
  scope?: MemoryScope | null;
  top_k?: number;
}): Promise<MemorySearchResponse> {
  return apiRequest<MemorySearchResponse>("/api/memory/memories/search", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchExternalTools(
  params: { category?: string } = {},
  signal?: AbortSignal
): Promise<ExternalToolListResponse> {
  return apiRequest<ExternalToolListResponse>(
    "/api/tools",
    { method: "GET", signal },
    { category: params.category }
  );
}

export async function toggleExternalToolStatus(
  toolId: string,
  enabled: boolean
): Promise<ExternalToolDefinition> {
  return apiRequest<ExternalToolDefinition>(`/api/tools/${toolId}/status`, {
    method: "PATCH",
    body: JSON.stringify({ enabled }),
  });
}

export async function executeExternalTool(
  payload: ExternalToolExecutePayload
): Promise<ExternalToolExecution> {
  return apiRequest<ExternalToolExecution>("/api/tools/execute", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchExternalToolHistory(
  params: { tool_id?: string; status?: string; limit?: number; offset?: number } = {},
  signal?: AbortSignal
): Promise<ExternalToolExecutionListResponse> {
  return apiRequest<ExternalToolExecutionListResponse>(
    "/api/tools/executions/history",
    { method: "GET", signal },
    {
      tool_id: params.tool_id,
      status: params.status,
      limit: params.limit,
      offset: params.offset,
    }
  );
}

export async function approveExternalToolExecution(
  executionId: string,
  reason?: string
): Promise<ExternalToolExecution> {
  return apiRequest<ExternalToolExecution>(`/api/tools/executions/${executionId}/approve`, {
    method: "POST",
    body: reason ? JSON.stringify({ reason }) : undefined,
  });
}

export async function rejectExternalToolExecution(
  executionId: string,
  reason?: string
): Promise<ExternalToolExecution> {
  return apiRequest<ExternalToolExecution>(`/api/tools/executions/${executionId}/reject`, {
    method: "POST",
    body: reason ? JSON.stringify({ reason }) : undefined,
  });
}

export async function cancelExternalToolExecution(
  executionId: string
): Promise<ExternalToolExecution> {
  return apiRequest<ExternalToolExecution>(`/api/tools/executions/${executionId}/cancel`, {
    method: "POST",
  });
}

export async function deleteExternalToolExecution(executionId: string): Promise<void> {
  return apiRequest<void>(`/api/tools/executions/${executionId}`, {
    method: "DELETE",
  });
}

// ---------------------------------------------------------------------------
// Phase 10 Governance API client helpers
// ---------------------------------------------------------------------------

export async function fetchGovernanceApprovals(
  params: {
    status?: string;
    risk_level?: string;
    entity_type?: string;
    workflow_run_id?: string;
    requested_by_agent?: string;
    created_after?: string;
    created_before?: string;
    limit?: number;
    offset?: number;
  } = {},
  signal?: AbortSignal
): Promise<ApprovalRequestListResponse> {
  return apiRequest<ApprovalRequestListResponse>(
    "/api/governance/approvals",
    { method: "GET", signal },
    {
      status: params.status,
      risk_level: params.risk_level,
      entity_type: params.entity_type,
      workflow_run_id: params.workflow_run_id,
      requested_by_agent: params.requested_by_agent,
      created_after: params.created_after,
      created_before: params.created_before,
      limit: params.limit,
      offset: params.offset,
    }
  );
}

export async function fetchGovernanceApprovalDetail(
  requestId: string,
  signal?: AbortSignal
): Promise<ApprovalRequestItem> {
  return apiRequest<ApprovalRequestItem>(`/api/governance/approvals/${requestId}`, {
    method: "GET",
    signal,
  });
}

export async function approveGovernanceRequest(
  requestId: string,
  payload: ApprovalApprovePayload = {}
): Promise<ApprovalDecisionResponse> {
  return apiRequest<ApprovalDecisionResponse>(
    `/api/governance/approvals/${requestId}/approve`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function rejectGovernanceRequest(
  requestId: string,
  payload: ApprovalRejectPayload = {}
): Promise<ApprovalDecisionResponse> {
  return apiRequest<ApprovalDecisionResponse>(
    `/api/governance/approvals/${requestId}/reject`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function fetchGovernanceApprovalAudit(
  requestId: string,
  params: { limit?: number; offset?: number } = {},
  signal?: AbortSignal
): Promise<ApprovalAuditLogListResponse> {
  return apiRequest<ApprovalAuditLogListResponse>(
    `/api/governance/approvals/${requestId}/audit`,
    { method: "GET", signal },
    { limit: params.limit, offset: params.offset }
  );
}

export async function fetchGovernancePolicies(
  params: {
    include_system?: boolean;
    scope_type?: string;
    enabled?: boolean;
    limit?: number;
    offset?: number;
  } = {},
  signal?: AbortSignal
): Promise<ApprovalPolicyListResponse> {
  return apiRequest<ApprovalPolicyListResponse>(
    "/api/governance/policies",
    { method: "GET", signal },
    {
      include_system:
        params.include_system !== undefined ? String(params.include_system) : undefined,
      scope_type: params.scope_type,
      enabled: params.enabled !== undefined ? String(params.enabled) : undefined,
      limit: params.limit,
      offset: params.offset,
    }
  );
}

export async function fetchGovernancePolicyDetail(
  policyId: string,
  signal?: AbortSignal
): Promise<ApprovalPolicyItem> {
  return apiRequest<ApprovalPolicyItem>(`/api/governance/policies/${policyId}`, {
    method: "GET",
    signal,
  });
}

export async function createGovernancePolicy(
  payload: ApprovalPolicyCreatePayload
): Promise<ApprovalPolicyItem> {
  return apiRequest<ApprovalPolicyItem>("/api/governance/policies", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateGovernancePolicy(
  policyId: string,
  payload: ApprovalPolicyUpdatePayload
): Promise<ApprovalPolicyItem> {
  return apiRequest<ApprovalPolicyItem>(`/api/governance/policies/${policyId}`, {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export async function fetchGovernanceAuditLogs(
  params: {
    approval_request_id?: string;
    entity_type?: string;
    entity_id?: string;
    event_type?: string;
    risk_level?: string;
    created_after?: string;
    created_before?: string;
    limit?: number;
    offset?: number;
  } = {},
  signal?: AbortSignal
): Promise<ApprovalAuditLogListResponse> {
  return apiRequest<ApprovalAuditLogListResponse>(
    "/api/governance/audit",
    { method: "GET", signal },
    {
      approval_request_id: params.approval_request_id,
      entity_type: params.entity_type,
      entity_id: params.entity_id,
      event_type: params.event_type,
      risk_level: params.risk_level,
      created_after: params.created_after,
      created_before: params.created_before,
      limit: params.limit,
      offset: params.offset,
    }
  );
}

export async function fetchGovernanceNotifications(
  params: {
    unread_only?: boolean;
    notification_type?: string;
    severity?: string;
    limit?: number;
    offset?: number;
  } = {},
  signal?: AbortSignal
): Promise<GovernanceNotificationListResponse> {
  return apiRequest<GovernanceNotificationListResponse>(
    "/api/governance/notifications",
    { method: "GET", signal },
    {
      unread_only: params.unread_only ? "true" : undefined,
      notification_type: params.notification_type,
      severity: params.severity,
      limit: params.limit,
      offset: params.offset,
    }
  );
}

export async function fetchGovernanceNotificationDetail(
  notificationId: string,
  signal?: AbortSignal
): Promise<GovernanceNotificationItem> {
  return apiRequest<GovernanceNotificationItem>(
    `/api/governance/notifications/${notificationId}`,
    { method: "GET", signal }
  );
}

export async function markGovernanceNotificationRead(
  notificationId: string
): Promise<GovernanceNotificationItem> {
  return apiRequest<GovernanceNotificationItem>(
    `/api/governance/notifications/${notificationId}/read`,
    { method: "POST" }
  );
}

export async function markAllGovernanceNotificationsRead(): Promise<GovernanceNotificationReadAllResponse> {
  return apiRequest<GovernanceNotificationReadAllResponse>(
    "/api/governance/notifications/read-all",
    { method: "POST" }
  );
}

// Phase 11 Reliability & Readiness APIs

export async function fetchReadinessStatus(signal?: AbortSignal): Promise<ReadinessResponse> {
  const response = await fetch(buildApiUrl("/api/health/readiness"), {
    method: "GET",
    credentials: "include",
    headers: { Accept: "application/json" },
    signal,
  });
  if (response.status === 200 || response.status === 503) {
    return (await response.json()) as ReadinessResponse;
  }
  throw new Error(await parseErrorMessage(response));
}

export async function fetchReliabilityOverview(
  params: { start_date?: string; end_date?: string } = {},
  signal?: AbortSignal
): Promise<ReliabilityOverviewResponse> {
  return apiRequest<ReliabilityOverviewResponse>(
    "/api/reliability/overview",
    { method: "GET", signal },
    {
      start_date: params.start_date,
      end_date: params.end_date,
    }
  );
}

export async function fetchReliabilityMetrics(
  params: {
    start_date?: string;
    end_date?: string;
    component?: string;
    operation?: string;
    status?: string;
    interval?: MetricsInterval;
  } = {},
  signal?: AbortSignal
): Promise<ReliabilityMetricsResponse> {
  return apiRequest<ReliabilityMetricsResponse>(
    "/api/reliability/metrics",
    { method: "GET", signal },
    {
      start_date: params.start_date,
      end_date: params.end_date,
      component: params.component,
      operation: params.operation,
      status: params.status,
      interval: params.interval,
    }
  );
}

export async function fetchReliabilityFailures(
  params: {
    failure_category?: string;
    component?: string;
    operation?: string;
    error_code?: string;
    start_date?: string;
    end_date?: string;
    limit?: number;
    offset?: number;
  } = {},
  signal?: AbortSignal
): Promise<FailureAnalyticsListResponse> {
  return apiRequest<FailureAnalyticsListResponse>(
    "/api/reliability/failures",
    { method: "GET", signal },
    {
      failure_category: params.failure_category,
      component: params.component,
      operation: params.operation,
      error_code: params.error_code,
      start_date: params.start_date,
      end_date: params.end_date,
      limit: params.limit,
      offset: params.offset,
    }
  );
}

export async function fetchCircuitBreakers(
  signal?: AbortSignal
): Promise<CircuitBreakerListResponse> {
  return apiRequest<CircuitBreakerListResponse>("/api/reliability/circuit-breakers", {
    method: "GET",
    signal,
  });
}

export async function resetCircuitBreaker(
  serviceKey: string,
  payload?: CircuitBreakerResetPayload
): Promise<CircuitBreakerResetResponse> {
  return apiRequest<CircuitBreakerResetResponse>(
    `/api/reliability/circuit-breakers/${encodeURIComponent(serviceKey)}/reset`,
    {
      method: "POST",
      body: payload ? JSON.stringify(payload) : undefined,
    }
  );
}

export async function fetchStaleExecutions(
  params: { limit?: number; offset?: number } = {},
  signal?: AbortSignal
): Promise<StaleExecutionListResponse> {
  return apiRequest<StaleExecutionListResponse>(
    "/api/reliability/stale-executions",
    { method: "GET", signal },
    {
      limit: params.limit,
      offset: params.offset,
    }
  );
}

export async function recoverStaleExecution(
  executionId: string,
  payload: StaleExecutionRecoverPayload
): Promise<StaleExecutionRecoverResponse> {
  return apiRequest<StaleExecutionRecoverResponse>(
    `/api/reliability/stale-executions/${encodeURIComponent(executionId)}/recover`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function fetchReliabilityAlerts(
  params: {
    severity?: string;
    component?: string;
    is_acknowledged?: boolean;
    limit?: number;
    offset?: number;
  } = {},
  signal?: AbortSignal
): Promise<ReliabilityAlertListResponse> {
  return apiRequest<ReliabilityAlertListResponse>(
    "/api/reliability/alerts",
    { method: "GET", signal },
    {
      severity: params.severity,
      component: params.component,
      is_acknowledged:
        params.is_acknowledged !== undefined ? String(params.is_acknowledged) : undefined,
      limit: params.limit,
      offset: params.offset,
    }
  );
}

export async function acknowledgeReliabilityAlert(
  alertId: string
): Promise<ReliabilityAlertAcknowledgeResponse> {
  return apiRequest<ReliabilityAlertAcknowledgeResponse>(
    `/api/reliability/alerts/${encodeURIComponent(alertId)}/acknowledge`,
    { method: "POST" }
  );
}

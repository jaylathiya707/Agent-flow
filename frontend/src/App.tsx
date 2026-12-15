import { useCallback, useEffect, useState } from "react";
import { AuthView } from "./components/AuthView";
import { ConfirmDialog } from "./components/ConfirmDialog";
import { DashboardView } from "./components/DashboardView";
import { ExecutionView } from "./components/ExecutionView";
import { ExternalToolsView } from "./components/ExternalToolsView";
import { GovernanceView } from "./components/GovernanceView";
import { KnowledgeBaseView } from "./components/KnowledgeBaseView";
import { OrchestrationView } from "./components/OrchestrationView";
import { PlannerView } from "./components/PlannerView";
import { ProjectModal } from "./components/ProjectModal";
import { ProjectsView } from "./components/ProjectsView";
import { ReliabilityView } from "./components/ReliabilityView";
import { ResearchView } from "./components/ResearchView";
import { TaskModal } from "./components/TaskModal";
import { TasksView } from "./components/TasksView";
import {
  approveExternalToolExecution,
  approvePlan,
  approveWorkflow,
  cancelExecution,
  cancelExternalToolExecution,
  cancelWorkflow,
  clearAccessToken,
  clearExecutionHistory,
  clearPlanHistory,
  clearWorkflowHistory,
  createMemoryEntry,
  createProject,
  createTask,
  deleteExecution,
  deleteKnowledgeDocument,
  deleteMemoryEntry,
  deletePlan,
  deleteProject,
  deleteResearchReport,
  deleteTask,
  deleteWorkflow,
  deleteExternalToolExecution,
  executeExternalTool,
  fetchCurrentUser,
  fetchDashboardStats,
  fetchDbHealthStatus,
  fetchExecutionEvents,
  fetchExecutionSession,
  fetchExecutions,
  fetchExternalToolHistory,
  fetchExternalTools,
  fetchGovernanceNotifications,
  fetchHealthStatus,
  fetchKnowledgeDocumentDetail,
  fetchKnowledgeDocuments,
  fetchMemories,
  fetchMemoryCapabilities,
  fetchPlanningHistory,
  fetchPlanningSession,
  fetchProjects,
  fetchResearchHistory,
  fetchResearchReport,
  fetchTasks,
  fetchWorkflow,
  fetchWorkflows,
  generatePlan,
  generateResearch,
  logoutUser,
  refreshSession,
  rejectExternalToolExecution,
  rejectPlan,
  rejectWorkflow,
  resumeWorkflow,
  retrieveKnowledgeContext,
  retryExecution,
  setSessionExpiredHandler,
  startExecution,
  startWorkflow,
  toggleExternalToolStatus,
  updateMemoryEntry,
  updateProject,
  updateTask,
  uploadKnowledgeDocument,
  validatePlan,
} from "./lib/api";
import type {
  AgentMemoryCreatePayload,
  AgentMemoryItem,
  DashboardStats,
  DatabaseHealthResponse,
  ExecutionRetryPayload,
  ExecutionSession,
  ExecutionSessionSummary,
  ExecutionStartPayload,
  ExternalToolDefinition,
  ExternalToolExecutePayload,
  ExternalToolExecution,
  HealthResponse,
  KnowledgeDocumentDetail,
  KnowledgeDocumentSummary,
  MemoryCapabilities,
  PlanApprovePayload,
  PlanValidationReport,
  PlannerGeneratePayload,
  PlannerTask,
  PlanningSession,
  PlanningSessionSummary,
  Project,
  ProjectCreatePayload,
  ProjectUpdatePayload,
  RAGRetrieveResponse,
  ResearchGeneratePayload,
  ResearchReport,
  ResearchReportSummary,
  Task,
  TaskCreatePayload,
  TaskPriority,
  TaskStatus,
  TaskUpdatePayload,
  User,
  WorkflowApprovePayload,
  WorkflowRun,
  WorkflowRunSummary,
  WorkflowStartPayload,
} from "./types/api";

type ActiveTab =
  | "dashboard"
  | "projects"
  | "tasks"
  | "research"
  | "planner"
  | "executions"
  | "workflows"
  | "knowledge"
  | "tools"
  | "governance"
  | "reliability";

const VALID_TABS: ReadonlySet<string> = new Set([
  "dashboard",
  "projects",
  "tasks",
  "research",
  "planner",
  "executions",
  "workflows",
  "knowledge",
  "tools",
  "governance",
  "reliability",
]);

function resolveTabFromLocation(): ActiveTab {
  if (typeof window === "undefined") {
    return "dashboard";
  }
  const hashTab = window.location.hash.replace(/^#\/?/, "").trim().toLowerCase();
  if (VALID_TABS.has(hashTab)) {
    return hashTab as ActiveTab;
  }
  const pathTab = window.location.pathname.replace(/^\/+|\/+$/g, "").trim().toLowerCase();
  if (VALID_TABS.has(pathTab)) {
    return pathTab as ActiveTab;
  }
  const queryTab = new URLSearchParams(window.location.search).get("tab")?.trim().toLowerCase() ?? "";
  if (VALID_TABS.has(queryTab)) {
    return queryTab as ActiveTab;
  }
  return "dashboard";
}

interface NotificationState {
  type: "success" | "error";
  message: string;
}

const TASKS_PAGE_SIZE = 10;

export function App() {
  // Authentication state
  const [authChecking, setAuthChecking] = useState(true);
  const [currentUser, setCurrentUser] = useState<User | null>(null);
  const [authBanner, setAuthBanner] = useState<{
    type: "success" | "error";
    text: string;
  } | null>(null);

  const [activeTab, setActiveTab] = useState<ActiveTab>(() => resolveTabFromLocation());
  const [notification, setNotification] = useState<NotificationState | null>(null);

  useEffect(() => {
    const syncFromHash = () => {
      const next = resolveTabFromLocation();
      setActiveTab((prev) => (prev === next ? prev : next));
    };
    window.addEventListener("hashchange", syncFromHash);
    window.addEventListener("popstate", syncFromHash);
    return () => {
      window.removeEventListener("hashchange", syncFromHash);
      window.removeEventListener("popstate", syncFromHash);
    };
  }, []);

  useEffect(() => {
    if (typeof window === "undefined") {
      return;
    }
    const targetHash = `#${activeTab}`;
    if (window.location.hash !== targetHash) {
      window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}${targetHash}`);
    }
  }, [activeTab]);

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
  const [loggingOut, setLoggingOut] = useState(false);

  // Planner state
  const [activePlan, setActivePlan] = useState<PlanningSession | null>(null);
  const [planHistory, setPlanHistory] = useState<PlanningSessionSummary[]>([]);
  const [planHistoryLoading, setPlanHistoryLoading] = useState(false);
  const [planGenerating, setPlanGenerating] = useState(false);
  const [planValidating, setPlanValidating] = useState(false);
  const [planApproving, setPlanApproving] = useState(false);
  const [planRejecting, setPlanRejecting] = useState(false);
  const [planDeletingId, setPlanDeletingId] = useState<string | null>(null);
  const [planClearingHistory, setPlanClearingHistory] = useState(false);
  const [plannerError, setPlannerError] = useState<string | null>(null);

  // Research state
  const [activeResearch, setActiveResearch] = useState<ResearchReport | null>(null);
  const [researchHistory, setResearchHistory] = useState<ResearchReportSummary[]>([]);
  const [researchHistoryLoading, setResearchHistoryLoading] = useState(false);
  const [researchGenerating, setResearchGenerating] = useState(false);
  const [researchDeletingId, setResearchDeletingId] = useState<string | null>(null);
  const [researchError, setResearchError] = useState<string | null>(null);
  const [linkedResearchForPlanner, setLinkedResearchForPlanner] =
    useState<ResearchReport | null>(null);

  // Execution state
  const [activeExecution, setActiveExecution] = useState<ExecutionSession | null>(null);
  const [executionHistory, setExecutionHistory] = useState<ExecutionSessionSummary[]>([]);
  const [executionHistoryLoading, setExecutionHistoryLoading] = useState(false);
  const [executionStarting, setExecutionStarting] = useState(false);
  const [executionCancelling, setExecutionCancelling] = useState(false);
  const [executionRetrying, setExecutionRetrying] = useState(false);
  const [executionDeletingId, setExecutionDeletingId] = useState<string | null>(null);
  const [executionClearingHistory, setExecutionClearingHistory] = useState(false);
  const [executionRefreshingEvents, setExecutionRefreshingEvents] = useState(false);
  const [executionError, setExecutionError] = useState<string | null>(null);

  // Orchestration workflow state
  const [activeWorkflow, setActiveWorkflow] = useState<WorkflowRun | null>(null);
  const [workflowHistory, setWorkflowHistory] = useState<WorkflowRunSummary[]>([]);
  const [workflowHistoryLoading, setWorkflowHistoryLoading] = useState(false);
  const [workflowStarting, setWorkflowStarting] = useState(false);
  const [workflowApproving, setWorkflowApproving] = useState(false);
  const [workflowRejecting, setWorkflowRejecting] = useState(false);
  const [workflowResuming, setWorkflowResuming] = useState(false);
  const [workflowCancelling, setWorkflowCancelling] = useState(false);
  const [workflowDeletingId, setWorkflowDeletingId] = useState<string | null>(null);
  const [workflowClearingHistory, setWorkflowClearingHistory] = useState(false);
  const [workflowError, setWorkflowError] = useState<string | null>(null);

  // Phase 8 RAG & Long-Term Memory state
  const [memoryCapabilities, setMemoryCapabilities] = useState<MemoryCapabilities | null>(null);
  const [knowledgeDocs, setKnowledgeDocs] = useState<KnowledgeDocumentSummary[]>([]);
  const [knowledgeDocsLoading, setKnowledgeDocsLoading] = useState(false);
  const [selectedKnowledgeDoc, setSelectedKnowledgeDoc] =
    useState<KnowledgeDocumentDetail | null>(null);
  const [agentMemories, setAgentMemories] = useState<AgentMemoryItem[]>([]);
  const [agentMemoriesLoading, setAgentMemoriesLoading] = useState(false);
  const [ragRetrieveResult, setRagRetrieveResult] = useState<RAGRetrieveResponse | null>(null);
  const [knowledgeUploading, setKnowledgeUploading] = useState(false);
  const [knowledgeRetrieving, setKnowledgeRetrieving] = useState(false);
  const [memorySaving, setMemorySaving] = useState(false);
  const [deletingDocId, setDeletingDocId] = useState<string | null>(null);
  const [deletingMemoryId, setDeletingMemoryId] = useState<string | null>(null);
  const [knowledgeError, setKnowledgeError] = useState<string | null>(null);

  // Phase 9 External Tool Integration state
  const [externalTools, setExternalTools] = useState<ExternalToolDefinition[]>([]);
  const [externalToolsLoading, setExternalToolsLoading] = useState(false);
  const [externalToolHistory, setExternalToolHistory] = useState<ExternalToolExecution[]>([]);
  const [externalToolHistoryLoading, setExternalToolHistoryLoading] = useState(false);
  const [externalToolExecuting, setExternalToolExecuting] = useState(false);
  const [togglingToolId, setTogglingToolId] = useState<string | null>(null);
  const [decidingToolExecId, setDecidingToolExecId] = useState<string | null>(null);
  const [deletingToolExecId, setDeletingToolExecId] = useState<string | null>(null);
  const [externalToolsError, setExternalToolsError] = useState<string | null>(null);

  // Phase 10 Governance notification badge state
  const [governanceUnreadCount, setGovernanceUnreadCount] = useState(0);

  const notify = useCallback((type: "success" | "error", message: string) => {
    setNotification({ type, message });
  }, []);

  const clearWorkspaceData = useCallback(() => {
    setStats(null);
    setProjects([]);
    setTasks([]);
    setTasksTotal(0);
    setSelectedProjectId("");
    setTaskSearch("");
    setProjectSearch("");
    setStatusFilter("");
    setPriorityFilter("");
    setTaskOffset(0);
    setActivePlan(null);
    setPlanHistory([]);
    setPlanDeletingId(null);
    setPlanClearingHistory(false);
    setPlannerError(null);
    setActiveResearch(null);
    setResearchHistory([]);
    setResearchDeletingId(null);
    setResearchError(null);
    setLinkedResearchForPlanner(null);
    setActiveExecution(null);
    setExecutionHistory([]);
    setExecutionDeletingId(null);
    setExecutionClearingHistory(false);
    setExecutionError(null);
    setActiveWorkflow(null);
    setWorkflowHistory([]);
    setWorkflowDeletingId(null);
    setWorkflowClearingHistory(false);
    setWorkflowError(null);
    setMemoryCapabilities(null);
    setKnowledgeDocs([]);
    setSelectedKnowledgeDoc(null);
    setAgentMemories([]);
    setRagRetrieveResult(null);
    setDeletingDocId(null);
    setDeletingMemoryId(null);
    setKnowledgeError(null);
    setExternalTools([]);
    setExternalToolHistory([]);
    setTogglingToolId(null);
    setDecidingToolExecId(null);
    setExternalToolsError(null);
    setGovernanceUnreadCount(0);
    setActiveTab("dashboard");
    setNotification(null);
  }, []);

  // Register global session-expiration handler
  useEffect(() => {
    setSessionExpiredHandler(() => {
      clearAccessToken();
      setCurrentUser(null);
      clearWorkspaceData();
      setAuthBanner({
        type: "error",
        text: "Your session has expired. Please sign in again.",
      });
    });
    return () => setSessionExpiredHandler(null);
  }, [clearWorkspaceData]);

  // Restore session silently via HttpOnly refresh cookie on initial page load
  useEffect(() => {
    let active = true;
    const restoreSession = async () => {
      setAuthChecking(true);
      try {
        const refreshed = await refreshSession();
        if (!active) {
          return;
        }
        if (refreshed) {
          const profile = await fetchCurrentUser();
          if (active) {
            setCurrentUser(profile);
            setAuthBanner(null);
          }
        } else {
          setCurrentUser(null);
        }
      } catch {
        if (active) {
          clearAccessToken();
          setCurrentUser(null);
        }
      } finally {
        if (active) {
          setAuthChecking(false);
        }
      }
    };

    void restoreSession();
    return () => {
      active = false;
    };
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

  const loadGovernanceUnreadCount = useCallback(async (signal?: AbortSignal) => {
    try {
      const data = await fetchGovernanceNotifications(
        { unread_only: true, limit: 1 },
        signal
      );
      setGovernanceUnreadCount(data.unread_count);
    } catch {
      // Non-blocking header badge sync; GovernanceView shows explicit errors when open.
    }
  }, []);

  useEffect(() => {
    if (!currentUser) {
      return;
    }
    const controller = new AbortController();
    void loadHealth(controller.signal);
    void loadStats(controller.signal);
    void loadGovernanceUnreadCount(controller.signal);
    return () => controller.abort();
  }, [currentUser, loadHealth, loadStats, loadGovernanceUnreadCount]);

  useEffect(() => {
    if (!currentUser) {
      return;
    }
    const controller = new AbortController();
    void loadProjects(projectSearch, controller.signal);
    return () => controller.abort();
  }, [currentUser, loadProjects, projectSearch]);

  const loadPlanHistory = useCallback(async (signal?: AbortSignal) => {
    setPlanHistoryLoading(true);
    try {
      const data = await fetchPlanningHistory({ limit: 30 }, signal);
      setPlanHistory(data.items);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setPlannerError(err instanceof Error ? err.message : "Failed to load plan history");
    } finally {
      setPlanHistoryLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!currentUser) {
      return;
    }
    const controller = new AbortController();
    void loadTasks(controller.signal);
    return () => controller.abort();
  }, [currentUser, loadTasks]);

  const loadResearchHistory = useCallback(async (signal?: AbortSignal) => {
    setResearchHistoryLoading(true);
    try {
      const data = await fetchResearchHistory({ limit: 30 }, signal);
      setResearchHistory(data.items);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setResearchError(err instanceof Error ? err.message : "Failed to load research history");
    } finally {
      setResearchHistoryLoading(false);
    }
  }, []);

  const loadExecutions = useCallback(async (signal?: AbortSignal) => {
    setExecutionHistoryLoading(true);
    try {
      const data = await fetchExecutions({ limit: 30 }, signal);
      setExecutionHistory(data.items);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setExecutionError(err instanceof Error ? err.message : "Failed to load execution history");
    } finally {
      setExecutionHistoryLoading(false);
    }
  }, []);

  const loadWorkflows = useCallback(async (signal?: AbortSignal) => {
    setWorkflowHistoryLoading(true);
    try {
      const data = await fetchWorkflows({ limit: 30 }, signal);
      setWorkflowHistory(data.items);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setWorkflowError(err instanceof Error ? err.message : "Failed to load workflow history");
    } finally {
      setWorkflowHistoryLoading(false);
    }
  }, []);

  const loadKnowledgeWorkspace = useCallback(async (signal?: AbortSignal) => {
    setKnowledgeDocsLoading(true);
    setAgentMemoriesLoading(true);
    try {
      const [caps, docs, mems] = await Promise.all([
        fetchMemoryCapabilities(signal),
        fetchKnowledgeDocuments({ limit: 50 }, signal),
        fetchMemories({ limit: 50 }, signal),
      ]);
      setMemoryCapabilities(caps);
      setKnowledgeDocs(docs.items);
      setAgentMemories(mems.items);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setKnowledgeError(
        err instanceof Error ? err.message : "Failed to load knowledge & memory workspace"
      );
    } finally {
      setKnowledgeDocsLoading(false);
      setAgentMemoriesLoading(false);
    }
  }, []);

  const loadExternalToolsWorkspace = useCallback(async (signal?: AbortSignal) => {
    setExternalToolsLoading(true);
    setExternalToolHistoryLoading(true);
    try {
      const [toolsRes, histRes] = await Promise.all([
        fetchExternalTools({}, signal),
        fetchExternalToolHistory({ limit: 50 }, signal),
      ]);
      setExternalTools(toolsRes.items);
      setExternalToolHistory(histRes.items);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setExternalToolsError(
        err instanceof Error ? err.message : "Failed to load external tools workspace"
      );
    } finally {
      setExternalToolsLoading(false);
      setExternalToolHistoryLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!currentUser) {
      return;
    }
    const controller = new AbortController();
    void loadPlanHistory(controller.signal);
    void loadResearchHistory(controller.signal);
    void loadExecutions(controller.signal);
    void loadWorkflows(controller.signal);
    void loadKnowledgeWorkspace(controller.signal);
    void loadExternalToolsWorkspace(controller.signal);
    return () => controller.abort();
  }, [
    currentUser,
    loadPlanHistory,
    loadResearchHistory,
    loadExecutions,
    loadWorkflows,
    loadKnowledgeWorkspace,
    loadExternalToolsWorkspace,
  ]);

  const refreshWorkspace = useCallback(async () => {
    await Promise.all([
      loadStats(),
      loadProjects(projectSearch),
      loadTasks(),
      loadPlanHistory(),
      loadResearchHistory(),
      loadExecutions(),
      loadWorkflows(),
      loadKnowledgeWorkspace(),
      loadExternalToolsWorkspace(),
    ]);
  }, [
    loadStats,
    loadProjects,
    projectSearch,
    loadTasks,
    loadPlanHistory,
    loadResearchHistory,
    loadExecutions,
    loadWorkflows,
    loadKnowledgeWorkspace,
    loadExternalToolsWorkspace,
  ]);

  const handleGeneratePlan = async (payload: PlannerGeneratePayload) => {
    setPlanGenerating(true);
    setPlannerError(null);
    try {
      const created = await generatePlan(payload);
      setActivePlan(created);
      await loadPlanHistory();
      notify(
        "success",
        created.is_fallback
          ? `Plan "${created.plan_title}" generated using deterministic fallback.`
          : `Plan "${created.plan_title}" generated via ${created.generation_provider}.`
      );
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to generate plan.";
      setPlannerError(message);
      notify("error", message);
    } finally {
      setPlanGenerating(false);
    }
  };

  const handleSelectPlan = async (planId: string) => {
    setPlannerError(null);
    try {
      const loaded = await fetchPlanningSession(planId);
      setActivePlan(loaded);
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to load selected plan.";
      setPlannerError(message);
      notify("error", message);
    }
  };

  const handleValidateDraft = async (
    plan: PlanningSession,
    editedTitle: string,
    editedSummary: string,
    editedTasks: PlannerTask[]
  ): Promise<PlanValidationReport | null> => {
    setPlanValidating(true);
    setPlannerError(null);
    try {
      return await validatePlan({
        plan_title: editedTitle.trim() || plan.plan_title,
        plan_summary: editedSummary.trim() || plan.plan_summary,
        objective: plan.objective,
        goal_analysis: plan.goal_analysis,
        milestones: plan.milestones,
        tasks: editedTasks.map((t) => ({
          temp_id: t.temp_id,
          title: t.title,
          description: t.description,
          priority: t.priority,
          estimated_hours: Number(t.estimated_hours) || 0,
          milestone_key: t.milestone_key || "M1",
          dependencies: t.dependencies,
          execution_order: t.execution_order,
          requires_human_approval: t.requires_human_approval,
          subtasks: t.subtasks,
        })),
        risks: plan.risks,
        assumptions: plan.assumptions,
      });
    } catch (err) {
      const message = err instanceof Error ? err.message : "Validation failed.";
      setPlannerError(message);
      notify("error", message);
      return null;
    } finally {
      setPlanValidating(false);
    }
  };

  const handleApprovePlan = async (planId: string, payload: PlanApprovePayload) => {
    setPlanApproving(true);
    setPlannerError(null);
    try {
      const result = await approvePlan(planId, payload);
      setActivePlan(result.plan);
      setSelectedProjectId(result.project_id);
      setTaskOffset(0);
      await Promise.all([loadStats(), loadProjects(projectSearch), loadPlanHistory()]);
      setActiveTab("tasks");
      notify(
        "success",
        `Approved! Created project "${result.project_name}" with ${result.created_task_count} task(s).`
      );
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to approve plan.";
      setPlannerError(message);
      notify("error", message);
    } finally {
      setPlanApproving(false);
    }
  };

  const handleRejectPlan = async (planId: string, reason?: string) => {
    setPlanRejecting(true);
    setPlannerError(null);
    try {
      const rejected = await rejectPlan(planId, reason);
      setActivePlan(rejected);
      await loadPlanHistory();
      notify("success", `Plan "${rejected.plan_title}" marked as rejected.`);
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to reject plan.";
      setPlannerError(message);
      notify("error", message);
    } finally {
      setPlanRejecting(false);
    }
  };

  const handleDeletePlan = async (planId: string) => {
    const targetTitle =
      planHistory.find((item) => item.id === planId)?.plan_title ??
      (activePlan?.id === planId ? activePlan.plan_title : null);
    setPlanDeletingId(planId);
    setPlannerError(null);
    try {
      await deletePlan(planId);
      setPlanHistory((prev) => prev.filter((item) => item.id !== planId));
      setActivePlan((prev) => (prev?.id === planId ? null : prev));
      notify(
        "success",
        targetTitle
          ? `Deleted planning session "${targetTitle}".`
          : "Planning session deleted."
      );
    } catch (err) {
      const message =
        err instanceof Error ? err.message : "Unable to delete planning session.";
      setPlannerError(message);
      notify("error", message);
    } finally {
      setPlanDeletingId(null);
    }
  };

  const handleClearPlanHistory = async () => {
    setPlanClearingHistory(true);
    setPlannerError(null);
    try {
      const result = await clearPlanHistory();
      setActivePlan(null);
      await loadPlanHistory();
      notify(
        "success",
        result.deleted_count > 0
          ? `Cleared ${result.deleted_count} planning session(s) from history.`
          : "Planner history is already empty."
      );
    } catch (err) {
      const message =
        err instanceof Error ? err.message : "Unable to clear planner history.";
      setPlannerError(message);
      notify("error", message);
    } finally {
      setPlanClearingHistory(false);
    }
  };

  const handleGenerateResearch = async (payload: ResearchGeneratePayload) => {
    setResearchGenerating(true);
    setResearchError(null);
    try {
      const created = await generateResearch(payload);
      setActiveResearch(created);
      await loadResearchHistory();
      notify(
        "success",
        created.is_fallback
          ? `Research report "${created.report_title}" generated using offline fallback.`
          : `Research report "${created.report_title}" generated via ${created.generation_provider}.`
      );
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to generate research report.";
      setResearchError(message);
      notify("error", message);
    } finally {
      setResearchGenerating(false);
    }
  };

  const handleSelectResearch = async (researchId: string) => {
    setResearchError(null);
    try {
      const loaded = await fetchResearchReport(researchId);
      setActiveResearch(loaded);
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to load selected research report.";
      setResearchError(message);
      notify("error", message);
    }
  };

  const handleDeleteResearch = async (researchId: string) => {
    const targetTitle =
      researchHistory.find((item) => item.id === researchId)?.report_title ??
      (activeResearch?.id === researchId ? activeResearch.report_title : null);
    setResearchDeletingId(researchId);
    setResearchError(null);
    try {
      await deleteResearchReport(researchId);
      setResearchHistory((prev) => prev.filter((item) => item.id !== researchId));
      setActiveResearch((prev) => (prev?.id === researchId ? null : prev));
      setLinkedResearchForPlanner((prev) => (prev?.id === researchId ? null : prev));
      notify(
        "success",
        targetTitle ? `Deleted research report "${targetTitle}".` : "Research report deleted."
      );
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to delete research report.";
      setResearchError(message);
      notify("error", message);
    } finally {
      setResearchDeletingId(null);
    }
  };

  const handleSendResearchToPlanner = (report: ResearchReport) => {
    setLinkedResearchForPlanner(report);
    setActiveTab("planner");
    notify(
      "success",
      `Attached research "${report.report_title}" to Planner. Click Generate Plan when ready.`
    );
  };

  const handleStartExecution = async (payload: ExecutionStartPayload) => {
    setExecutionStarting(true);
    setExecutionError(null);
    try {
      const created = await startExecution(payload);
      setActiveExecution(created);
      await loadExecutions();
      notify(
        created.status === "FAILED" ? "error" : "success",
        created.status === "AWAITING_APPROVAL"
          ? "Execution paused awaiting explicit human approval."
          : created.status === "FAILED"
            ? `Execution failed: ${created.error_message ?? "see error details."}`
            : `Execution completed with status ${created.status}.`
      );
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to start execution.";
      setExecutionError(message);
      notify("error", message);
    } finally {
      setExecutionStarting(false);
    }
  };

  const handleSelectExecution = async (executionId: string) => {
    setExecutionError(null);
    try {
      const loaded = await fetchExecutionSession(executionId);
      setActiveExecution(loaded);
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to load execution session.";
      setExecutionError(message);
      notify("error", message);
    }
  };

  const handleRefreshExecutionEvents = async (executionId: string) => {
    setExecutionRefreshingEvents(true);
    setExecutionError(null);
    try {
      const res = await fetchExecutionEvents(executionId);
      setActiveExecution((prev) =>
        prev && prev.id === executionId
          ? { ...prev, status: res.status, events: res.events }
          : prev
      );
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to refresh execution logs.";
      setExecutionError(message);
      notify("error", message);
    } finally {
      setExecutionRefreshingEvents(false);
    }
  };

  const handleCancelExecution = async (executionId: string) => {
    setExecutionCancelling(true);
    setExecutionError(null);
    try {
      const cancelled = await cancelExecution(executionId);
      setActiveExecution(cancelled);
      await loadExecutions();
      notify("success", "Execution session cancelled safely.");
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to cancel execution.";
      setExecutionError(message);
      notify("error", message);
    } finally {
      setExecutionCancelling(false);
    }
  };

  const handleRetryExecution = async (
    executionId: string,
    payload?: ExecutionRetryPayload
  ) => {
    setExecutionRetrying(true);
    setExecutionError(null);
    try {
      const retried = await retryExecution(executionId, payload);
      setActiveExecution(retried);
      await loadExecutions();
      notify(
        retried.status === "FAILED" ? "error" : "success",
        `Execution finished with status ${retried.status}.`
      );
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to retry execution.";
      setExecutionError(message);
      notify("error", message);
    } finally {
      setExecutionRetrying(false);
    }
  };

  const handleDeleteExecution = async (executionId: string) => {
    setExecutionDeletingId(executionId);
    setExecutionError(null);
    try {
      await deleteExecution(executionId);
      setActiveExecution((prev) => (prev?.id === executionId ? null : prev));
      await loadExecutions();
      notify("success", "Execution record deleted.");
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to delete execution record.";
      setExecutionError(message);
      notify("error", message);
    } finally {
      setExecutionDeletingId(null);
    }
  };

  const handleClearExecutionHistory = async () => {
    setExecutionClearingHistory(true);
    setExecutionError(null);
    try {
      const result = await clearExecutionHistory();
      setActiveExecution((prev) =>
        prev &&
        (prev.status === "SUCCEEDED" ||
          prev.status === "FAILED" ||
          prev.status === "CANCELLED")
          ? null
          : prev
      );
      await loadExecutions();
      notify("success", result.detail);
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to clear execution history.";
      setExecutionError(message);
      notify("error", message);
    } finally {
      setExecutionClearingHistory(false);
    }
  };

  const handleStartWorkflow = async (payload: WorkflowStartPayload) => {
    setWorkflowStarting(true);
    setWorkflowError(null);
    try {
      const created = await startWorkflow(payload);
      setActiveWorkflow(created);
      await refreshWorkspace();
      notify(
        created.workflow_status === "FAILED" ? "error" : "success",
        created.workflow_status === "AWAITING_APPROVAL"
          ? "Workflow paused at Human Approval checkpoint. Review and approve to continue."
          : `Workflow status: ${created.workflow_status}.`
      );
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to start workflow.";
      setWorkflowError(message);
      notify("error", message);
    } finally {
      setWorkflowStarting(false);
    }
  };

  const handleSelectWorkflow = async (workflowId: string) => {
    setWorkflowError(null);
    try {
      const loaded = await fetchWorkflow(workflowId);
      setActiveWorkflow(loaded);
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to load workflow.";
      setWorkflowError(message);
      notify("error", message);
    }
  };

  const handleApproveWorkflow = async (
    workflowId: string,
    payload?: WorkflowApprovePayload
  ) => {
    setWorkflowApproving(true);
    setWorkflowError(null);
    try {
      const approved = await approveWorkflow(workflowId, payload);
      setActiveWorkflow(approved);
      await refreshWorkspace();
      notify("success", "Workflow plan approved! Click Resume Execution to run tasks.");
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to approve workflow.";
      setWorkflowError(message);
      notify("error", message);
    } finally {
      setWorkflowApproving(false);
    }
  };

  const handleRejectWorkflow = async (workflowId: string, reason?: string) => {
    setWorkflowRejecting(true);
    setWorkflowError(null);
    try {
      const rejected = await rejectWorkflow(workflowId, reason);
      setActiveWorkflow(rejected);
      await refreshWorkspace();
      notify("success", "Workflow rejected safely without executing tasks.");
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to reject workflow.";
      setWorkflowError(message);
      notify("error", message);
    } finally {
      setWorkflowRejecting(false);
    }
  };

  const handleResumeWorkflow = async (workflowId: string) => {
    setWorkflowResuming(true);
    setWorkflowError(null);
    try {
      const resumed = await resumeWorkflow(workflowId);
      setActiveWorkflow(resumed);
      await refreshWorkspace();
      notify(
        resumed.workflow_status === "FAILED" ? "error" : "success",
        `Workflow finished with status ${resumed.workflow_status}.`
      );
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to resume workflow.";
      setWorkflowError(message);
      notify("error", message);
    } finally {
      setWorkflowResuming(false);
    }
  };

  const handleCancelWorkflow = async (workflowId: string) => {
    setWorkflowCancelling(true);
    setWorkflowError(null);
    try {
      const cancelled = await cancelWorkflow(workflowId);
      setActiveWorkflow(cancelled);
      await refreshWorkspace();
      notify("success", "Workflow cancelled cleanly.");
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to cancel workflow.";
      setWorkflowError(message);
      notify("error", message);
    } finally {
      setWorkflowCancelling(false);
    }
  };

  const handleDeleteWorkflow = async (workflowId: string) => {
    setWorkflowDeletingId(workflowId);
    setWorkflowError(null);
    try {
      await deleteWorkflow(workflowId);
      setActiveWorkflow((prev) => (prev?.id === workflowId ? null : prev));
      await loadWorkflows();
      notify("success", "Workflow history entry deleted.");
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to delete workflow.";
      setWorkflowError(message);
      notify("error", message);
    } finally {
      setWorkflowDeletingId(null);
    }
  };

  const handleClearWorkflowHistory = async () => {
    setWorkflowClearingHistory(true);
    setWorkflowError(null);
    try {
      const result = await clearWorkflowHistory();
      setActiveWorkflow((prev) =>
        prev &&
        (prev.workflow_status === "COMPLETED" ||
          prev.workflow_status === "FAILED" ||
          prev.workflow_status === "REJECTED" ||
          prev.workflow_status === "CANCELLED")
          ? null
          : prev
      );
      await loadWorkflows();
      notify("success", result.detail);
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to clear workflow history.";
      setWorkflowError(message);
      notify("error", message);
    } finally {
      setWorkflowClearingHistory(false);
    }
  };

  const handleAuthenticated = async (user: User) => {
    setAuthBanner(null);
    setCurrentUser(user);
    try {
      const verifiedProfile = await fetchCurrentUser();
      setCurrentUser(verifiedProfile);
    } catch {
      // Keep profile returned from login if /me is interrupted.
    }
  };

  const handleLogout = async () => {
    setLoggingOut(true);
    try {
      await logoutUser();
    } catch {
      clearAccessToken();
    } finally {
      setCurrentUser(null);
      clearWorkspaceData();
      setAuthBanner({
        type: "success",
        text: "You have been signed out.",
      });
      setLoggingOut(false);
    }
  };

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

  const handleUploadKnowledgeDocument = async (payload: {
    file: File;
    title?: string;
    project_id?: string | null;
  }) => {
    setKnowledgeUploading(true);
    setKnowledgeError(null);
    try {
      const detail = await uploadKnowledgeDocument(payload);
      setSelectedKnowledgeDoc(detail);
      await loadKnowledgeWorkspace();
      notify(
        "success",
        `Indexed "${detail.title}" into ${detail.chunk_count} searchable chunk(s).`
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to upload document.";
      setKnowledgeError(msg);
      notify("error", msg);
    } finally {
      setKnowledgeUploading(false);
    }
  };

  const handleSelectKnowledgeDocument = async (documentId: string) => {
    setKnowledgeError(null);
    try {
      const detail = await fetchKnowledgeDocumentDetail(documentId);
      setSelectedKnowledgeDoc(detail);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to load document chunks.";
      setKnowledgeError(msg);
      notify("error", msg);
    }
  };

  const handleDeleteKnowledgeDocument = async (documentId: string) => {
    setDeletingDocId(documentId);
    setKnowledgeError(null);
    try {
      await deleteKnowledgeDocument(documentId);
      setKnowledgeDocs((prev) => prev.filter((d) => d.id !== documentId));
      setSelectedKnowledgeDoc((prev) => (prev?.id === documentId ? null : prev));
      notify("success", "Deleted knowledge document and indexed chunks.");
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to delete document.";
      setKnowledgeError(msg);
      notify("error", msg);
    } finally {
      setDeletingDocId(null);
    }
  };

  const handleRetrieveKnowledge = async (payload: {
    query: string;
    project_id?: string | null;
    top_k?: number;
    include_memories?: boolean;
  }) => {
    setKnowledgeRetrieving(true);
    setKnowledgeError(null);
    try {
      const result = await retrieveKnowledgeContext(payload);
      setRagRetrieveResult(result);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Knowledge retrieval failed.";
      setKnowledgeError(msg);
      notify("error", msg);
    } finally {
      setKnowledgeRetrieving(false);
    }
  };

  const handleCreateMemoryEntry = async (payload: AgentMemoryCreatePayload) => {
    setMemorySaving(true);
    setKnowledgeError(null);
    try {
      const created = await createMemoryEntry(payload);
      setAgentMemories((prev) => [created, ...prev]);
      notify("success", `Saved long-term memory "${created.title}".`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to save memory.";
      setKnowledgeError(msg);
      notify("error", msg);
    } finally {
      setMemorySaving(false);
    }
  };

  const handleTogglePinMemoryEntry = async (memory: AgentMemoryItem) => {
    setKnowledgeError(null);
    try {
      const updated = await updateMemoryEntry(memory.id, { is_pinned: !memory.is_pinned });
      setAgentMemories((prev) => prev.map((m) => (m.id === updated.id ? updated : m)));
      notify("success", updated.is_pinned ? "Pinned memory for agent recall." : "Unpinned memory.");
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to update memory.";
      setKnowledgeError(msg);
      notify("error", msg);
    }
  };

  const handleDeleteMemoryEntry = async (memoryId: string) => {
    setDeletingMemoryId(memoryId);
    setKnowledgeError(null);
    try {
      await deleteMemoryEntry(memoryId);
      setAgentMemories((prev) => prev.filter((m) => m.id !== memoryId));
      notify("success", "Deleted long-term memory entry.");
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to delete memory.";
      setKnowledgeError(msg);
      notify("error", msg);
    } finally {
      setDeletingMemoryId(null);
    }
  };

  const handleToggleExternalTool = async (toolId: string, enabled: boolean) => {
    setTogglingToolId(toolId);
    setExternalToolsError(null);
    try {
      const updated = await toggleExternalToolStatus(toolId, enabled);
      setExternalTools((prev) =>
        prev.map((item) => (item.tool_id === updated.tool_id ? updated : item))
      );
      notify(
        "success",
        `${updated.name} ${updated.enabled ? "enabled" : "disabled"} for your workspace.`
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to update tool status.";
      setExternalToolsError(msg);
      notify("error", msg);
    } finally {
      setTogglingToolId(null);
    }
  };

  const handleExecuteExternalTool = async (
    payload: ExternalToolExecutePayload
  ): Promise<ExternalToolExecution | null> => {
    setExternalToolExecuting(true);
    setExternalToolsError(null);
    try {
      const record = await executeExternalTool(payload);
      setExternalToolHistory((prev) => [record, ...prev.filter((r) => r.id !== record.id)]);
      notify(
        record.status === "FAILED" ? "error" : "success",
        record.status === "AWAITING_APPROVAL"
          ? `Tool "${record.tool_name}" requires human approval before execution.`
          : record.status === "SUCCEEDED"
            ? `Tool "${record.tool_name}" completed in ${record.duration_ms.toFixed(1)} ms.`
            : record.error_message || `Tool "${record.tool_name}" finished with ${record.status}.`
      );
      return record;
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Tool execution failed.";
      setExternalToolsError(msg);
      notify("error", msg);
      return null;
    } finally {
      setExternalToolExecuting(false);
    }
  };

  const handleApproveExternalTool = async (executionId: string, reason?: string) => {
    setDecidingToolExecId(executionId);
    setExternalToolsError(null);
    try {
      const updated = await approveExternalToolExecution(executionId, reason);
      setExternalToolHistory((prev) => prev.map((r) => (r.id === updated.id ? updated : r)));
      notify(
        updated.status === "SUCCEEDED" ? "success" : "error",
        updated.status === "SUCCEEDED"
          ? `Approved & executed "${updated.tool_name}".`
          : updated.error_message || `Approved execution ended in ${updated.status}.`
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to approve tool execution.";
      setExternalToolsError(msg);
      notify("error", msg);
    } finally {
      setDecidingToolExecId(null);
    }
  };

  const handleRejectExternalTool = async (executionId: string, reason?: string) => {
    setDecidingToolExecId(executionId);
    setExternalToolsError(null);
    try {
      const updated = await rejectExternalToolExecution(executionId, reason);
      setExternalToolHistory((prev) => prev.map((r) => (r.id === updated.id ? updated : r)));
      notify("success", `Rejected restricted tool request "${updated.tool_name}".`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to reject tool execution.";
      setExternalToolsError(msg);
      notify("error", msg);
    } finally {
      setDecidingToolExecId(null);
    }
  };

  const handleCancelExternalTool = async (executionId: string) => {
    setDecidingToolExecId(executionId);
    setExternalToolsError(null);
    try {
      const updated = await cancelExternalToolExecution(executionId);
      setExternalToolHistory((prev) => prev.map((r) => (r.id === updated.id ? updated : r)));
      notify("success", `Cancelled tool execution "${updated.tool_name}".`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to cancel tool execution.";
      setExternalToolsError(msg);
      notify("error", msg);
    } finally {
      setDecidingToolExecId(null);
    }
  };

  const handleDeleteExternalTool = async (executionId: string) => {
    setDeletingToolExecId(executionId);
    setExternalToolsError(null);
    try {
      await deleteExternalToolExecution(executionId);
      setExternalToolHistory((prev) => prev.filter((r) => r.id !== executionId));
      notify("success", "Tool execution record permanently deleted.");
      void loadExternalToolsWorkspace();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to delete tool execution.";
      setExternalToolsError(msg);
      notify("error", msg);
      throw err;
    } finally {
      setDeletingToolExecId(null);
    }
  };

  if (authChecking) {
    return (
      <div className="min-h-screen bg-slate-950 text-slate-200 flex items-center justify-center px-4">
        <div className="rounded-2xl border border-slate-800 bg-slate-900/60 px-6 py-5 text-center space-y-2">
          <div className="mx-auto h-9 w-9 rounded-lg bg-indigo-500/15 border border-indigo-400/30 flex items-center justify-center text-indigo-400 font-semibold text-sm">
            AF
          </div>
          <p className="text-sm font-medium text-white">Verifying AgentFlow session...</p>
          <p className="text-xs text-slate-400">Checking authentication status</p>
        </div>
      </div>
    );
  }

  if (!currentUser) {
    return (
      <AuthView
        bannerMessage={authBanner}
        onAuthenticated={(user) => void handleAuthenticated(user)}
      />
    );
  }

  const isBackendHealthy = health?.status === "ok" && !healthError;
  const isDbHealthy = Boolean(dbHealth?.connected);

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col">
      {/* Top Navigation */}
      <header className="border-b border-slate-800/80 bg-slate-950/90 backdrop-blur sticky top-0 z-30">
        <div className="mx-auto max-w-6xl px-6 py-4 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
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

          <div className="flex flex-wrap items-center justify-between lg:justify-end gap-3">
            <nav
              className="flex flex-wrap items-center rounded-lg border border-slate-800 bg-slate-900/80 p-1"
              aria-label="Main navigation"
            >
              {(
                [
                  { id: "dashboard", label: "Dashboard" },
                  { id: "projects", label: "Projects" },
                  { id: "tasks", label: "Tasks" },
                  { id: "research", label: "Research" },
                  { id: "planner", label: "Planner" },
                  { id: "executions", label: "Executions" },
                  { id: "workflows", label: "Workflows" },
                  { id: "knowledge", label: "Knowledge & Memory" },
                  { id: "tools", label: "External Tools" },
                  { id: "governance", label: "Governance" },
                  { id: "reliability", label: "Reliability" },
                ] as const
              ).map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setActiveTab(item.id)}
                  className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
                    activeTab === item.id
                      ? "bg-indigo-600 text-white"
                      : "text-slate-300 hover:text-white hover:bg-slate-800"
                  }`}
                >
                  <span>{item.label}</span>
                  {item.id === "governance" && governanceUnreadCount > 0 && (
                    <span
                      className={`rounded-full border px-1.5 py-0.2 text-[10px] font-semibold ${
                        activeTab === "governance"
                          ? "border-white/30 bg-white/15 text-white"
                          : "border-amber-500/40 bg-amber-500/20 text-amber-200"
                      }`}
                      aria-label={`${governanceUnreadCount} unread governance notifications`}
                    >
                      {governanceUnreadCount}
                    </span>
                  )}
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

            {/* Current User Profile & Logout */}
            <div className="flex items-center gap-2.5 pl-2 border-l border-slate-800">
              <div className="text-right hidden sm:block">
                <p className="text-xs font-medium text-white leading-tight">
                  {currentUser.full_name}
                </p>
                <p className="text-[11px] text-slate-400 leading-tight">{currentUser.email}</p>
              </div>
              <button
                type="button"
                onClick={() => void handleLogout()}
                disabled={loggingOut}
                className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800 disabled:opacity-50 cursor-pointer"
              >
                {loggingOut ? "Signing out..." : "Logout"}
              </button>
            </div>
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

        {activeTab === "research" && (
          <ResearchView
            activeReport={activeResearch}
            history={researchHistory}
            historyLoading={researchHistoryLoading}
            generating={researchGenerating}
            deletingId={researchDeletingId}
            error={researchError}
            onGenerate={handleGenerateResearch}
            onSelectReport={handleSelectResearch}
            onDeleteReport={handleDeleteResearch}
            onSendToPlanner={handleSendResearchToPlanner}
          />
        )}

        {activeTab === "planner" && (
          <PlannerView
            activePlan={activePlan}
            history={planHistory}
            linkedResearch={linkedResearchForPlanner}
            historyLoading={planHistoryLoading}
            generating={planGenerating}
            validating={planValidating}
            approving={planApproving}
            rejecting={planRejecting}
            deletingPlanId={planDeletingId}
            clearingHistory={planClearingHistory}
            error={plannerError}
            onGenerate={handleGeneratePlan}
            onSelectPlan={handleSelectPlan}
            onValidateDraft={handleValidateDraft}
            onApprove={handleApprovePlan}
            onReject={handleRejectPlan}
            onDeletePlan={handleDeletePlan}
            onClearHistory={handleClearPlanHistory}
            onClearLinkedResearch={() => setLinkedResearchForPlanner(null)}
            onOpenApprovedProject={(projectId) => {
              setSelectedProjectId(projectId);
              setTaskOffset(0);
              setActiveTab("tasks");
            }}
          />
        )}

        {activeTab === "executions" && (
          <ExecutionView
            activeExecution={activeExecution}
            history={executionHistory}
            approvedPlans={planHistory.filter((item) => item.status === "APPROVED")}
            projects={projects}
            tasks={tasks}
            historyLoading={executionHistoryLoading}
            starting={executionStarting}
            cancelling={executionCancelling}
            retrying={executionRetrying}
            deletingExecutionId={executionDeletingId}
            clearingHistory={executionClearingHistory}
            refreshingEvents={executionRefreshingEvents}
            error={executionError}
            onStartExecution={handleStartExecution}
            onSelectExecution={handleSelectExecution}
            onRefreshEvents={handleRefreshExecutionEvents}
            onCancelExecution={handleCancelExecution}
            onRetryExecution={handleRetryExecution}
            onDeleteExecution={handleDeleteExecution}
            onClearHistory={handleClearExecutionHistory}
          />
        )}

        {activeTab === "workflows" && (
          <OrchestrationView
            activeWorkflow={activeWorkflow}
            history={workflowHistory}
            historyLoading={workflowHistoryLoading}
            starting={workflowStarting}
            approving={workflowApproving}
            rejecting={workflowRejecting}
            resuming={workflowResuming}
            cancelling={workflowCancelling}
            deletingWorkflowId={workflowDeletingId}
            clearingHistory={workflowClearingHistory}
            error={workflowError}
            onStartWorkflow={handleStartWorkflow}
            onSelectWorkflow={handleSelectWorkflow}
            onApproveWorkflow={handleApproveWorkflow}
            onRejectWorkflow={handleRejectWorkflow}
            onResumeWorkflow={handleResumeWorkflow}
            onCancelWorkflow={handleCancelWorkflow}
            onDeleteWorkflow={handleDeleteWorkflow}
            onClearHistory={handleClearWorkflowHistory}
            onOpenApprovedProject={(projectId) => {
              setSelectedProjectId(projectId);
              setTaskOffset(0);
              setActiveTab("tasks");
            }}
          />
        )}

        {activeTab === "knowledge" && (
          <KnowledgeBaseView
            capabilities={memoryCapabilities}
            projects={projects}
            documents={knowledgeDocs}
            documentsLoading={knowledgeDocsLoading}
            selectedDocument={selectedKnowledgeDoc}
            memories={agentMemories}
            memoriesLoading={agentMemoriesLoading}
            ragResult={ragRetrieveResult}
            uploading={knowledgeUploading}
            retrieving={knowledgeRetrieving}
            savingMemory={memorySaving}
            deletingDocId={deletingDocId}
            deletingMemoryId={deletingMemoryId}
            error={knowledgeError}
            onRefresh={() => void loadKnowledgeWorkspace()}
            onUploadDocument={handleUploadKnowledgeDocument}
            onSelectDocument={handleSelectKnowledgeDocument}
            onDeleteDocument={handleDeleteKnowledgeDocument}
            onRetrieve={handleRetrieveKnowledge}
            onCreateMemory={handleCreateMemoryEntry}
            onTogglePinMemory={handleTogglePinMemoryEntry}
            onDeleteMemory={handleDeleteMemoryEntry}
          />
        )}

        {activeTab === "tools" && (
          <ExternalToolsView
            tools={externalTools}
            toolsLoading={externalToolsLoading}
            history={externalToolHistory}
            historyLoading={externalToolHistoryLoading}
            projects={projects}
            executing={externalToolExecuting}
            togglingToolId={togglingToolId}
            decidingExecutionId={decidingToolExecId}
            deletingExecutionId={deletingToolExecId}
            error={externalToolsError}
            onRefresh={() => void loadExternalToolsWorkspace()}
            onToggleTool={handleToggleExternalTool}
            onExecuteTool={handleExecuteExternalTool}
            onApproveExecution={handleApproveExternalTool}
            onRejectExecution={handleRejectExternalTool}
            onCancelExecution={handleCancelExternalTool}
            onDeleteExecution={handleDeleteExternalTool}
          />
        )}

        {activeTab === "governance" && (
          <GovernanceView
            onNotify={notify}
            onUnreadCountChange={setGovernanceUnreadCount}
          />
        )}

        {activeTab === "reliability" && <ReliabilityView onNotify={notify} />}
      </main>

      {/* Footer */}
      <footer className="border-t border-slate-800/80 py-4 px-6 text-center text-xs text-slate-500">
        AgentFlow • Phase 10 Human-in-the-Loop Governance & Multi-Agent Orchestration Workspace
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

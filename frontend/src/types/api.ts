export interface HealthResponse {
  status: "ok";
  service: string;
  version: string;
  environment: string;
  timestamp: string;
}

export interface DatabaseHealthResponse {
  status: "ok" | "error";
  database: "postgresql";
  connected: boolean;
  latency_ms: number | null;
  detail: string;
  timestamp: string;
}

export interface ReadinessCheckItem {
  name: string;
  status: "ok" | "warn" | "error";
  detail: string;
  latency_ms: number | null;
  metadata: Record<string, unknown>;
}

export interface ReadinessResponse {
  status: "ready" | "not_ready";
  ready: boolean;
  timestamp: string;
  checks: ReadinessCheckItem[];
}

export interface User {
  id: string;
  email: string;
  full_name: string;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: "bearer";
  expires_in: number;
  user: User;
}

export interface RegisterPayload {
  full_name: string;
  email: string;
  password: string;
}

export interface LoginPayload {
  email: string;
  password: string;
}

export type TaskStatus = "TODO" | "IN_PROGRESS" | "COMPLETED";
export type TaskPriority = "LOW" | "MEDIUM" | "HIGH" | "URGENT";

export interface Project {
  id: string;
  owner_id: string;
  name: string;
  description: string | null;
  is_archived: boolean;
  task_count: number;
  created_at: string;
  updated_at: string;
}

export interface ProjectListResponse {
  items: Project[];
  total: number;
  limit: number;
  offset: number;
}

export interface ProjectCreatePayload {
  name: string;
  description?: string | null;
  is_archived?: boolean;
}

export interface ProjectUpdatePayload {
  name?: string;
  description?: string | null;
  is_archived?: boolean;
}

export interface Task {
  id: string;
  project_id: string;
  project_name: string | null;
  created_by_id: string | null;
  title: string;
  description: string | null;
  status: TaskStatus;
  priority: TaskPriority;
  due_date: string | null;
  requires_human_approval: boolean;
  is_overdue: boolean;
  created_at: string;
  updated_at: string;
}

export interface TaskListResponse {
  items: Task[];
  total: number;
  limit: number;
  offset: number;
}

export interface TaskCreatePayload {
  title: string;
  description?: string | null;
  status?: TaskStatus;
  priority?: TaskPriority;
  due_date?: string | null;
  requires_human_approval?: boolean;
}

export interface TaskUpdatePayload {
  title?: string;
  description?: string | null;
  status?: TaskStatus;
  priority?: TaskPriority;
  due_date?: string | null;
  requires_human_approval?: boolean;
}

export interface TaskQueryParams {
  project_id?: string;
  status?: TaskStatus | "";
  priority?: TaskPriority | "";
  search?: string;
  sort_by?: "created_at" | "due_date";
  sort_order?: "asc" | "desc";
  limit?: number;
  offset?: number;
}

export interface DashboardStats {
  total_projects: number;
  total_tasks: number;
  pending_tasks: number;
  in_progress_tasks: number;
  completed_tasks: number;
  high_priority_tasks: number;
  overdue_tasks: number;
}

export type PlanStatus = "DRAFT" | "APPROVED" | "REJECTED";
export type PlanValidationStatus = "VALID" | "REPAIRED" | "INVALID";

export interface GoalAnalysis {
  main_objective: string;
  domain: string;
  functional_requirements: string[];
  technical_requirements: string[];
  constraints: string[];
  missing_information: string[];
  assumptions: string[];
}

export interface PlannerMilestone {
  milestone_key: string;
  title: string;
  description: string;
  sequence_order: number;
}

export interface PlannerSubtask {
  title: string;
  description: string;
  estimated_hours: number;
}

export interface PlannerTask {
  id: string;
  temp_id: string;
  title: string;
  description: string;
  priority: TaskPriority;
  estimated_hours: number;
  milestone_key: string | null;
  dependencies: string[];
  execution_order: number;
  requires_human_approval: boolean;
  approved_task_id: string | null;
  subtasks: PlannerSubtask[];
}

export interface PlanningSession {
  id: string;
  owner_id: string;
  approved_project_id: string | null;
  research_report_id: string | null;
  goal: string;
  constraints: string | null;
  preferred_tech_stack: string | null;
  max_tasks: number;
  plan_title: string;
  plan_summary: string;
  objective: string;
  goal_analysis: GoalAnalysis;
  milestones: PlannerMilestone[];
  tasks: PlannerTask[];
  execution_sequence: string[];
  risks: string[];
  assumptions: string[];
  validation_warnings: string[];
  effort_note: string;
  generation_provider: string;
  model_name: string | null;
  is_fallback: boolean;
  fallback_reason: string | null;
  status: PlanStatus;
  validation_status: PlanValidationStatus;
  total_estimated_hours: number;
  created_at: string;
  updated_at: string;
}

export interface PlanningSessionSummary {
  id: string;
  owner_id: string;
  approved_project_id: string | null;
  research_report_id: string | null;
  goal: string;
  max_tasks: number;
  plan_title: string;
  plan_summary: string;
  generation_provider: string;
  model_name: string | null;
  is_fallback: boolean;
  status: PlanStatus;
  validation_status: PlanValidationStatus;
  total_estimated_hours: number;
  task_count: number;
  created_at: string;
  updated_at: string;
}

export interface PlanningHistoryResponse {
  items: PlanningSessionSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface PlannerGeneratePayload {
  goal: string;
  constraints?: string | null;
  preferred_tech_stack?: string | null;
  max_tasks?: number;
  research_report_id?: string | null;
}

export interface PlanValidationReport {
  is_valid: boolean;
  status: PlanValidationStatus;
  errors: string[];
  warnings: string[];
  repaired_issues: string[];
}

export interface PlanApproveTaskOverride {
  temp_id: string;
  title: string;
  description: string;
  priority: TaskPriority;
  estimated_hours: number;
  milestone_key: string;
  dependencies: string[];
  execution_order: number;
  requires_human_approval: boolean;
  subtasks: PlannerSubtask[];
}

export interface PlanApprovePayload {
  project_name?: string;
  project_description?: string;
  tasks?: PlanApproveTaskOverride[];
}

export interface PlanApproveResponse {
  plan: PlanningSession;
  project_id: string;
  project_name: string;
  created_task_ids: string[];
  created_task_count: number;
}

export interface PlanningHistoryClearResponse {
  deleted_count: number;
  detail: string;
}

export type RiskSeverity = "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";
export type ResearchValidationStatus = "VALID" | "REPAIRED" | "INVALID";

export interface TechnologyRecommendation {
  category: string;
  recommendation: string;
  rationale: string;
  tradeoffs: string[];
  alternatives: string[];
}

export interface TechnicalRisk {
  title: string;
  severity: RiskSeverity;
  impact: string;
  mitigation: string;
}

export interface DevelopmentApproach {
  methodology: string;
  architecture_pattern: string;
  recommended_phases: string[];
  verification_strategy: string;
}

export interface ResearchReport {
  id: string;
  owner_id: string;
  goal: string;
  constraints: string | null;
  preferred_tech_stack: string | null;
  report_title: string;
  executive_summary: string;
  objective: string;
  domain: string;
  sub_domains: string[];
  domain_context: string;
  functional_requirements: string[];
  technical_requirements: string[];
  non_functional_requirements: string[];
  technology_recommendations: TechnologyRecommendation[];
  implementation_challenges: string[];
  technical_risks: TechnicalRisk[];
  development_approach: DevelopmentApproach;
  assumptions: string[];
  missing_information: string[];
  planner_hints: string[];
  knowledge_basis_note: string;
  validation_status: ResearchValidationStatus;
  validation_warnings: string[];
  repaired_issues: string[];
  generation_provider: string;
  model_name: string | null;
  is_fallback: boolean;
  fallback_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface ResearchReportSummary {
  id: string;
  owner_id: string;
  goal: string;
  report_title: string;
  executive_summary: string;
  domain: string;
  generation_provider: string;
  model_name: string | null;
  is_fallback: boolean;
  validation_status: ResearchValidationStatus;
  recommendation_count: number;
  risk_count: number;
  created_at: string;
  updated_at: string;
}

export interface ResearchHistoryResponse {
  items: ResearchReportSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface ResearchGeneratePayload {
  goal: string;
  constraints?: string | null;
  preferred_tech_stack?: string | null;
}

export type ExecutionStatus =
  | "QUEUED"
  | "RUNNING"
  | "SUCCEEDED"
  | "FAILED"
  | "CANCELLED"
  | "AWAITING_APPROVAL";

export type ToolPermission = "COMPUTE" | "TRANSFORM" | "READ" | "WRITE";

export interface ToolDefinitionMetadata {
  name: string;
  description: string;
  permission: ToolPermission;
  requires_approval: boolean;
}

export interface ExecutionTaskAttempt {
  id: string;
  execution_id: string;
  task_id: string | null;
  task_title: string;
  attempt_number: number;
  execution_order: number;
  status: ExecutionStatus;
  tool_name: string | null;
  tool_input: Record<string, unknown>;
  tool_output: Record<string, unknown>;
  structured_output: Record<string, unknown>;
  error_message: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ExecutionEvent {
  id: string;
  execution_id: string;
  attempt_id: string | null;
  sequence_no: number;
  level: string;
  event_type: string;
  message: string;
  details: Record<string, unknown>;
  created_at: string;
}

export interface ToolExecutionRecord {
  id: string;
  execution_id: string;
  attempt_id: string | null;
  tool_name: string;
  permission: string;
  requires_approval: boolean;
  human_approved: boolean;
  success: boolean;
  arguments: Record<string, unknown>;
  output: Record<string, unknown>;
  error_message: string | null;
  duration_ms: number;
  created_at: string;
}

export interface ExecutionSessionSummary {
  id: string;
  owner_id: string;
  project_id: string;
  project_name: string | null;
  planning_session_id: string | null;
  task_id: string | null;
  status: ExecutionStatus;
  retry_count: number;
  max_retries: number;
  total_tasks: number;
  completed_tasks: number;
  human_approved: boolean;
  error_message: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ExecutionSession {
  id: string;
  owner_id: string;
  project_id: string;
  project_name: string | null;
  planning_session_id: string | null;
  task_id: string | null;
  status: ExecutionStatus;
  granted_permissions: string[];
  human_approved: boolean;
  cancel_requested: boolean;
  retry_count: number;
  max_retries: number;
  total_tasks: number;
  completed_tasks: number;
  structured_output: Record<string, unknown>;
  error_message: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
  attempts: ExecutionTaskAttempt[];
  events: ExecutionEvent[];
  tool_records: ToolExecutionRecord[];
  available_tools: ToolDefinitionMetadata[];
}

export interface ExecutionListResponse {
  items: ExecutionSessionSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface ExecutionEventsResponse {
  execution_id: string;
  status: ExecutionStatus;
  events: ExecutionEvent[];
  total: number;
}

export interface ExecutionTaskOverride {
  task_id?: string | null;
  tool_name?: string | null;
  tool_arguments?: Record<string, unknown>;
  requires_human_approval?: boolean | null;
}

export interface ExecutionStartPayload {
  planning_session_id?: string | null;
  project_id?: string | null;
  task_id?: string | null;
  task_overrides?: ExecutionTaskOverride[] | null;
  granted_permissions?: ToolPermission[];
  human_approved?: boolean;
  max_retries?: number;
}

export interface ExecutionRetryPayload {
  human_approved?: boolean | null;
  task_overrides?: ExecutionTaskOverride[] | null;
}

export interface ExecutionHistoryClearResponse {
  deleted_count: number;
  skipped_active_count: number;
  detail: string;
}

export type WorkflowStatus =
  | "PENDING"
  | "RUNNING"
  | "AWAITING_APPROVAL"
  | "APPROVED"
  | "REJECTED"
  | "COMPLETED"
  | "FAILED"
  | "CANCELLED";

export interface WorkflowStageEntry {
  stage: string;
  status: string;
  message: string;
  timestamp: string;
}

export interface WorkflowMessageEntry {
  stage: string;
  role: string;
  content: string;
  timestamp: string;
}

export interface WorkflowRunSummary {
  id: string;
  owner_id: string;
  original_goal: string;
  current_stage: string;
  workflow_status: WorkflowStatus;
  research_report_id: string | null;
  planning_session_id: string | null;
  execution_session_id: string | null;
  approved_project_id: string | null;
  human_approval_required: boolean;
  approval_decision: string | null;
  retry_count: number;
  max_retries: number;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface WorkflowRun {
  id: string;
  owner_id: string;
  original_goal: string;
  constraints: string | null;
  preferred_tech_stack: string | null;
  max_tasks: number;
  granted_permissions: string[];
  current_stage: string;
  workflow_status: WorkflowStatus;
  research_report_id: string | null;
  planning_session_id: string | null;
  execution_session_id: string | null;
  approved_project_id: string | null;
  human_approval_required: boolean;
  approval_decision: string | null;
  rejection_reason: string | null;
  cancel_requested: boolean;
  retry_count: number;
  max_retries: number;
  research_summary: Record<string, unknown> | null;
  plan_summary: Record<string, unknown> | null;
  execution_summary: Record<string, unknown> | null;
  messages: WorkflowMessageEntry[];
  errors: string[];
  stage_history: WorkflowStageEntry[];
  final_result: Record<string, unknown>;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface WorkflowListResponse {
  items: WorkflowRunSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface WorkflowStartPayload {
  goal: string;
  constraints?: string | null;
  preferred_tech_stack?: string | null;
  max_tasks?: number;
  max_retries?: number;
  granted_permissions?: ToolPermission[];
}

export interface WorkflowApprovePayload {
  project_name?: string;
  project_description?: string;
  resume_immediately?: boolean;
}

export interface WorkflowHistoryClearResponse {
  deleted_count: number;
  skipped_active_count: number;
  detail: string;
}

export type DocumentStatus = "PENDING" | "INDEXED" | "FAILED";
export type MemoryScope = "USER" | "PROJECT" | "WORKFLOW";
export type RetrievalMode =
  | "semantic"
  | "hybrid"
  | "lexical_fallback"
  | "test_deterministic"
  | "none";

export interface VectorBackendCapability {
  dialect: string;
  pgvector_available: boolean;
  pgvector_installed: boolean;
  storage_mode: "pgvector" | "json_cosine";
  notice: string | null;
}

export interface MemoryCapabilities {
  embedding_provider: string;
  configured_embedding_provider?: string | null;
  embedding_model: string | null;
  embedding_dimensions: number;
  semantic_available: boolean;
  is_test_embedding: boolean;
  embedding_notice: string | null;
  max_file_bytes?: number | null;
  database_vector_indexing_available?: boolean;
  vector_backend: VectorBackendCapability;
}

export interface DocumentChunkItem {
  id: string;
  document_id: string;
  chunk_index: number;
  content: string;
  token_count: number;
  char_start: number;
  char_end: number;
  page_number: number | null;
  section_title: string | null;
  has_embedding: boolean;
  embedding_dimensions: number;
  is_test_embedding: boolean;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface KnowledgeDocumentSummary {
  id: string;
  owner_id: string;
  project_id: string | null;
  title: string;
  file_name: string;
  file_format: string;
  file_size_bytes: number;
  page_count: number;
  chunk_count: number;
  status: DocumentStatus;
  embedding_provider: string;
  embedding_model: string | null;
  embedding_dimensions: number;
  is_test_embedding: boolean;
  error_message: string | null;
  warnings: string[];
  created_at: string;
  updated_at: string;
}

export interface KnowledgeDocumentDetail extends KnowledgeDocumentSummary {
  content_sha256: string;
  mime_type: string | null;
  chunks: DocumentChunkItem[];
}

export interface KnowledgeDocumentListResponse {
  items: KnowledgeDocumentSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface RetrievedChunkItem {
  chunk_id: string;
  document_id: string;
  document_title: string;
  file_name: string;
  chunk_index: number;
  page_number: number | null;
  section_title: string | null;
  snippet: string;
  score: number;
  retrieval_mode: RetrievalMode;
  is_test_embedding: boolean;
  project_id: string | null;
}

export interface RAGCitationItem {
  document_id: string;
  document_title: string;
  file_name: string;
  chunk_id: string;
  chunk_index: number;
  page_number: number | null;
  section_title: string | null;
  score: number;
}

export interface RetrievedMemoryItem {
  memory_id: string;
  title: string;
  content: string;
  scope: MemoryScope;
  category: string;
  project_id: string | null;
  score: number;
  is_pinned: boolean;
  retrieval_mode: RetrievalMode;
}

export interface RAGRetrieveResponse {
  query: string;
  project_id: string | null;
  chunks: RetrievedChunkItem[];
  memories: RetrievedMemoryItem[];
  citations: RAGCitationItem[];
  semantic_available: boolean;
  retrieval_mode: RetrievalMode;
  notice: string | null;
}

export interface AgentMemoryItem {
  id: string;
  owner_id: string;
  project_id: string | null;
  scope: MemoryScope;
  category: string;
  title: string;
  content: string;
  source_type: string;
  source_id: string | null;
  tags: string[];
  has_embedding: boolean;
  embedding_provider: string;
  is_test_embedding: boolean;
  is_pinned: boolean;
  created_at: string;
  updated_at: string;
}

export interface AgentMemoryListResponse {
  items: AgentMemoryItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface AgentMemoryCreatePayload {
  title: string;
  content: string;
  scope: MemoryScope;
  category: string;
  project_id?: string | null;
  tags?: string[];
  is_pinned?: boolean;
}

export interface MemorySearchResponse {
  query: string;
  items: RetrievedMemoryItem[];
  semantic_available: boolean;
  retrieval_mode: RetrievalMode;
  notice: string | null;
}

export type ExternalToolPermissionLevel = "READ" | "WRITE" | "DESTRUCTIVE";
export type ExternalToolCategory =
  | "web_search"
  | "http_api"
  | "data_processing"
  | "workspace_file";
export type ExternalToolExecutionStatus =
  | "PENDING"
  | "AWAITING_APPROVAL"
  | "RUNNING"
  | "SUCCEEDED"
  | "FAILED"
  | "CANCELLED"
  | "REJECTED";

export interface ExternalToolRetryPolicy {
  retryable: boolean;
  max_attempts: number;
  base_delay_seconds: number;
  max_delay_seconds: number;
  backoff_multiplier: number;
}

export interface ExternalToolDefinition {
  tool_id: string;
  name: string;
  description: string;
  category: ExternalToolCategory;
  permission_level: ExternalToolPermissionLevel;
  requires_approval: boolean;
  is_idempotent: boolean;
  timeout_seconds: number;
  retry_policy: ExternalToolRetryPolicy;
  enabled: boolean;
  configured: boolean;
  configuration_note: string | null;
  source: "builtin" | "execution_registry";
  input_schema: Record<string, unknown>;
  output_schema: Record<string, unknown>;
}

export interface ExternalToolListResponse {
  items: ExternalToolDefinition[];
  total: number;
}

export interface ExternalToolExecutePayload {
  tool_id: string;
  arguments: Record<string, unknown>;
  granted_permissions?: ExternalToolPermissionLevel[];
  project_id?: string | null;
  idempotency_key?: string | null;
}

export interface ExternalToolExecution {
  id: string;
  owner_id: string;
  project_id: string | null;
  workflow_run_id: string | null;
  tool_id: string;
  tool_name: string;
  category: string;
  permission_level: ExternalToolPermissionLevel | string;
  requires_approval: boolean;
  status: ExternalToolExecutionStatus;
  idempotency_key: string | null;
  requested_by_agent: string;
  granted_permissions: string[];
  arguments: Record<string, unknown>;
  output: Record<string, unknown>;
  error_message: string | null;
  error_code: string | null;
  is_live_data: boolean;
  attempts_made: number;
  max_attempts: number;
  duration_ms: number;
  approved_by_user_id: string | null;
  approval_decision: string | null;
  approval_reason: string | null;
  approved_at: string | null;
  cancel_requested: boolean;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ExternalToolExecutionListResponse {
  items: ExternalToolExecution[];
  total: number;
  limit: number;
  offset: number;
}

export type RiskLevel = "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";

export type ApprovalEntityType =
  | "PLANNING_SESSION"
  | "EXECUTION_SESSION"
  | "WORKFLOW_PLAN"
  | "WORKFLOW_TOOL"
  | "EXTERNAL_TOOL";

export type ApprovalStatus =
  | "PENDING"
  | "APPROVED"
  | "REJECTED"
  | "EXPIRED"
  | "CANCELLED";

export type ApprovalAuditEventType =
  | "CREATED"
  | "POLICY_EVALUATED"
  | "APPROVED"
  | "REJECTED"
  | "EXPIRED"
  | "CANCELLED"
  | "CONSUMED"
  | "HASH_MISMATCH_BLOCKED";

export type GovernanceNotificationType =
  | "APPROVAL_REQUIRED"
  | "APPROVAL_EXPIRING_SOON"
  | "APPROVAL_EXPIRED"
  | "APPROVAL_DECIDED";

export interface ApprovalRequestItem {
  id: string;
  owner_id: string;
  entity_type: ApprovalEntityType;
  entity_id: string;
  workflow_run_id: string | null;
  status: ApprovalStatus;
  risk_level: RiskLevel;
  risk_score: number;
  risk_factors: string[];
  policy_id: string | null;
  policy_snapshot: Record<string, unknown>;
  requested_by_agent: string;
  action_spec_hash: string | null;
  redacted_payload: Record<string, unknown>;
  expires_at: string | null;
  decided_by_user_id: string | null;
  decision_comment: string | null;
  decided_at: string | null;
  consumed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ApprovalRequestListResponse {
  items: ApprovalRequestItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface ApprovalApprovePayload {
  comment?: string;
}

export interface ApprovalRejectPayload {
  reason?: string;
}

export interface ApprovalDecisionResponse {
  request: ApprovalRequestItem;
  entity_type: ApprovalEntityType;
  entity_id: string;
  outcome_status: string;
  detail: string;
}

export type PolicyScopeType = "GLOBAL" | "TOOL" | "ENTITY_TYPE";

export interface ApprovalPolicyItem {
  id: string;
  owner_id: string | null;
  is_system: boolean;
  scope_type: string;
  scope_key: string;
  auto_approve_max_risk: RiskLevel;
  require_comment_on_reject: boolean;
  require_comment_on_critical_approve: boolean;
  default_ttl_seconds: number;
  enabled: boolean;
  policy_version: number;
  created_at: string;
  updated_at: string;
}

export interface ApprovalPolicyListResponse {
  items: ApprovalPolicyItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface ApprovalPolicyCreatePayload {
  scope_type: PolicyScopeType;
  scope_key: string;
  auto_approve_max_risk: RiskLevel;
  require_comment_on_reject: boolean;
  require_comment_on_critical_approve: boolean;
  default_ttl_seconds: number;
  enabled: boolean;
}

export interface ApprovalPolicyUpdatePayload {
  auto_approve_max_risk?: RiskLevel;
  require_comment_on_reject?: boolean;
  require_comment_on_critical_approve?: boolean;
  default_ttl_seconds?: number;
  enabled?: boolean;
}

export interface ApprovalAuditLogItem {
  id: string;
  owner_id: string;
  approval_request_id: string | null;
  entity_type: ApprovalEntityType;
  entity_id: string;
  event_type: ApprovalAuditEventType;
  risk_level: RiskLevel;
  action_spec_hash: string | null;
  requested_by_agent: string;
  decided_by_user_id: string | null;
  decision_comment: string | null;
  details: Record<string, unknown>;
  created_at: string;
}

export interface ApprovalAuditLogListResponse {
  items: ApprovalAuditLogItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface GovernanceNotificationItem {
  id: string;
  owner_id: string;
  approval_request_id: string | null;
  notification_type: GovernanceNotificationType;
  severity: string;
  title: string;
  message: string;
  is_read: boolean;
  read_at: string | null;
  created_at: string;
}

export interface GovernanceNotificationListResponse {
  items: GovernanceNotificationItem[];
  total: number;
  unread_count: number;
  limit: number;
  offset: number;
}

export interface GovernanceNotificationReadAllResponse {
  marked_count: number;
  detail: string;
}

// Phase 11 Reliability & Monitoring Types

export type ReliabilityComponent =
  | "WORKFLOW"
  | "EXECUTION"
  | "TOOL"
  | "LLM"
  | "GOVERNANCE"
  | "API"
  | "SYSTEM";

export type FailureCategory =
  | "NONE"
  | "TRANSIENT"
  | "TIMEOUT"
  | "RATE_LIMIT"
  | "CIRCUIT_OPEN"
  | "VALIDATION"
  | "SECURITY"
  | "CONFIGURATION"
  | "APPROVAL"
  | "CANCELLED"
  | "DATABASE"
  | "INTERNAL";

export type CircuitBreakerStatus = "CLOSED" | "OPEN" | "HALF_OPEN";
export type ReliabilityAlertSeverity = "INFO" | "WARNING" | "CRITICAL";
export type MetricsInterval = "hour" | "day";

export interface ReliabilityOverviewResponse {
  start_date: string | null;
  end_date: string | null;
  total_executions: number;
  successful_executions: number;
  failed_executions: number;
  running_executions: number;
  stale_executions: number;
  success_rate: number;
  avg_execution_duration_ms: number;
  total_reliability_events: number;
  open_circuit_breakers: number;
  unacknowledged_alerts: number;
  recent_failure_count: number;
  generated_at: string;
}

export interface ReliabilityMetricBucket {
  bucket_start: string;
  total_requests: number;
  success_count: number;
  failure_count: number;
  success_rate: number;
  average_duration_ms: number;
}

export interface ReliabilityMetricsResponse {
  start_date: string;
  end_date: string;
  interval: MetricsInterval;
  component: ReliabilityComponent | null;
  operation: string | null;
  status: string | null;
  total_requests: number;
  success_count: number;
  failure_count: number;
  success_rate: number;
  average_duration_ms: number;
  p50_duration_ms: number;
  p95_duration_ms: number;
  p99_duration_ms: number;
  buckets: ReliabilityMetricBucket[];
}

export interface FailureAnalyticsItem {
  failure_category: FailureCategory;
  component: ReliabilityComponent;
  operation: string;
  error_code: string;
  occurrence_count: number;
  latest_occurrence: string;
  related_entity_id: string | null;
  max_retry_attempt: number;
  avg_retry_attempt: number;
}

export interface FailureAnalyticsListResponse {
  items: FailureAnalyticsItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface CircuitBreakerStateItem {
  service_key: string;
  state: CircuitBreakerStatus;
  failure_count: number;
  success_count: number;
  last_error_code: string | null;
  last_failure_at: string | null;
  opened_at: string | null;
  next_retry_at: string | null;
  updated_at: string;
}

export interface CircuitBreakerListResponse {
  items: CircuitBreakerStateItem[];
  total: number;
}

export interface CircuitBreakerResetPayload {
  reason?: string;
}

export interface CircuitBreakerResetResponse {
  circuit_breaker: CircuitBreakerStateItem;
  previous_state: CircuitBreakerStatus;
  reset_by_user_id: string;
  reset_at: string;
  message: string;
}

export interface StaleExecutionTaskSummary {
  title: string;
  tool_name: string | null;
  execution_order: number;
}

export interface StaleExecutionItem {
  execution_id: string;
  project_id: string;
  planning_session_id: string | null;
  task_id: string | null;
  status: ExecutionStatus;
  total_tasks: number;
  completed_tasks: number;
  tasks: StaleExecutionTaskSummary[];
  last_activity_at: string;
  claim_expires_at: string | null;
  duration_ms: number | null;
  error_code: string | null;
  cancel_requested: boolean;
  recovery_eligible: boolean;
  recovery_reason: string;
}

export interface StaleExecutionListResponse {
  items: StaleExecutionItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface StaleExecutionRecoverPayload {
  resume: boolean;
}

export interface StaleExecutionRecoverResponse {
  execution_id: string;
  previous_status: ExecutionStatus;
  recovered_status: ExecutionStatus;
  completed_tasks: number;
  total_tasks: number;
  error_code: string | null;
  recovered: boolean;
  message: string;
  execution: ExecutionSession;
}

export interface ReliabilityAlertItem {
  id: string;
  owner_id: string | null;
  alert_type: string;
  severity: ReliabilityAlertSeverity;
  component: ReliabilityComponent;
  title: string;
  message: string;
  is_acknowledged: boolean;
  acknowledged_at: string | null;
  created_at: string;
}

export interface ReliabilityAlertListResponse {
  items: ReliabilityAlertItem[];
  total: number;
  unacknowledged_count: number;
  limit: number;
  offset: number;
}

export interface ReliabilityAlertAcknowledgeResponse {
  alert: ReliabilityAlertItem;
  acknowledged: boolean;
  message: string;
}

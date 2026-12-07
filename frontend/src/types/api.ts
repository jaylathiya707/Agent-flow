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

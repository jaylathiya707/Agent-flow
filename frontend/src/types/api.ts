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

import type {
  ApprovalEntityType,
  ApprovalRequestItem,
  PolicyScopeType,
  RiskLevel,
} from "../../types/api";

export const RESTRICTED_TOOL_KEYS: ReadonlySet<string> = new Set([
  "http_api_post",
  "workspace_write_file",
]);

export const MIN_POLICY_TTL_SECONDS = 60;
export const MAX_POLICY_TTL_SECONDS = 604800;

export function sanitizeDisplayText(value: string | null | undefined): string {
  if (!value) {
    return "";
  }
  if (value.includes("AES256GCM:v1:")) {
    return value.replace(/AES256GCM:v1:[A-Za-z0-9_\-=]+/g, "[REDACTED]");
  }
  return value;
}

export function sanitizeDisplayRecord(
  record: Record<string, unknown> | null | undefined
): Record<string, unknown> {
  if (!record || typeof record !== "object") {
    return {};
  }
  const blocked = new Set([
    "encrypted_arguments",
    "encrypted_task_specs",
    "encrypted_task_overrides",
    "raw_arguments",
    "raw_headers",
    "password_hash",
  ]);
  const out: Record<string, unknown> = {};
  for (const [key, val] of Object.entries(record)) {
    if (blocked.has(key.toLowerCase())) {
      out[key] = "[REDACTED]";
      continue;
    }
    if (typeof val === "string") {
      out[key] = sanitizeDisplayText(val);
    } else if (Array.isArray(val)) {
      out[key] = val.map((item) =>
        typeof item === "string"
          ? sanitizeDisplayText(item)
          : item && typeof item === "object"
            ? sanitizeDisplayRecord(item as Record<string, unknown>)
            : item
      );
    } else if (val && typeof val === "object") {
      out[key] = sanitizeDisplayRecord(val as Record<string, unknown>);
    } else {
      out[key] = val;
    }
  }
  return out;
}

export function formatEntityTypeLabel(entityType: ApprovalEntityType): string {
  switch (entityType) {
    case "EXTERNAL_TOOL":
      return "External Tool";
    case "WORKFLOW_TOOL":
      return "Workflow Tool Gate";
    case "WORKFLOW_PLAN":
      return "Workflow Plan Gate";
    case "EXECUTION_SESSION":
      return "Execution Session";
    case "PLANNING_SESSION":
      return "Planning Session";
    default:
      return entityType;
  }
}

export function describeApprovalRequestTitle(req: ApprovalRequestItem): string {
  const safePayload = sanitizeDisplayRecord(req.redacted_payload);
  const planTitle =
    typeof safePayload.plan_title === "string" ? safePayload.plan_title.trim() : "";
  const toolId = typeof safePayload.tool_id === "string" ? safePayload.tool_id.trim() : "";
  const goal = typeof safePayload.goal === "string" ? safePayload.goal.trim() : "";

  if (toolId) {
    return `Tool "${toolId}" (${formatEntityTypeLabel(req.entity_type)})`;
  }
  if (planTitle) {
    return planTitle;
  }
  if (goal) {
    return goal;
  }
  return `${formatEntityTypeLabel(req.entity_type)} • ${req.entity_id.slice(0, 8)}`;
}

export interface CommentValidationResult {
  valid: boolean;
  required: boolean;
  error: string | null;
}

export function validateDecisionComment(
  request: ApprovalRequestItem,
  mode: "approve" | "reject",
  rawComment: string
): CommentValidationResult {
  const trimmed = rawComment.trim();
  const snapshot = request.policy_snapshot ?? {};

  if (mode === "reject") {
    const required = snapshot.require_comment_on_reject !== false;
    if (required && !trimmed) {
      return {
        valid: false,
        required: true,
        error: "A rejection reason is required by the active approval policy.",
      };
    }
    return { valid: true, required, error: null };
  }

  const criticalRequired =
    request.risk_level === "CRITICAL" && snapshot.require_comment_on_critical_approve !== false;
  if (criticalRequired && !trimmed) {
    return {
      valid: false,
      required: true,
      error: "An approval comment is required for CRITICAL-risk requests.",
    };
  }
  return { valid: true, required: criticalRequired, error: null };
}

export interface PolicyFormValidationInput {
  scope_type: PolicyScopeType;
  scope_key: string;
  auto_approve_max_risk: RiskLevel;
  default_ttl_seconds: number;
}

export function validatePolicyFormInput(input: PolicyFormValidationInput): string | null {
  const cleanedKey = input.scope_key.trim();
  if (!cleanedKey) {
    return "Policy scope key cannot be blank.";
  }
  if (input.auto_approve_max_risk === "HIGH" || input.auto_approve_max_risk === "CRITICAL") {
    return "Mandatory safety floor: HIGH and CRITICAL actions must always require human approval.";
  }
  if (
    input.scope_type === "TOOL" &&
    RESTRICTED_TOOL_KEYS.has(cleanedKey.toLowerCase()) &&
    input.auto_approve_max_risk !== "LOW"
  ) {
    return `Restricted tool '${cleanedKey.toLowerCase()}' must keep auto-approve risk at LOW.`;
  }
  if (
    !Number.isInteger(input.default_ttl_seconds) ||
    input.default_ttl_seconds < MIN_POLICY_TTL_SECONDS ||
    input.default_ttl_seconds > MAX_POLICY_TTL_SECONDS
  ) {
    return `Default TTL must be between ${MIN_POLICY_TTL_SECONDS} and ${MAX_POLICY_TTL_SECONDS} seconds.`;
  }
  return null;
}

export function formatGovernanceTimestamp(isoString: string | null | undefined): string {
  if (!isoString) {
    return "—";
  }
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) {
    return isoString;
  }
  return date.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function toIsoDateBoundary(dateValue: string, endOfDay: boolean): string | undefined {
  const cleaned = dateValue.trim();
  if (!cleaned) {
    return undefined;
  }
  return endOfDay ? `${cleaned}T23:59:59Z` : `${cleaned}T00:00:00Z`;
}

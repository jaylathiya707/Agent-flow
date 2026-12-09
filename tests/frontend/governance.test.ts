import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  describeApprovalRequestTitle,
  formatEntityTypeLabel,
  formatGovernanceTimestamp,
  sanitizeDisplayRecord,
  sanitizeDisplayText,
  toIsoDateBoundary,
  validateDecisionComment,
  validatePolicyFormInput,
} from "../../frontend/src/components/governance/governanceHelpers.ts";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, "..", "..");

function makeApprovalRequest(overrides: Record<string, unknown> = {}) {
  return {
    id: "req-12345678-0000-0000-0000-000000000001",
    owner_id: "user-1",
    entity_type: "EXTERNAL_TOOL" as const,
    entity_id: "exec-12345678",
    workflow_run_id: null,
    status: "PENDING" as const,
    risk_level: "MEDIUM" as const,
    risk_score: 50,
    risk_factors: ["external_network_read"],
    policy_id: "pol-1",
    policy_snapshot: {
      require_comment_on_reject: true,
      require_comment_on_critical_approve: true,
    },
    requested_by_agent: "external_tool_service",
    action_spec_hash: "abc123def456",
    redacted_payload: {
      tool_id: "web_search",
      arguments: { query: "agentflow governance" },
    },
    expires_at: null,
    decided_by_user_id: null,
    decision_comment: null,
    decided_at: null,
    consumed_at: null,
    created_at: "2026-12-09T10:00:00Z",
    updated_at: "2026-12-09T10:00:00Z",
    ...overrides,
  };
}

test("sanitizeDisplayText strips AES256GCM ciphertext tokens", () => {
  const raw = "Header token AES256GCM:v1:dGhpcyBpcyBhIHNlY3JldA== end";
  const cleaned = sanitizeDisplayText(raw);
  assert.equal(cleaned.includes("AES256GCM:v1:"), false);
  assert.equal(cleaned, "Header token [REDACTED] end");
});

test("sanitizeDisplayRecord redacts blocked secret fields recursively", () => {
  const input = {
    tool_id: "http_api_post",
    encrypted_arguments: "AES256GCM:v1:abc123",
    nested: {
      encrypted_task_specs: "AES256GCM:v1:xyz",
      raw_headers: { Authorization: "Bearer xyz" },
      note: "AES256GCM:v1:token_here==",
    },
  };
  const output = sanitizeDisplayRecord(input);
  assert.equal(output.encrypted_arguments, "[REDACTED]");
  const nested = output.nested as Record<string, unknown>;
  assert.equal(nested.encrypted_task_specs, "[REDACTED]");
  assert.equal(nested.raw_headers, "[REDACTED]");
  assert.equal(nested.note, "[REDACTED]");
  assert.equal(output.tool_id, "http_api_post");
});

test("validateDecisionComment enforces reject comment and CRITICAL approval comment", () => {
  const criticalReq = makeApprovalRequest({ risk_level: "CRITICAL" });

  // CRITICAL approval requires comment by default
  const criticalEmpty = validateDecisionComment(criticalReq, "approve", "   ");
  assert.equal(criticalEmpty.valid, false);
  assert.equal(criticalEmpty.required, true);

  const criticalFilled = validateDecisionComment(criticalReq, "approve", "Verified target URL");
  assert.equal(criticalFilled.valid, true);

  // MEDIUM approval allows empty comment
  const mediumReq = makeApprovalRequest({ risk_level: "MEDIUM" });
  const mediumEmpty = validateDecisionComment(mediumReq, "approve", "");
  assert.equal(mediumEmpty.valid, true);
  assert.equal(mediumEmpty.required, false);

  // Rejection requires comment when require_comment_on_reject is true
  const rejectEmpty = validateDecisionComment(mediumReq, "reject", "   ");
  assert.equal(rejectEmpty.valid, false);
  assert.equal(rejectEmpty.required, true);

  // Respects explicit false in policy snapshot
  const permissiveReq = makeApprovalRequest({
    risk_level: "CRITICAL",
    policy_snapshot: {
      require_comment_on_reject: false,
      require_comment_on_critical_approve: false,
    },
  });
  assert.equal(validateDecisionComment(permissiveReq, "reject", "").valid, true);
  assert.equal(validateDecisionComment(permissiveReq, "approve", "").valid, true);
});

test("validatePolicyFormInput enforces mandatory safety floors and TTL bounds", () => {
  // Reject HIGH and CRITICAL auto-approve ceilings
  assert.ok(
    validatePolicyFormInput({
      scope_type: "GLOBAL",
      scope_key: "default",
      auto_approve_max_risk: "HIGH",
      default_ttl_seconds: 3600,
    })
  );
  assert.ok(
    validatePolicyFormInput({
      scope_type: "GLOBAL",
      scope_key: "default",
      auto_approve_max_risk: "CRITICAL",
      default_ttl_seconds: 3600,
    })
  );

  // Restricted tools cannot be raised to MEDIUM
  assert.ok(
    validatePolicyFormInput({
      scope_type: "TOOL",
      scope_key: "http_api_post",
      auto_approve_max_risk: "MEDIUM",
      default_ttl_seconds: 3600,
    })
  );
  assert.ok(
    validatePolicyFormInput({
      scope_type: "TOOL",
      scope_key: "workspace_write_file",
      auto_approve_max_risk: "MEDIUM",
      default_ttl_seconds: 3600,
    })
  );

  // Restricted tools at LOW pass
  assert.equal(
    validatePolicyFormInput({
      scope_type: "TOOL",
      scope_key: "http_api_post",
      auto_approve_max_risk: "LOW",
      default_ttl_seconds: 3600,
    }),
    null
  );

  // Out-of-range TTL fails
  assert.ok(
    validatePolicyFormInput({
      scope_type: "GLOBAL",
      scope_key: "default",
      auto_approve_max_risk: "LOW",
      default_ttl_seconds: 10,
    })
  );
  assert.ok(
    validatePolicyFormInput({
      scope_type: "GLOBAL",
      scope_key: "default",
      auto_approve_max_risk: "LOW",
      default_ttl_seconds: 9999999,
    })
  );

  // Valid MEDIUM global policy passes
  assert.equal(
    validatePolicyFormInput({
      scope_type: "GLOBAL",
      scope_key: "default",
      auto_approve_max_risk: "MEDIUM",
      default_ttl_seconds: 3600,
    }),
    null
  );
});

test("describeApprovalRequestTitle and date/entity helpers behave deterministically", () => {
  const toolReq = makeApprovalRequest();
  assert.equal(describeApprovalRequestTitle(toolReq), 'Tool "web_search" (External Tool)');

  const planReq = makeApprovalRequest({
    entity_type: "PLANNING_SESSION",
    redacted_payload: { plan_title: "Architecture Audit", goal: "Fallback Goal" },
  });
  assert.equal(describeApprovalRequestTitle(planReq), "Architecture Audit");

  assert.equal(formatEntityTypeLabel("WORKFLOW_TOOL"), "Workflow Tool Gate");
  assert.equal(toIsoDateBoundary("2026-12-09", false), "2026-12-09T00:00:00Z");
  assert.equal(toIsoDateBoundary("2026-12-09", true), "2026-12-09T23:59:59Z");
  assert.equal(toIsoDateBoundary("", true), undefined);
  assert.equal(formatGovernanceTimestamp(null), "—");
});

test("governance components never store credentials in localStorage/sessionStorage and enforce read-only contracts", () => {
  const filesToCheck = [
    "frontend/src/lib/api.ts",
    "frontend/src/components/GovernanceView.tsx",
    "frontend/src/components/governance/ApprovalInboxTab.tsx",
    "frontend/src/components/governance/ApprovalDecisionDialog.tsx",
    "frontend/src/components/governance/PolicyManagementTab.tsx",
    "frontend/src/components/governance/AuditHistoryTab.tsx",
    "frontend/src/components/governance/NotificationCenterTab.tsx",
    "frontend/src/components/governance/governanceHelpers.ts",
  ];

  for (const relPath of filesToCheck) {
    const content = fs.readFileSync(path.join(repoRoot, relPath), "utf8");
    assert.equal(
      content.includes("localStorage.setItem") || content.includes("sessionStorage.setItem"),
      false,
      `${relPath} must never persist credentials or governance data in web storage`
    );
  }

  // Audit viewer must not call any mutation endpoint
  const auditSource = fs.readFileSync(
    path.join(repoRoot, "frontend/src/components/governance/AuditHistoryTab.tsx"),
    "utf8"
  );
  assert.equal(auditSource.includes("DELETE"), false);

  // Policy tab must prevent editing system policies
  const policySource = fs.readFileSync(
    path.join(repoRoot, "frontend/src/components/governance/PolicyManagementTab.tsx"),
    "utf8"
  );
  assert.equal(policySource.includes("if (policy.is_system)"), true);
  assert.equal(policySource.includes("System Default (Read-Only)"), true);

  // GovernanceView must isolate overview endpoint failures cleanly and label failed endpoints
  const govViewSource = fs.readFileSync(
    path.join(repoRoot, "frontend/src/components/GovernanceView.tsx"),
    "utf8"
  );
  assert.equal(govViewSource.includes("Promise.allSettled"), true);
  assert.equal(govViewSource.includes("formatEndpointFailure"), true);
  assert.equal(govViewSource.includes("GET /api/governance/approvals"), true);
  assert.equal(govViewSource.includes("GET /api/governance/notifications"), true);
  assert.equal(govViewSource.includes("GET /api/governance/audit"), true);
  assert.equal(govViewSource.includes("GET /api/governance/policies"), true);
});

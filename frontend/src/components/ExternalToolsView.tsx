import { useEffect, useState } from "react";
import { ConfirmDialog } from "./ConfirmDialog";
import type {
  ExternalToolDefinition,
  ExternalToolExecutePayload,
  ExternalToolExecution,
  ExternalToolPermissionLevel,
  Project,
} from "../types/api";

interface ExternalToolsViewProps {
  tools: ExternalToolDefinition[];
  toolsLoading: boolean;
  history: ExternalToolExecution[];
  historyLoading: boolean;
  projects: Project[];
  executing: boolean;
  togglingToolId: string | null;
  decidingExecutionId: string | null;
  deletingExecutionId: string | null;
  error: string | null;
  onRefresh: () => void;
  onToggleTool: (toolId: string, enabled: boolean) => Promise<void>;
  onExecuteTool: (payload: ExternalToolExecutePayload) => Promise<ExternalToolExecution | null>;
  onApproveExecution: (executionId: string, reason?: string) => Promise<void>;
  onRejectExecution: (executionId: string, reason?: string) => Promise<void>;
  onCancelExecution: (executionId: string) => Promise<void>;
  onDeleteExecution: (executionId: string) => Promise<void>;
}

const DEFAULT_ARG_TEMPLATES: Record<string, Record<string, unknown>> = {
  web_search: { query: "FastAPI PostgreSQL reliability architecture", max_results: 3 },
  http_api_get: { url: "https://api.github.com", headers: {}, query_params: {} },
  http_api_post: { url: "https://api.example.com/webhook", headers: {}, json_body: { ping: true } },
  csv_analyze: { csv_text: "task,hours,cost\nAPI,4,120\nUI,3,90", max_preview_rows: 5 },
  data_filter: {
    rows: [
      { name: "auth", priority: "HIGH", hours: 4 },
      { name: "docs", priority: "LOW", hours: 1 },
    ],
    predicates: [{ field: "priority", operator: "eq", value: "HIGH" }],
    limit: 10,
  },
  python_calculate: { expression: "round((12.5 * 4) + 18, 2)", precision: 2 },
  json_process: {
    operation: "summarize",
    data: { service: "AgentFlow", phase: 9 },
  },
  workspace_read_file: { relative_path: "notes.txt" },
  workspace_write_file: { relative_path: "notes.txt", content: "Sample note", overwrite: false },
};

function getStatusBadgeClass(status: ExternalToolExecution["status"]): string {
  switch (status) {
    case "SUCCEEDED":
      return "bg-emerald-500/15 text-emerald-300 border-emerald-500/30";
    case "AWAITING_APPROVAL":
      return "bg-amber-500/15 text-amber-300 border-amber-500/30";
    case "RUNNING":
    case "PENDING":
      return "bg-indigo-500/15 text-indigo-300 border-indigo-500/30";
    case "FAILED":
    case "REJECTED":
      return "bg-rose-500/15 text-rose-300 border-rose-500/30";
    default:
      return "bg-slate-800 text-slate-300 border-slate-700";
  }
}

function getPermissionBadgeClass(perm: string): string {
  if (perm === "DESTRUCTIVE") {
    return "bg-rose-500/15 text-rose-300 border-rose-500/30";
  }
  if (perm === "WRITE") {
    return "bg-amber-500/15 text-amber-300 border-amber-500/30";
  }
  return "bg-emerald-500/15 text-emerald-300 border-emerald-500/30";
}

export function ExternalToolsView({
  tools,
  toolsLoading,
  history,
  historyLoading,
  projects,
  executing,
  togglingToolId,
  decidingExecutionId,
  deletingExecutionId,
  error,
  onRefresh,
  onToggleTool,
  onExecuteTool,
  onApproveExecution,
  onRejectExecution,
  onCancelExecution,
  onDeleteExecution,
}: ExternalToolsViewProps) {
  const [selectedToolId, setSelectedToolId] = useState<string>("");
  const [selectedExecution, setSelectedExecution] = useState<ExternalToolExecution | null>(null);
  const [argsJsonText, setArgsJsonText] = useState<string>('{\n  "expression": "2 + 2"\n}');
  const [argsParseError, setArgsParseError] = useState<string | null>(null);
  const [grantWrite, setGrantWrite] = useState<boolean>(false);
  const [projectId, setProjectId] = useState<string>("");
  const [idempotencyKey, setIdempotencyKey] = useState<string>("");
  const [approvalPendingConfirm, setApprovalPendingConfirm] =
    useState<ExternalToolExecution | null>(null);
  const [executionPendingDelete, setExecutionPendingDelete] =
    useState<ExternalToolExecution | null>(null);

  useEffect(() => {
    if (!selectedToolId && tools.length > 0) {
      const initial = tools[0];
      setSelectedToolId(initial.tool_id);
      const tmpl = DEFAULT_ARG_TEMPLATES[initial.tool_id] ?? {};
      setArgsJsonText(JSON.stringify(tmpl, null, 2));
      setGrantWrite(initial.permission_level === "WRITE" || initial.permission_level === "DESTRUCTIVE");
    }
  }, [tools, selectedToolId]);

  const activeTool = tools.find((t) => t.tool_id === selectedToolId) ?? tools[0] ?? null;
  const pendingApprovals = history.filter((item) => item.status === "AWAITING_APPROVAL");

  const handleSelectTool = (tool: ExternalToolDefinition) => {
    setSelectedToolId(tool.tool_id);
    const tmpl = DEFAULT_ARG_TEMPLATES[tool.tool_id] ?? {};
    setArgsJsonText(JSON.stringify(tmpl, null, 2));
    setArgsParseError(null);
    setGrantWrite(tool.permission_level === "WRITE" || tool.permission_level === "DESTRUCTIVE");
  };

  const handleRunSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeTool) return;
    setArgsParseError(null);

    let parsedArgs: Record<string, unknown>;
    try {
      const raw = JSON.parse(argsJsonText || "{}");
      if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
        setArgsParseError("Tool arguments must be a JSON object.");
        return;
      }
      parsedArgs = raw as Record<string, unknown>;
    } catch (err) {
      setArgsParseError(err instanceof Error ? err.message : "Invalid JSON syntax.");
      return;
    }

    const granted_permissions: ExternalToolPermissionLevel[] = ["READ"];
    if (grantWrite) {
      granted_permissions.push("WRITE", "DESTRUCTIVE");
    }

    const res = await onExecuteTool({
      tool_id: activeTool.tool_id,
      arguments: parsedArgs,
      granted_permissions,
      project_id: projectId || null,
      idempotency_key: idempotencyKey.trim() || null,
    });
    if (res) {
      setSelectedExecution(res);
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-6">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div>
            <h2 className="text-xl font-semibold text-white">
              External Tool Integration Framework (Phase 9)
            </h2>
            <p className="text-sm text-slate-400 mt-1">
              Discover registered tools, manage per-user enabled states, inspect configuration
              readiness without exposing credentials, and approve restricted actions safely.
            </p>
          </div>
          <button
            type="button"
            onClick={onRefresh}
            className="self-start rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700 cursor-pointer"
          >
            Refresh Tools
          </button>
        </div>

        {error && (
          <div className="mt-4 rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-200">
            {error}
          </div>
        )}
      </div>

      {/* Pending Human Approval Queue */}
      {pendingApprovals.length > 0 && (
        <div className="rounded-2xl border border-amber-500/40 bg-amber-500/10 p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-amber-200">
              Pending Restricted Tool Approvals ({pendingApprovals.length})
            </h3>
            <span className="text-xs text-amber-300">
              WRITE/DESTRUCTIVE tools never run without explicit user approval
            </span>
          </div>
          <div className="space-y-2.5">
            {pendingApprovals.map((item) => (
              <div
                key={item.id}
                className="rounded-xl border border-amber-500/30 bg-slate-950/80 p-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-3"
              >
                <div className="space-y-1 text-xs">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="font-semibold text-white">{item.tool_name}</span>
                    <span
                      className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${getPermissionBadgeClass(item.permission_level)}`}
                    >
                      {item.permission_level}
                    </span>
                    <span className="text-slate-400">
                      requested by: {item.requested_by_agent}
                    </span>
                  </div>
                  <pre className="text-[11px] text-slate-300 bg-slate-900/90 rounded p-2 overflow-x-auto">
                    {JSON.stringify(item.arguments, null, 2)}
                  </pre>
                </div>

                <div className="flex items-center gap-2 shrink-0">
                  <button
                    type="button"
                    disabled={decidingExecutionId === item.id}
                    onClick={() => setApprovalPendingConfirm(item)}
                    className="rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-50 cursor-pointer"
                  >
                    Approve & Run
                  </button>
                  <button
                    type="button"
                    disabled={decidingExecutionId === item.id}
                    onClick={() => void onRejectExecution(item.id, "Rejected by user.")}
                    className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 text-xs font-medium text-rose-200 hover:bg-rose-500/20 disabled:opacity-50 cursor-pointer"
                  >
                    Reject
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Row 1: Available Tools + Tool Runner */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Tool Catalog */}
        <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-6 space-y-4">
          <h3 className="text-base font-semibold text-white">
            Available Tools ({tools.length})
          </h3>
          {toolsLoading ? (
            <p className="text-sm text-slate-400">Loading registered tools...</p>
          ) : (
            <div className="space-y-3 max-h-[28rem] overflow-y-auto pr-1">
              {tools.map((tool) => (
                <div
                  key={tool.tool_id}
                  className={`rounded-xl border p-3.5 transition-colors ${
                    activeTool?.tool_id === tool.tool_id
                      ? "border-indigo-500/60 bg-indigo-500/10"
                      : "border-slate-800 bg-slate-950/60"
                  }`}
                >
                  <div className="flex items-start justify-between gap-3">
                    <button
                      type="button"
                      onClick={() => handleSelectTool(tool)}
                      className="text-left flex-1 cursor-pointer space-y-1"
                    >
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="text-sm font-semibold text-white">{tool.name}</span>
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] font-mono text-slate-300">
                          {tool.tool_id}
                        </span>
                        <span className="rounded bg-indigo-500/15 px-1.5 py-0.5 text-[10px] text-indigo-300">
                          {tool.category}
                        </span>
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${getPermissionBadgeClass(tool.permission_level)}`}
                        >
                          {tool.permission_level}
                        </span>
                      </div>
                      <p className="text-xs text-slate-400">{tool.description}</p>
                      <div className="flex items-center gap-2 flex-wrap pt-1 text-[11px]">
                        <span
                          className={`rounded px-1.5 py-0.5 ${
                            tool.configured
                              ? "bg-emerald-500/15 text-emerald-300"
                              : "bg-amber-500/15 text-amber-300"
                          }`}
                        >
                          {tool.configured ? "Configured" : "Not Configured"}
                        </span>
                        <span className="text-slate-400">
                          Timeout: {tool.timeout_seconds}s • Max attempts:{" "}
                          {tool.retry_policy.max_attempts}
                        </span>
                      </div>
                      {tool.configuration_note && (
                        <p className="text-[11px] text-amber-300/90 pt-0.5">
                          {tool.configuration_note}
                        </p>
                      )}
                    </button>

                    <button
                      type="button"
                      disabled={togglingToolId === tool.tool_id}
                      onClick={() => void onToggleTool(tool.tool_id, !tool.enabled)}
                      className={`rounded-lg border px-2.5 py-1 text-xs font-medium cursor-pointer disabled:opacity-50 ${
                        tool.enabled
                          ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20"
                          : "border-slate-700 bg-slate-900 text-slate-400 hover:bg-slate-800"
                      }`}
                    >
                      {togglingToolId === tool.tool_id
                        ? "..."
                        : tool.enabled
                          ? "Enabled"
                          : "Disabled"}
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Execute Selected Tool */}
        <form
          onSubmit={(e) => void handleRunSubmit(e)}
          className="rounded-2xl border border-slate-800 bg-slate-900/70 p-6 space-y-4"
        >
          <div>
            <h3 className="text-base font-semibold text-white">
              Invoke Tool {activeTool ? `— ${activeTool.name}` : ""}
            </h3>
            <p className="text-xs text-slate-400 mt-0.5">
              Strict Pydantic argument validation, SSRF guards, secret redaction, and HITL gates
              are enforced server-side.
            </p>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1">
                Project Scope (optional)
              </label>
              <select
                value={projectId}
                onChange={(e) => setProjectId(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
              >
                <option value="">None</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1">
                Idempotency Key (optional)
              </label>
              <input
                type="text"
                value={idempotencyKey}
                onChange={(e) => setIdempotencyKey(e.target.value)}
                placeholder="e.g. run-report-001"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
              />
            </div>
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1">
              Arguments (JSON)
            </label>
            <textarea
              rows={7}
              value={argsJsonText}
              onChange={(e) => setArgsJsonText(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
            />
            {argsParseError && (
              <p className="text-xs text-rose-300 mt-1">{argsParseError}</p>
            )}
          </div>

          <label className="inline-flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={grantWrite}
              onChange={(e) => setGrantWrite(e.target.checked)}
              className="rounded border-slate-700 bg-slate-950 text-indigo-500"
            />
            Grant WRITE/DESTRUCTIVE permission (still pauses for human approval)
          </label>

          {activeTool && !activeTool.configured && (
            <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-200">
              {activeTool.configuration_note ||
                "This tool is not configured on the backend server yet."}{" "}
              Save your root <code className="font-mono">.env</code> file, restart the backend server,
              and click <strong>Refresh Tools</strong>.
            </div>
          )}

          <button
            type="submit"
            disabled={!activeTool || executing || !activeTool.enabled || !activeTool.configured}
            className="w-full rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
          >
            {executing
              ? "Running Tool..."
              : activeTool && !activeTool.configured
                ? "Tool Not Configured"
                : activeTool?.requires_approval
                  ? "Queue Restricted Tool Request"
                  : "Execute Tool"}
          </button>
        </form>
      </div>

      {/* Row 2: Execution History & Result Inspector */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-6 space-y-4">
          <h3 className="text-base font-semibold text-white">
            Tool Execution History ({history.length})
          </h3>
          {historyLoading ? (
            <p className="text-sm text-slate-400">Loading history...</p>
          ) : history.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-800 p-6 text-center text-sm text-slate-400">
              No tool executions recorded yet.
            </div>
          ) : (
            <div className="space-y-2.5 max-h-96 overflow-y-auto pr-1">
              {history.map((item) => (
                <div
                  key={item.id}
                  className={`rounded-xl border p-3.5 transition-colors ${
                    selectedExecution?.id === item.id
                      ? "border-indigo-500/60 bg-indigo-500/10"
                      : "border-slate-800 bg-slate-950/60"
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <button
                      type="button"
                      onClick={() => setSelectedExecution(item)}
                      className="text-left flex-1 cursor-pointer space-y-1"
                    >
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="text-sm font-medium text-white">{item.tool_name}</span>
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${getStatusBadgeClass(item.status)}`}
                        >
                          {item.status}
                        </span>
                        {item.is_live_data && item.status === "SUCCEEDED" && (
                          <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] text-emerald-300">
                            LIVE DATA
                          </span>
                        )}
                      </div>
                      <p className="text-xs text-slate-400">
                        {item.tool_id} • {item.permission_level} • {item.attempts_made}/
                        {item.max_attempts} attempt(s) • {item.duration_ms.toFixed(1)} ms
                      </p>
                    </button>

                    {(item.status === "PENDING" ||
                      item.status === "AWAITING_APPROVAL" ||
                      item.status === "RUNNING") ? (
                      <button
                        type="button"
                        disabled={decidingExecutionId === item.id}
                        onClick={() => void onCancelExecution(item.id)}
                        className="rounded border border-rose-500/30 bg-rose-500/10 px-2 py-1 text-[11px] text-rose-300 hover:bg-rose-500/20 disabled:opacity-50 cursor-pointer"
                      >
                        Cancel
                      </button>
                    ) : (
                      <button
                        type="button"
                        disabled={deletingExecutionId === item.id}
                        onClick={() => setExecutionPendingDelete(item)}
                        className="rounded border border-rose-500/30 bg-rose-500/10 px-2 py-1 text-[11px] text-rose-300 hover:bg-rose-500/20 disabled:opacity-50 cursor-pointer"
                      >
                        {deletingExecutionId === item.id ? "Deleting..." : "Delete"}
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Result & Redacted Payload Inspector */}
        <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-6 space-y-4">
          <h3 className="text-base font-semibold text-white">Execution Output & Audit Details</h3>
          {!selectedExecution ? (
            <div className="rounded-xl border border-dashed border-slate-800 p-6 text-center text-sm text-slate-400">
              Select a tool execution on the left to view redacted arguments, outputs, and errors.
            </div>
          ) : (
            <div className="space-y-3 text-xs">
              <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3 flex items-center justify-between flex-wrap gap-2">
                <span className="font-semibold text-white">
                  {selectedExecution.tool_name} ({selectedExecution.tool_id})
                </span>
                <span
                  className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${getStatusBadgeClass(selectedExecution.status)}`}
                >
                  {selectedExecution.status}
                </span>
              </div>

              {selectedExecution.error_message && (
                <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-rose-200">
                  <div className="font-semibold">
                    Error {selectedExecution.error_code ? `(${selectedExecution.error_code})` : ""}:
                  </div>
                  <p className="mt-1">{selectedExecution.error_message}</p>
                </div>
              )}

              <div>
                <div className="text-slate-400 font-medium mb-1">Redacted Input Arguments</div>
                <pre className="rounded-xl border border-slate-800 bg-slate-950 p-3 text-[11px] text-slate-300 overflow-x-auto max-h-36">
                  {JSON.stringify(selectedExecution.arguments, null, 2)}
                </pre>
              </div>

              <div>
                <div className="text-slate-400 font-medium mb-1">Redacted Structured Output</div>
                <pre className="rounded-xl border border-slate-800 bg-slate-950 p-3 text-[11px] text-slate-200 overflow-x-auto max-h-56">
                  {JSON.stringify(selectedExecution.output, null, 2)}
                </pre>
              </div>
            </div>
          )}
        </div>
      </div>

      <ConfirmDialog
        open={Boolean(approvalPendingConfirm)}
        title="Approve Restricted Tool Execution"
        message={
          approvalPendingConfirm
            ? `Explicitly approve and run "${approvalPendingConfirm.tool_name}" (${approvalPendingConfirm.permission_level})? Agents cannot approve restricted operations on their own.`
            : ""
        }
        confirmLabel="Approve & Execute"
        submitting={Boolean(decidingExecutionId)}
        onCancel={() => setApprovalPendingConfirm(null)}
        onConfirm={() => {
          if (approvalPendingConfirm) {
            const targetId = approvalPendingConfirm.id;
            setApprovalPendingConfirm(null);
            void onApproveExecution(targetId, "Explicitly approved in UI.");
          }
        }}
      />

      <ConfirmDialog
        open={Boolean(executionPendingDelete)}
        title="Delete Tool Execution Record"
        message={
          executionPendingDelete
            ? `Permanently delete tool execution history for "${executionPendingDelete.tool_name}" (${executionPendingDelete.status})? This action cannot be undone. Tool configurations, projects, and workflows will not be affected.`
            : ""
        }
        confirmLabel="Delete Permanently"
        submitting={Boolean(deletingExecutionId)}
        onCancel={() => setExecutionPendingDelete(null)}
        onConfirm={() => {
          if (executionPendingDelete) {
            const targetId = executionPendingDelete.id;
            setExecutionPendingDelete(null);
            void onDeleteExecution(targetId)
              .then(() => {
                if (selectedExecution?.id === targetId) {
                  setSelectedExecution(null);
                }
              })
              .catch(() => {
                // Error feedback & banner handled by parent handler
              });
          }
        }}
      />
    </div>
  );
}

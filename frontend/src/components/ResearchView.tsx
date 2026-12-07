import { useState, type FormEvent } from "react";
import { ConfirmDialog } from "./ConfirmDialog";
import type {
  ResearchGeneratePayload,
  ResearchReport,
  ResearchReportSummary,
  RiskSeverity,
} from "../types/api";

interface ResearchViewProps {
  activeReport: ResearchReport | null;
  history: ResearchReportSummary[];
  historyLoading: boolean;
  generating: boolean;
  deletingId: string | null;
  error: string | null;
  onGenerate: (payload: ResearchGeneratePayload) => Promise<void>;
  onSelectReport: (researchId: string) => Promise<void>;
  onDeleteReport: (researchId: string) => Promise<void>;
  onSendToPlanner: (report: ResearchReport) => void;
}

const SEVERITY_BADGE: Record<RiskSeverity, string> = {
  LOW: "border-slate-700 bg-slate-800 text-slate-300",
  MEDIUM: "border-sky-500/30 bg-sky-500/10 text-sky-300",
  HIGH: "border-amber-500/30 bg-amber-500/10 text-amber-300",
  CRITICAL: "border-rose-500/30 bg-rose-500/10 text-rose-300",
};

export function ResearchView({
  activeReport,
  history,
  historyLoading,
  generating,
  deletingId,
  error,
  onGenerate,
  onSelectReport,
  onDeleteReport,
  onSendToPlanner,
}: ResearchViewProps) {
  const [goal, setGoal] = useState("");
  const [constraints, setConstraints] = useState("");
  const [preferredStack, setPreferredStack] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [reportPendingDelete, setReportPendingDelete] =
    useState<ResearchReportSummary | null>(null);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const trimmed = goal.trim();
    if (trimmed.length < 10) {
      setFormError("Please enter a project goal of at least 10 characters.");
      return;
    }
    setFormError(null);
    await onGenerate({
      goal: trimmed,
      constraints: constraints.trim() || null,
      preferred_tech_stack: preferredStack.trim() || null,
    });
  };

  const handleConfirmDelete = async () => {
    if (!reportPendingDelete) {
      return;
    }
    try {
      await onDeleteReport(reportPendingDelete.id);
    } finally {
      setReportPendingDelete(null);
    }
  };

  return (
    <div className="space-y-8">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight text-white">
            Research Agent Workspace
          </h2>
          <p className="text-sm text-slate-400">
            Analyze domain context, technical requirements, stack tradeoffs, risks, and missing
            information before sending structured research to the Intelligent Planner.
          </p>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-4 text-sm text-rose-200">
          {error}
        </div>
      )}

      {/* Goal Input + Saved Research History */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <form
          onSubmit={(e) => void handleSubmit(e)}
          className="lg:col-span-2 rounded-2xl border border-slate-800 bg-slate-900/60 p-6 space-y-4"
        >
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-semibold uppercase tracking-wider text-slate-300">
              1. Analyze Project Goal
            </h3>
            <button
              type="button"
              onClick={() =>
                setGoal(
                  "Build an e-commerce website with user authentication, product management, payment integration, shopping cart and admin dashboard."
                )
              }
              className="text-xs text-indigo-400 hover:text-indigo-300 cursor-pointer"
            >
              Load example goal
            </button>
          </div>

          {formError && (
            <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
              {formError}
            </div>
          )}

          <div className="space-y-1.5">
            <label htmlFor="research-goal" className="block text-xs font-medium text-slate-300">
              Project Goal <span className="text-rose-400">*</span>
            </label>
            <textarea
              id="research-goal"
              rows={4}
              maxLength={2000}
              value={goal}
              onChange={(e) => setGoal(e.target.value)}
              placeholder="e.g. Build a multi-tenant SaaS analytics workspace with RBAC, billing webhooks, and automated reporting."
              className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3.5 py-2.5 text-sm text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
            />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div className="space-y-1.5">
              <label htmlFor="research-stack" className="block text-xs font-medium text-slate-300">
                Preferred Tech Stack (Optional)
              </label>
              <input
                id="research-stack"
                type="text"
                maxLength={255}
                value={preferredStack}
                onChange={(e) => setPreferredStack(e.target.value)}
                placeholder="e.g. React, FastAPI, PostgreSQL"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div className="space-y-1.5">
              <label
                htmlFor="research-constraints"
                className="block text-xs font-medium text-slate-300"
              >
                Constraints (Optional)
              </label>
              <input
                id="research-constraints"
                type="text"
                maxLength={1000}
                value={constraints}
                onChange={(e) => setConstraints(e.target.value)}
                placeholder="e.g. MVP within 4 weeks, strict owner isolation"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>
          </div>

          <div className="flex items-center justify-between pt-2">
            <p className="text-xs text-slate-400">
              Works offline via deterministic research heuristics when no external LLM key is active.
            </p>
            <button
              type="submit"
              disabled={generating}
              className="rounded-lg bg-indigo-600 px-5 py-2.5 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50 cursor-pointer shrink-0"
            >
              {generating ? "Researching..." : "Generate Research"}
            </button>
          </div>
        </form>

        {/* Saved Research History Sidebar */}
        <aside className="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 space-y-4">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Saved Research History
            </h3>
            <span className="text-xs text-slate-500">{history.length} reports</span>
          </div>

          {historyLoading ? (
            <div className="space-y-2">
              {Array.from({ length: 3 }).map((_, idx) => (
                <div
                  key={idx}
                  className="h-16 animate-pulse rounded-xl border border-slate-800 bg-slate-950/60"
                />
              ))}
            </div>
          ) : history.length === 0 ? (
            <p className="text-xs text-slate-500 py-6 text-center">
              No saved research reports yet. Analyze a goal to create your first research report.
            </p>
          ) : (
            <div className="space-y-2 max-h-80 overflow-y-auto pr-1">
              {history.map((item) => {
                const isSelected = activeReport?.id === item.id;
                const isDeletingThis = deletingId === item.id;
                return (
                  <div
                    key={item.id}
                    className={`flex items-start gap-2 rounded-xl border p-3 transition-colors ${
                      isSelected
                        ? "border-indigo-500/60 bg-indigo-500/10"
                        : "border-slate-800 bg-slate-950/60 hover:bg-slate-900"
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => void onSelectReport(item.id)}
                      disabled={isDeletingThis}
                      className="flex-1 min-w-0 text-left space-y-1.5 cursor-pointer disabled:opacity-50"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-medium text-white truncate">
                          {item.report_title}
                        </span>
                        <span className="rounded-full border border-slate-700 bg-slate-800 px-2 py-0.5 text-[10px] font-medium text-slate-300 shrink-0">
                          {item.domain}
                        </span>
                      </div>
                      <div className="flex items-center justify-between text-[11px] text-slate-400">
                        <span>
                          {item.recommendation_count} stack recs • {item.risk_count} risks
                        </span>
                        <span>{item.is_fallback ? "Fallback" : item.generation_provider}</span>
                      </div>
                    </button>
                    <button
                      type="button"
                      onClick={() => setReportPendingDelete(item)}
                      disabled={Boolean(deletingId)}
                      aria-label={`Delete research ${item.report_title}`}
                      title="Delete research report"
                      className="shrink-0 rounded-lg p-1.5 text-slate-400 hover:bg-rose-500/15 hover:text-rose-300 disabled:opacity-40 cursor-pointer transition-colors"
                    >
                      <svg
                        xmlns="http://www.w3.org/2000/svg"
                        viewBox="0 0 20 20"
                        fill="currentColor"
                        className="h-4 w-4"
                        aria-hidden="true"
                      >
                        <path
                          fillRule="evenodd"
                          d="M8.75 1A2.75 2.75 0 0 0 6 3.75v.443c-.795.077-1.584.176-2.365.298a.75.75 0 1 0 .23 1.482l.149-.022.841 10.518A2.75 2.75 0 0 0 7.596 19h4.807a2.75 2.75 0 0 0 2.742-2.53l.841-10.52.149.023a.75.75 0 0 0 .23-1.482A41.03 41.03 0 0 0 14 4.193V3.75A2.75 2.75 0 0 0 11.25 1h-2.5ZM10 4c.84 0 1.673.025 2.5.075V3.75c0-.69-.56-1.25-1.25-1.25h-2.5c-.69 0-1.25.56-1.25 1.25v.325C8.327 4.025 9.16 4 10 4ZM8.58 7.72a.75.75 0 0 0-1.5.06l.3 7.5a.75.75 0 1 0 1.5-.06l-.3-7.5Zm4.34.06a.75.75 0 1 0-1.5-.06l-.3 7.5a.75.75 0 1 0 1.5.06l.3-7.5Z"
                          clipRule="evenodd"
                        />
                      </svg>
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </aside>
      </div>

      {/* Active Research Report Preview */}
      {activeReport && (
        <section className="space-y-6">
          {/* Knowledge Basis Disclosure + Send to Planner Banner */}
          <div className="rounded-2xl border border-indigo-500/30 bg-indigo-500/10 px-5 py-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
            <div className="space-y-1 text-xs text-indigo-100">
              <p className="font-semibold">
                {activeReport.is_fallback
                  ? "Offline Deterministic Research Analysis"
                  : `AI Research Report (${activeReport.generation_provider})`}
              </p>
              <p className="text-indigo-200/90">{activeReport.knowledge_basis_note}</p>
              {activeReport.fallback_reason && (
                <p className="text-indigo-300/90">Reason: {activeReport.fallback_reason}</p>
              )}
            </div>
            <button
              type="button"
              onClick={() => onSendToPlanner(activeReport)}
              className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-medium text-white hover:bg-indigo-500 cursor-pointer shrink-0"
            >
              Send Research to Planner →
            </button>
          </div>

          {/* Summary & Domain Card */}
          <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-6 space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded-full border border-indigo-500/30 bg-indigo-500/10 px-2.5 py-0.5 text-xs font-medium text-indigo-300">
                Domain: {activeReport.domain}
              </span>
              {activeReport.sub_domains.map((sd) => (
                <span
                  key={sd}
                  className="rounded-full border border-slate-700 bg-slate-800 px-2.5 py-0.5 text-xs text-slate-300"
                >
                  {sd}
                </span>
              ))}
              <span className="rounded-full border border-slate-700 bg-slate-950 px-2.5 py-0.5 text-xs text-slate-300">
                Validation: {activeReport.validation_status}
              </span>
            </div>

            <div className="space-y-2">
              <h3 className="text-xl font-semibold text-white">{activeReport.report_title}</h3>
              <p className="text-sm text-slate-300 leading-relaxed">
                {activeReport.executive_summary}
              </p>
              <p className="text-xs text-slate-400 leading-relaxed">
                <span className="font-medium text-slate-300">Domain Context: </span>
                {activeReport.domain_context}
              </p>
            </div>
          </div>

          {/* Requirements & Non-Functional Grid */}
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
            <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 space-y-2">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Functional Requirements
              </h4>
              <ul className="list-disc list-inside space-y-1 text-xs text-slate-300">
                {activeReport.functional_requirements.map((item, idx) => (
                  <li key={idx}>{item}</li>
                ))}
              </ul>
            </div>

            <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 space-y-2">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Technical Requirements
              </h4>
              <ul className="list-disc list-inside space-y-1 text-xs text-slate-300">
                {activeReport.technical_requirements.map((item, idx) => (
                  <li key={idx}>{item}</li>
                ))}
              </ul>
            </div>

            <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 space-y-2">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Non-Functional Requirements
              </h4>
              <ul className="list-disc list-inside space-y-1 text-xs text-slate-300">
                {activeReport.non_functional_requirements.map((item, idx) => (
                  <li key={idx}>{item}</li>
                ))}
              </ul>
            </div>
          </div>

          {/* Technology Recommendations */}
          <div className="space-y-3">
            <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Technology Recommendations ({activeReport.technology_recommendations.length})
            </h4>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {activeReport.technology_recommendations.map((tech, idx) => (
                <div
                  key={`${tech.category}-${idx}`}
                  className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-2"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] font-semibold uppercase tracking-wider text-indigo-400">
                      {tech.category}
                    </span>
                  </div>
                  <p className="text-sm font-semibold text-white">{tech.recommendation}</p>
                  <p className="text-xs text-slate-300 leading-relaxed">{tech.rationale}</p>
                  {tech.tradeoffs.length > 0 && (
                    <p className="text-[11px] text-amber-200/90">
                      <span className="font-medium">Tradeoffs: </span>
                      {tech.tradeoffs.join(" • ")}
                    </p>
                  )}
                  {tech.alternatives.length > 0 && (
                    <p className="text-[11px] text-slate-400">
                      <span className="font-medium text-slate-300">Alternatives: </span>
                      {tech.alternatives.join(", ")}
                    </p>
                  )}
                </div>
              ))}
            </div>
          </div>

          {/* Technical Risks + Implementation Challenges */}
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
            <div className="lg:col-span-2 rounded-xl border border-slate-800 bg-slate-900/60 p-5 space-y-3">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Technical Risks & Mitigations ({activeReport.technical_risks.length})
              </h4>
              <div className="space-y-3">
                {activeReport.technical_risks.map((risk, idx) => (
                  <div
                    key={`${risk.title}-${idx}`}
                    className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 space-y-1.5"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-semibold text-white">{risk.title}</span>
                      <span
                        className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${
                          SEVERITY_BADGE[risk.severity]
                        }`}
                      >
                        {risk.severity}
                      </span>
                    </div>
                    <p className="text-xs text-slate-400">
                      <span className="font-medium text-slate-300">Impact: </span>
                      {risk.impact}
                    </p>
                    <p className="text-xs text-emerald-200/90">
                      <span className="font-medium">Mitigation: </span>
                      {risk.mitigation}
                    </p>
                  </div>
                ))}
              </div>
            </div>

            <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-5 space-y-4">
              <div className="space-y-2">
                <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                  Implementation Challenges
                </h4>
                <ul className="list-disc list-inside space-y-1 text-xs text-slate-300">
                  {activeReport.implementation_challenges.map((c, idx) => (
                    <li key={idx}>{c}</li>
                  ))}
                </ul>
              </div>

              <div className="space-y-2 pt-3 border-t border-slate-800">
                <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                  Recommended Development Approach
                </h4>
                <p className="text-xs font-medium text-white">
                  {activeReport.development_approach.methodology}
                </p>
                <p className="text-xs text-slate-400">
                  {activeReport.development_approach.architecture_pattern}
                </p>
                <ul className="list-decimal list-inside space-y-1 text-xs text-slate-300">
                  {activeReport.development_approach.recommended_phases.map((p, idx) => (
                    <li key={idx}>{p}</li>
                  ))}
                </ul>
              </div>
            </div>
          </div>

          {/* Missing Information, Assumptions, and Planner Hints */}
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
            <div className="rounded-xl border border-amber-500/20 bg-amber-500/5 p-4 space-y-2">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-amber-300">
                Missing Information
              </h4>
              {activeReport.missing_information.length === 0 ? (
                <p className="text-xs text-slate-400">No major scope gaps flagged.</p>
              ) : (
                <ul className="list-disc list-inside space-y-1 text-xs text-amber-100/90">
                  {activeReport.missing_information.map((item, idx) => (
                    <li key={idx}>{item}</li>
                  ))}
                </ul>
              )}
            </div>

            <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 space-y-2">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Assumptions
              </h4>
              <ul className="list-disc list-inside space-y-1 text-xs text-slate-300">
                {activeReport.assumptions.map((item, idx) => (
                  <li key={idx}>{item}</li>
                ))}
              </ul>
            </div>

            <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 space-y-2">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-indigo-300">
                Planner Handoff Hints
              </h4>
              <ul className="list-disc list-inside space-y-1 text-xs text-slate-300">
                {activeReport.planner_hints.map((item, idx) => (
                  <li key={idx}>{item}</li>
                ))}
              </ul>
            </div>
          </div>
        </section>
      )}

      <ConfirmDialog
        open={Boolean(reportPendingDelete)}
        title="Delete Research Report"
        message={
          reportPendingDelete
            ? `Delete "${reportPendingDelete.report_title}" from saved research history?`
            : ""
        }
        confirmLabel="Delete Report"
        submitting={Boolean(
          reportPendingDelete && deletingId === reportPendingDelete.id
        )}
        onCancel={() => setReportPendingDelete(null)}
        onConfirm={() => void handleConfirmDelete()}
      />
    </div>
  );
}

import type {
  FailureAnalyticsItem,
  FailureCategory,
  ReliabilityComponent,
} from "../../types/api";
import { FailureCategoryBadge } from "./reliabilityBadges";
import { formatReliabilityTimestamp, sanitizeDisplayText } from "./reliabilityHelpers";

interface FailureAnalyticsPanelProps {
  items: FailureAnalyticsItem[];
  total: number;
  limit: number;
  offset: number;
  loading: boolean;
  error: string | null;
  categoryFilter: FailureCategory | "";
  componentFilter: ReliabilityComponent | "";
  onCategoryFilterChange: (category: FailureCategory | "") => void;
  onComponentFilterChange: (component: ReliabilityComponent | "") => void;
  onPageChange: (nextOffset: number) => void;
}

const FAILURE_CATEGORIES: FailureCategory[] = [
  "TRANSIENT",
  "TIMEOUT",
  "RATE_LIMIT",
  "CIRCUIT_OPEN",
  "VALIDATION",
  "SECURITY",
  "CONFIGURATION",
  "APPROVAL",
  "CANCELLED",
  "DATABASE",
  "INTERNAL",
];

const COMPONENTS: ReliabilityComponent[] = [
  "WORKFLOW",
  "EXECUTION",
  "TOOL",
  "LLM",
  "GOVERNANCE",
  "API",
  "SYSTEM",
];

export function FailureAnalyticsPanel({
  items,
  total,
  limit,
  offset,
  loading,
  error,
  categoryFilter,
  componentFilter,
  onCategoryFilterChange,
  onComponentFilterChange,
  onPageChange,
}: FailureAnalyticsPanelProps) {
  const hasPrev = offset > 0;
  const hasNext = offset + limit < total;

  return (
    <section
      aria-label="Failure analytics"
      className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5 space-y-4"
    >
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-3">
        <div>
          <h3 className="text-base font-semibold text-white">Failure Analytics</h3>
          <p className="text-xs text-slate-400">
            Grouped, secret-redacted failure summaries across executions, workflows, and LLM calls.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <label className="sr-only" htmlFor="failure-category-select">
            Filter failures by category
          </label>
          <select
            id="failure-category-select"
            value={categoryFilter}
            onChange={(e) => onCategoryFilterChange(e.target.value as FailureCategory | "")}
            className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-indigo-500 focus:outline-none"
          >
            <option value="">All Categories</option>
            {FAILURE_CATEGORIES.map((cat) => (
              <option key={cat} value={cat}>
                {cat}
              </option>
            ))}
          </select>

          <label className="sr-only" htmlFor="failure-component-select">
            Filter failures by component
          </label>
          <select
            id="failure-component-select"
            value={componentFilter}
            onChange={(e) => onComponentFilterChange(e.target.value as ReliabilityComponent | "")}
            className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-indigo-500 focus:outline-none"
          >
            <option value="">All Components</option>
            {COMPONENTS.map((comp) => (
              <option key={comp} value={comp}>
                {comp}
              </option>
            ))}
          </select>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-2.5 text-xs text-rose-200"
        >
          {error}
        </div>
      )}

      {loading && items.length === 0 ? (
        <div className="h-32 rounded-xl border border-slate-800 bg-slate-950/60 animate-pulse" />
      ) : items.length === 0 ? (
        <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-6 text-center text-xs text-slate-400">
          No failure events matched the selected filters.
        </div>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-950/60">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-800 text-slate-400 bg-slate-900/60">
              <tr>
                <th className="px-4 py-3 font-medium">Category</th>
                <th className="px-4 py-3 font-medium">Component</th>
                <th className="px-4 py-3 font-medium">Operation</th>
                <th className="px-4 py-3 font-medium">Error Code</th>
                <th className="px-4 py-3 font-medium">Count</th>
                <th className="px-4 py-3 font-medium">Retries (Max / Avg)</th>
                <th className="px-4 py-3 font-medium">Latest Occurrence</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {items.map((item, idx) => (
                <tr
                  key={`${item.failure_category}-${item.component}-${item.operation}-${item.error_code}-${idx}`}
                  className="hover:bg-slate-900/40"
                >
                  <td className="px-4 py-3">
                    <FailureCategoryBadge category={item.failure_category} />
                  </td>
                  <td className="px-4 py-3 text-slate-200">{item.component}</td>
                  <td className="px-4 py-3 font-mono text-slate-200">
                    {sanitizeDisplayText(item.operation)}
                  </td>
                  <td className="px-4 py-3 font-mono text-rose-200">
                    {sanitizeDisplayText(item.error_code)}
                  </td>
                  <td className="px-4 py-3 font-semibold text-white">{item.occurrence_count}</td>
                  <td className="px-4 py-3 text-slate-300">
                    {item.max_retry_attempt} / {item.avg_retry_attempt.toFixed(1)}
                  </td>
                  <td className="px-4 py-3 text-slate-400">
                    {formatReliabilityTimestamp(item.latest_occurrence)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {total > limit && (
        <div className="flex items-center justify-between pt-1 text-xs text-slate-400">
          <span>
            Showing {offset + 1}–{Math.min(offset + limit, total)} of {total} grouped errors
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={!hasPrev || loading}
              onClick={() => onPageChange(Math.max(0, offset - limit))}
              className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1 text-slate-200 hover:bg-slate-800 disabled:opacity-40 cursor-pointer"
            >
              Previous
            </button>
            <button
              type="button"
              disabled={!hasNext || loading}
              onClick={() => onPageChange(offset + limit)}
              className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1 text-slate-200 hover:bg-slate-800 disabled:opacity-40 cursor-pointer"
            >
              Next
            </button>
          </div>
        </div>
      )}
    </section>
  );
}

import { useState } from "react";
import type {
  FailureAnalyticsItem,
  MetricsInterval,
  ReliabilityComponent,
  ReliabilityMetricsResponse,
  ReliabilityOverviewResponse,
} from "../../types/api";
import { FailureCategoryBadge } from "./reliabilityBadges";
import {
  aggregateFailuresByCategory,
  buildExecutionOutcomeBreakdown,
  buildLatencySummaryBars,
  formatDurationMs,
  formatPercentRate,
  formatShortBucketLabel,
} from "./reliabilityHelpers";

interface ReliabilityChartsPanelProps {
  overview: ReliabilityOverviewResponse | null;
  metrics: ReliabilityMetricsResponse | null;
  failures: FailureAnalyticsItem[];
  loading: boolean;
  metricsError: string | null;
  interval: MetricsInterval;
  componentFilter: ReliabilityComponent | "";
  onIntervalChange: (interval: MetricsInterval) => void;
  onComponentFilterChange: (component: ReliabilityComponent | "") => void;
}

const COMPONENTS: ReliabilityComponent[] = [
  "WORKFLOW",
  "EXECUTION",
  "TOOL",
  "LLM",
  "GOVERNANCE",
  "API",
  "SYSTEM",
];

export function ReliabilityChartsPanel({
  overview,
  metrics,
  failures,
  loading,
  metricsError,
  interval,
  componentFilter,
  onIntervalChange,
  onComponentFilterChange,
}: ReliabilityChartsPanelProps) {
  const [hoveredBucketIdx, setHoveredBucketIdx] = useState<number | null>(null);

  const outcome = buildExecutionOutcomeBreakdown(overview);
  const latencyBars = buildLatencySummaryBars(metrics);
  const categoryItems = aggregateFailuresByCategory(failures);
  const buckets = metrics?.buckets ?? [];
  const maxVolume = Math.max(...buckets.map((b) => b.total_requests), 1);
  const maxLatency = Math.max(...buckets.map((b) => b.average_duration_ms), 1);
  const activeBucket =
    hoveredBucketIdx !== null && buckets[hoveredBucketIdx] ? buckets[hoveredBucketIdx] : null;

  const latencyPathPoints =
    buckets.length > 0
      ? buckets
          .map((bucket, idx) => {
            const x =
              buckets.length === 1 ? 180 : 18 + (idx / (buckets.length - 1)) * 324;
            const y = 112 - (bucket.average_duration_ms / maxLatency) * 92;
            return `${x.toFixed(1)},${y.toFixed(1)}`;
          })
          .join(" ")
      : "";

  return (
    <section
      aria-label="Execution and telemetry analytics"
      className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5 space-y-5"
    >
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h3 className="text-base font-semibold text-white">
            Execution &amp; Latency Analytics
          </h3>
          <p className="text-xs text-slate-400">
            Live SQL-aggregated request throughput, latency percentiles, and failure distribution.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <label className="sr-only" htmlFor="metrics-component-select">
            Filter metrics by component
          </label>
          <select
            id="metrics-component-select"
            value={componentFilter}
            onChange={(e) =>
              onComponentFilterChange(e.target.value as ReliabilityComponent | "")
            }
            className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-indigo-500 focus:outline-none"
          >
            <option value="">All Components</option>
            {COMPONENTS.map((comp) => (
              <option key={comp} value={comp}>
                {comp}
              </option>
            ))}
          </select>

          <div
            className="inline-flex rounded-lg border border-slate-700 bg-slate-950 p-0.5"
            role="group"
            aria-label="Metrics time interval"
          >
            {(["hour", "day"] as const).map((opt) => (
              <button
                key={opt}
                type="button"
                onClick={() => onIntervalChange(opt)}
                className={`rounded-md px-2.5 py-1 text-xs font-medium capitalize transition-colors cursor-pointer ${
                  interval === opt
                    ? "bg-indigo-600 text-white"
                    : "text-slate-300 hover:text-white"
                }`}
              >
                {opt}
              </button>
            ))}
          </div>
        </div>
      </div>

      {metricsError && (
        <div
          role="alert"
          className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-2.5 text-xs text-rose-200"
        >
          {metricsError}
        </div>
      )}

      {loading && !metrics ? (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {Array.from({ length: 4 }).map((_, idx) => (
            <div
              key={idx}
              className="h-44 rounded-xl border border-slate-800 bg-slate-950/60 animate-pulse"
            />
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {/* 1. Execution Success vs Failure */}
          <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h4 className="text-sm font-medium text-white">Execution Outcome Distribution</h4>
              <span className="text-xs text-slate-400">
                {overview?.total_executions ?? 0} total
              </span>
            </div>

            {outcome.total === 0 ? (
              <p className="text-xs text-slate-400 py-6 text-center">
                No execution sessions recorded for this period.
              </p>
            ) : (
              <div className="space-y-3">
                <div
                  className="h-4 w-full overflow-hidden rounded-full bg-slate-800 flex"
                  role="img"
                  aria-label={`Succeeded ${outcome.succeededPct}%, Failed ${outcome.failedPct}%, Running ${outcome.runningPct}%, Stale ${outcome.stalePct}%`}
                >
                  {outcome.succeededPct > 0 && (
                    <div
                      style={{ width: `${outcome.succeededPct}%` }}
                      className="bg-emerald-500 transition-all"
                      title={`Succeeded: ${overview?.successful_executions ?? 0}`}
                    />
                  )}
                  {outcome.failedPct > 0 && (
                    <div
                      style={{ width: `${outcome.failedPct}%` }}
                      className="bg-rose-500 transition-all"
                      title={`Failed: ${overview?.failed_executions ?? 0}`}
                    />
                  )}
                  {outcome.runningPct > 0 && (
                    <div
                      style={{ width: `${outcome.runningPct}%` }}
                      className="bg-sky-500 transition-all"
                      title="Active Running"
                    />
                  )}
                  {outcome.stalePct > 0 && (
                    <div
                      style={{ width: `${outcome.stalePct}%` }}
                      className="bg-amber-500 transition-all"
                      title={`Stale: ${overview?.stale_executions ?? 0}`}
                    />
                  )}
                </div>

                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
                  <div className="rounded-lg border border-slate-800 bg-slate-900/70 px-2.5 py-2">
                    <span className="text-emerald-400 font-medium block">Succeeded</span>
                    <span className="text-white font-semibold">
                      {overview?.successful_executions ?? 0} ({outcome.succeededPct}%)
                    </span>
                  </div>
                  <div className="rounded-lg border border-slate-800 bg-slate-900/70 px-2.5 py-2">
                    <span className="text-rose-400 font-medium block">Failed</span>
                    <span className="text-white font-semibold">
                      {overview?.failed_executions ?? 0} ({outcome.failedPct}%)
                    </span>
                  </div>
                  <div className="rounded-lg border border-slate-800 bg-slate-900/70 px-2.5 py-2">
                    <span className="text-sky-400 font-medium block">Running</span>
                    <span className="text-white font-semibold">
                      {overview?.running_executions ?? 0}
                    </span>
                  </div>
                  <div className="rounded-lg border border-slate-800 bg-slate-900/70 px-2.5 py-2">
                    <span className="text-amber-400 font-medium block">Stale</span>
                    <span className="text-white font-semibold">
                      {overview?.stale_executions ?? 0} ({outcome.stalePct}%)
                    </span>
                  </div>
                </div>
              </div>
            )}
          </div>

          {/* 2. P50 / P95 / P99 Response Duration */}
          <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h4 className="text-sm font-medium text-white">
                P50, P95 &amp; P99 Response Duration
              </h4>
              <span className="text-xs text-slate-400">
                {metrics?.total_requests ?? 0} requests
              </span>
            </div>

            {!metrics || metrics.total_requests === 0 ? (
              <p className="text-xs text-slate-400 py-6 text-center">
                No telemetry latency samples in the selected window.
              </p>
            ) : (
              <div className="space-y-2.5">
                {latencyBars.map((bar) => {
                  const barTone =
                    bar.tone === "rose"
                      ? "bg-rose-500"
                      : bar.tone === "amber"
                        ? "bg-amber-500"
                        : bar.tone === "indigo"
                          ? "bg-indigo-500"
                          : "bg-sky-500";
                  return (
                    <div key={bar.label} className="space-y-1">
                      <div className="flex items-center justify-between text-xs">
                        <span className="text-slate-300">{bar.label}</span>
                        <span className="font-mono text-white font-medium">
                          {formatDurationMs(bar.valueMs)}
                        </span>
                      </div>
                      <div className="h-2 w-full rounded-full bg-slate-800 overflow-hidden">
                        <div
                          style={{ width: `${bar.widthPct}%` }}
                          className={`h-full rounded-full ${barTone} transition-all`}
                        />
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* 3. Execution Volume Over Time */}
          <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-4 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h4 className="text-sm font-medium text-white">
                Telemetry Volume Over Time
              </h4>
              <span className="text-xs text-slate-400">
                {activeBucket
                  ? `${formatShortBucketLabel(activeBucket.bucket_start, interval)}: ${activeBucket.success_count} ok / ${activeBucket.failure_count} fail`
                  : `${formatPercentRate(metrics?.success_rate ?? 0)} overall success`}
              </span>
            </div>

            {buckets.length === 0 ? (
              <p className="text-xs text-slate-400 py-8 text-center">
                No time-bucketed events recorded for this range.
              </p>
            ) : (
              <div className="w-full overflow-x-auto">
                <svg
                  viewBox="0 0 360 130"
                  className="w-full h-36"
                  role="img"
                  aria-label="Execution volume bar chart over time"
                >
                  <line x1="12" y1="112" x2="348" y2="112" stroke="#334155" strokeWidth="1" />
                  <line x1="12" y1="62" x2="348" y2="62" stroke="#1e293b" strokeDasharray="3 3" />
                  <line x1="12" y1="18" x2="348" y2="18" stroke="#1e293b" strokeDasharray="3 3" />
                  {buckets.map((bucket, idx) => {
                    const slotW = 330 / buckets.length;
                    const barW = Math.max(6, Math.min(28, slotW * 0.68));
                    const x = 15 + idx * slotW + (slotW - barW) / 2;
                    const totalH = (bucket.total_requests / maxVolume) * 90;
                    const failRatio =
                      bucket.total_requests > 0
                        ? bucket.failure_count / bucket.total_requests
                        : 0;
                    const failH = totalH * failRatio;
                    const okH = Math.max(0, totalH - failH);
                    const yTop = 112 - totalH;
                    return (
                      <g
                        key={bucket.bucket_start}
                        onMouseEnter={() => setHoveredBucketIdx(idx)}
                        onMouseLeave={() => setHoveredBucketIdx(null)}
                        className="cursor-pointer"
                      >
                        <rect
                          x={x}
                          y={yTop}
                          width={barW}
                          height={Math.max(2, okH)}
                          rx="2"
                          fill="#10b981"
                          opacity={hoveredBucketIdx === idx ? 1 : 0.85}
                        >
                          <title>
                            {`${formatShortBucketLabel(bucket.bucket_start, interval)}: ${bucket.total_requests} total (${bucket.success_count} succeeded, ${bucket.failure_count} failed)`}
                          </title>
                        </rect>
                        {failH > 0 && (
                          <rect
                            x={x}
                            y={112 - failH}
                            width={barW}
                            height={Math.max(2, failH)}
                            rx="2"
                            fill="#f43f5e"
                          />
                        )}
                      </g>
                    );
                  })}
                </svg>
                <div className="flex justify-between text-[11px] text-slate-400 px-2">
                  <span>{formatShortBucketLabel(buckets[0].bucket_start, interval)}</span>
                  <span>
                    {formatShortBucketLabel(buckets[buckets.length - 1].bucket_start, interval)}
                  </span>
                </div>
              </div>
            )}
          </div>

          {/* 4. Execution Latency Trend */}
          <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-4 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h4 className="text-sm font-medium text-white">Average Latency Trend</h4>
              <span className="text-xs text-slate-400">
                {activeBucket
                  ? `${formatShortBucketLabel(activeBucket.bucket_start, interval)}: ${formatDurationMs(activeBucket.average_duration_ms)}`
                  : `Peak bucket: ${formatDurationMs(maxLatency)}`}
              </span>
            </div>

            {buckets.length === 0 ? (
              <p className="text-xs text-slate-400 py-8 text-center">
                No latency trend data available for this period.
              </p>
            ) : (
              <div className="w-full">
                <svg
                  viewBox="0 0 360 130"
                  className="w-full h-36"
                  role="img"
                  aria-label="Average execution latency line chart"
                >
                  <line x1="12" y1="112" x2="348" y2="112" stroke="#334155" strokeWidth="1" />
                  <line x1="12" y1="62" x2="348" y2="62" stroke="#1e293b" strokeDasharray="3 3" />
                  <polyline
                    fill="none"
                    stroke="#818cf8"
                    strokeWidth="2.5"
                    strokeLinejoin="round"
                    strokeLinecap="round"
                    points={latencyPathPoints}
                  />
                  {buckets.map((bucket, idx) => {
                    const cx =
                      buckets.length === 1 ? 180 : 18 + (idx / (buckets.length - 1)) * 324;
                    const cy = 112 - (bucket.average_duration_ms / maxLatency) * 92;
                    return (
                      <circle
                        key={bucket.bucket_start}
                        cx={cx}
                        cy={cy}
                        r={hoveredBucketIdx === idx ? 5 : 3.5}
                        fill="#a5b4fc"
                        className="cursor-pointer"
                        onMouseEnter={() => setHoveredBucketIdx(idx)}
                        onMouseLeave={() => setHoveredBucketIdx(null)}
                      >
                        <title>
                          {`${formatShortBucketLabel(bucket.bucket_start, interval)}: ${formatDurationMs(bucket.average_duration_ms)} avg`}
                        </title>
                      </circle>
                    );
                  })}
                </svg>
                <div className="flex justify-between text-[11px] text-slate-400 px-2">
                  <span>0ms</span>
                  <span>{formatDurationMs(maxLatency)}</span>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* 5. Failure Distribution by Category */}
      <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-4 space-y-3">
        <div className="flex items-center justify-between">
          <h4 className="text-sm font-medium text-white">Failure Distribution by Category</h4>
          <span className="text-xs text-slate-400">
            {categoryItems.reduce((acc, item) => acc + item.count, 0)} recorded failure(s)
          </span>
        </div>

        {categoryItems.length === 0 ? (
          <p className="text-xs text-slate-400 py-3">
            No failures categorized in the current failure analytics view.
          </p>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
            {categoryItems.map((cat) => (
              <div
                key={cat.category}
                className="rounded-lg border border-slate-800 bg-slate-900/70 p-3 space-y-2"
              >
                <div className="flex items-center justify-between gap-2">
                  <FailureCategoryBadge category={cat.category} />
                  <span className="text-xs font-semibold text-white">
                    {cat.count} ({cat.sharePct}%)
                  </span>
                </div>
                <div className="h-1.5 w-full rounded-full bg-slate-800 overflow-hidden">
                  <div
                    style={{ width: `${Math.max(4, cat.sharePct)}%` }}
                    className="h-full rounded-full bg-rose-500"
                  />
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}

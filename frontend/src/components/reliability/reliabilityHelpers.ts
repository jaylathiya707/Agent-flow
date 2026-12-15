import type {
  FailureAnalyticsItem,
  FailureCategory,
  ReliabilityMetricsResponse,
  ReliabilityOverviewResponse,
} from "../../types/api";
import { sanitizeDisplayText, toIsoDateBoundary } from "../governance/governanceHelpers.ts";

export { sanitizeDisplayText, toIsoDateBoundary };

export function formatDurationMs(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "—";
  }
  const normalized = Math.max(0, Number(value));
  if (normalized >= 1000) {
    return `${(normalized / 1000).toFixed(2)}s`;
  }
  return `${Math.round(normalized)}ms`;
}

export function formatPercentRate(rate: number | null | undefined): string {
  if (rate === null || rate === undefined || Number.isNaN(rate)) {
    return "0.0%";
  }
  const clamped = Math.max(0, Math.min(100, Number(rate)));
  return `${clamped.toFixed(1)}%`;
}

export function formatReliabilityTimestamp(iso: string | null | undefined): string {
  if (!iso) {
    return "—";
  }
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) {
    return sanitizeDisplayText(iso);
  }
  return parsed.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatShortBucketLabel(iso: string, interval: "hour" | "day"): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) {
    return iso.slice(0, 10);
  }
  if (interval === "day") {
    return parsed.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  }
  return parsed.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}

export function validateDateRangeInputs(startDate: string, endDate: string): string | null {
  if (!startDate || !endDate) {
    return null;
  }
  const startMs = Date.parse(`${startDate}T00:00:00Z`);
  const endMs = Date.parse(`${endDate}T23:59:59Z`);
  if (Number.isNaN(startMs) || Number.isNaN(endMs)) {
    return "Please enter valid dates.";
  }
  if (startMs > endMs) {
    return "Start date must be on or before end date.";
  }
  const spanDays = (endMs - startMs) / (1000 * 60 * 60 * 24);
  if (spanDays > 90) {
    return "Selected date window cannot exceed 90 days.";
  }
  return null;
}

export interface ExecutionOutcomeBreakdown {
  total: number;
  succeededPct: number;
  failedPct: number;
  runningPct: number;
  stalePct: number;
}

export function buildExecutionOutcomeBreakdown(
  overview: ReliabilityOverviewResponse | null
): ExecutionOutcomeBreakdown {
  if (!overview || overview.total_executions <= 0) {
    return {
      total: 0,
      succeededPct: 0,
      failedPct: 0,
      runningPct: 0,
      stalePct: 0,
    };
  }
  const total = overview.total_executions;
  const activeNonStale = Math.max(0, overview.running_executions - overview.stale_executions);
  return {
    total,
    succeededPct: Math.round((overview.successful_executions / total) * 1000) / 10,
    failedPct: Math.round((overview.failed_executions / total) * 1000) / 10,
    runningPct: Math.round((activeNonStale / total) * 1000) / 10,
    stalePct: Math.round((overview.stale_executions / total) * 1000) / 10,
  };
}

export interface LatencyBarItem {
  label: string;
  valueMs: number;
  widthPct: number;
  tone: "indigo" | "sky" | "amber" | "rose";
}

export function buildLatencySummaryBars(
  metrics: ReliabilityMetricsResponse | null
): LatencyBarItem[] {
  if (!metrics) {
    return [];
  }
  const raw: Array<{ label: string; valueMs: number; tone: LatencyBarItem["tone"] }> = [
    { label: "Average", valueMs: metrics.average_duration_ms, tone: "sky" },
    { label: "P50 Median", valueMs: metrics.p50_duration_ms, tone: "indigo" },
    { label: "P95 Tail", valueMs: metrics.p95_duration_ms, tone: "amber" },
    { label: "P99 Peak", valueMs: metrics.p99_duration_ms, tone: "rose" },
  ];
  const peak = Math.max(...raw.map((item) => item.valueMs), 0);
  return raw.map((item) => ({
    ...item,
    widthPct: peak > 0 ? Math.max(4, Math.round((item.valueMs / peak) * 100)) : 0,
  }));
}

export interface CategoryDistributionItem {
  category: FailureCategory;
  count: number;
  sharePct: number;
}

export function aggregateFailuresByCategory(
  items: FailureAnalyticsItem[]
): CategoryDistributionItem[] {
  if (!items || items.length === 0) {
    return [];
  }
  const totals = new Map<FailureCategory, number>();
  let grandTotal = 0;
  for (const item of items) {
    const cnt = Math.max(0, Number(item.occurrence_count) || 0);
    totals.set(item.failure_category, (totals.get(item.failure_category) ?? 0) + cnt);
    grandTotal += cnt;
  }
  if (grandTotal <= 0) {
    return [];
  }
  return Array.from(totals.entries())
    .map(([category, count]) => ({
      category,
      count,
      sharePct: Math.round((count / grandTotal) * 1000) / 10,
    }))
    .sort((a, b) => b.count - a.count);
}

export function isAbortError(err: unknown): boolean {
  return Boolean(
    err && typeof err === "object" && (err as { name?: string }).name === "AbortError"
  );
}

export function formatEndpointFailure(label: string, err: unknown, fallback: string): string {
  const msg = err instanceof Error && err.message.trim() ? sanitizeDisplayText(err.message) : fallback;
  return `${label}: ${msg}`;
}

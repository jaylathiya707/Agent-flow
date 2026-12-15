import { useCallback, useEffect, useRef, useState } from "react";
import {
  acknowledgeReliabilityAlert,
  fetchCircuitBreakers,
  fetchReadinessStatus,
  fetchReliabilityAlerts,
  fetchReliabilityFailures,
  fetchReliabilityMetrics,
  fetchReliabilityOverview,
  fetchStaleExecutions,
  recoverStaleExecution,
  resetCircuitBreaker,
} from "../lib/api";
import type {
  CircuitBreakerStateItem,
  FailureAnalyticsItem,
  FailureCategory,
  MetricsInterval,
  ReadinessResponse,
  ReliabilityAlertItem,
  ReliabilityAlertSeverity,
  ReliabilityComponent,
  ReliabilityMetricsResponse,
  ReliabilityOverviewResponse,
  StaleExecutionItem,
} from "../types/api";
import { CircuitBreakersPanel } from "./reliability/CircuitBreakersPanel";
import { FailureAnalyticsPanel } from "./reliability/FailureAnalyticsPanel";
import { ReliabilityAlertsPanel } from "./reliability/ReliabilityAlertsPanel";
import { ReliabilityChartsPanel } from "./reliability/ReliabilityChartsPanel";
import { StaleExecutionsPanel } from "./reliability/StaleExecutionsPanel";
import { SystemReadinessPanel } from "./reliability/SystemReadinessPanel";
import {
  formatDurationMs,
  formatEndpointFailure,
  formatPercentRate,
  isAbortError,
  toIsoDateBoundary,
  validateDateRangeInputs,
} from "./reliability/reliabilityHelpers";

interface ReliabilityViewProps {
  onNotify: (type: "success" | "error", text: string) => void;
}

const FAILURES_LIMIT = 10;
const STALE_LIMIT = 10;
const ALERTS_LIMIT = 10;
const AUTO_REFRESH_MS = 30000;

export function ReliabilityView({ onNotify }: ReliabilityViewProps) {
  // Global filters & auto-refresh
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [autoRefresh, setAutoRefresh] = useState(false);

  // Overview & Readiness
  const [overview, setOverview] = useState<ReliabilityOverviewResponse | null>(null);
  const [overviewLoading, setOverviewLoading] = useState(true);
  const [overviewError, setOverviewError] = useState<string | null>(null);

  const [readiness, setReadiness] = useState<ReadinessResponse | null>(null);
  const [readinessLoading, setReadinessLoading] = useState(true);
  const [readinessError, setReadinessError] = useState<string | null>(null);

  // Metrics & Charts
  const [metrics, setMetrics] = useState<ReliabilityMetricsResponse | null>(null);
  const [metricsLoading, setMetricsLoading] = useState(true);
  const [metricsError, setMetricsError] = useState<string | null>(null);
  const [metricsInterval, setMetricsInterval] = useState<MetricsInterval>("hour");
  const [metricsComponent, setMetricsComponent] = useState<ReliabilityComponent | "">("");

  // Failure Analytics
  const [failures, setFailures] = useState<FailureAnalyticsItem[]>([]);
  const [failuresTotal, setFailuresTotal] = useState(0);
  const [failuresOffset, setFailuresOffset] = useState(0);
  const [failuresLoading, setFailuresLoading] = useState(true);
  const [failuresError, setFailuresError] = useState<string | null>(null);
  const [failureCategory, setFailureCategory] = useState<FailureCategory | "">("");
  const [failureComponent, setFailureComponent] = useState<ReliabilityComponent | "">("");

  // Circuit Breakers
  const [breakers, setBreakers] = useState<CircuitBreakerStateItem[]>([]);
  const [breakersLoading, setBreakersLoading] = useState(true);
  const [breakersError, setBreakersError] = useState<string | null>(null);
  const [resettingKey, setResettingKey] = useState<string | null>(null);

  // Stale Executions
  const [staleItems, setStaleItems] = useState<StaleExecutionItem[]>([]);
  const [staleTotal, setStaleTotal] = useState(0);
  const [staleOffset, setStaleOffset] = useState(0);
  const [staleLoading, setStaleLoading] = useState(true);
  const [staleError, setStaleError] = useState<string | null>(null);
  const [recoveringId, setRecoveringId] = useState<string | null>(null);

  // Alerts
  const [alerts, setAlerts] = useState<ReliabilityAlertItem[]>([]);
  const [alertsTotal, setAlertsTotal] = useState(0);
  const [unacknowledgedCount, setUnacknowledgedCount] = useState(0);
  const [alertsOffset, setAlertsOffset] = useState(0);
  const [alertsLoading, setAlertsLoading] = useState(true);
  const [alertsError, setAlertsError] = useState<string | null>(null);
  const [alertSeverity, setAlertSeverity] = useState<ReliabilityAlertSeverity | "">("");
  const [alertAckFilter, setAlertAckFilter] = useState<"" | "unacknowledged" | "acknowledged">("");
  const [acknowledgingId, setAcknowledgingId] = useState<string | null>(null);

  // Sequence guards to ignore stale overlapping async responses
  const overviewSeqRef = useRef(0);
  const metricsSeqRef = useRef(0);
  const failuresSeqRef = useRef(0);
  const breakersSeqRef = useRef(0);
  const staleSeqRef = useRef(0);
  const alertsSeqRef = useRef(0);
  const readinessSeqRef = useRef(0);

  const dateValidationError = validateDateRangeInputs(startDate, endDate);
  const isoStart = dateValidationError ? undefined : toIsoDateBoundary(startDate, false);
  const isoEnd = dateValidationError ? undefined : toIsoDateBoundary(endDate, true);

  const loadOverview = useCallback(
    async (signal?: AbortSignal) => {
      const seq = ++overviewSeqRef.current;
      setOverviewLoading(true);
      setOverviewError(null);
      try {
        const data = await fetchReliabilityOverview(
          { start_date: isoStart, end_date: isoEnd },
          signal
        );
        if (seq === overviewSeqRef.current) {
          setOverview(data);
        }
      } catch (err) {
        if (!isAbortError(err) && seq === overviewSeqRef.current) {
          setOverviewError(
            formatEndpointFailure("GET /api/reliability/overview", err, "Failed to load overview.")
          );
        }
      } finally {
        if (seq === overviewSeqRef.current) {
          setOverviewLoading(false);
        }
      }
    },
    [isoStart, isoEnd]
  );

  const loadReadiness = useCallback(async (signal?: AbortSignal) => {
    const seq = ++readinessSeqRef.current;
    setReadinessLoading(true);
    setReadinessError(null);
    try {
      const data = await fetchReadinessStatus(signal);
      if (seq === readinessSeqRef.current) {
        setReadiness(data);
      }
    } catch (err) {
      if (!isAbortError(err) && seq === readinessSeqRef.current) {
        setReadinessError(
          formatEndpointFailure("GET /api/health/readiness", err, "Failed to load readiness.")
        );
      }
    } finally {
      if (seq === readinessSeqRef.current) {
        setReadinessLoading(false);
      }
    }
  }, []);

  const loadMetrics = useCallback(
    async (signal?: AbortSignal) => {
      const seq = ++metricsSeqRef.current;
      setMetricsLoading(true);
      setMetricsError(null);
      try {
        const data = await fetchReliabilityMetrics(
          {
            start_date: isoStart,
            end_date: isoEnd,
            component: metricsComponent || undefined,
            interval: metricsInterval,
          },
          signal
        );
        if (seq === metricsSeqRef.current) {
          setMetrics(data);
        }
      } catch (err) {
        if (!isAbortError(err) && seq === metricsSeqRef.current) {
          setMetricsError(
            formatEndpointFailure("GET /api/reliability/metrics", err, "Failed to load metrics.")
          );
        }
      } finally {
        if (seq === metricsSeqRef.current) {
          setMetricsLoading(false);
        }
      }
    },
    [isoStart, isoEnd, metricsComponent, metricsInterval]
  );

  const loadFailures = useCallback(
    async (signal?: AbortSignal) => {
      const seq = ++failuresSeqRef.current;
      setFailuresLoading(true);
      setFailuresError(null);
      try {
        const data = await fetchReliabilityFailures(
          {
            failure_category: failureCategory || undefined,
            component: failureComponent || undefined,
            start_date: isoStart,
            end_date: isoEnd,
            limit: FAILURES_LIMIT,
            offset: failuresOffset,
          },
          signal
        );
        if (seq === failuresSeqRef.current) {
          setFailures(data.items);
          setFailuresTotal(data.total);
        }
      } catch (err) {
        if (!isAbortError(err) && seq === failuresSeqRef.current) {
          setFailuresError(
            formatEndpointFailure("GET /api/reliability/failures", err, "Failed to load failures.")
          );
        }
      } finally {
        if (seq === failuresSeqRef.current) {
          setFailuresLoading(false);
        }
      }
    },
    [failureCategory, failureComponent, isoStart, isoEnd, failuresOffset]
  );

  const loadBreakers = useCallback(async (signal?: AbortSignal) => {
    const seq = ++breakersSeqRef.current;
    setBreakersLoading(true);
    setBreakersError(null);
    try {
      const data = await fetchCircuitBreakers(signal);
      if (seq === breakersSeqRef.current) {
        setBreakers(data.items);
      }
    } catch (err) {
      if (!isAbortError(err) && seq === breakersSeqRef.current) {
        setBreakersError(
          formatEndpointFailure(
            "GET /api/reliability/circuit-breakers",
            err,
            "Failed to load circuit breakers."
          )
        );
      }
    } finally {
      if (seq === breakersSeqRef.current) {
        setBreakersLoading(false);
      }
    }
  }, []);

  const loadStale = useCallback(
    async (signal?: AbortSignal) => {
      const seq = ++staleSeqRef.current;
      setStaleLoading(true);
      setStaleError(null);
      try {
        const data = await fetchStaleExecutions(
          { limit: STALE_LIMIT, offset: staleOffset },
          signal
        );
        if (seq === staleSeqRef.current) {
          setStaleItems(data.items);
          setStaleTotal(data.total);
        }
      } catch (err) {
        if (!isAbortError(err) && seq === staleSeqRef.current) {
          setStaleError(
            formatEndpointFailure(
              "GET /api/reliability/stale-executions",
              err,
              "Failed to load stale executions."
            )
          );
        }
      } finally {
        if (seq === staleSeqRef.current) {
          setStaleLoading(false);
        }
      }
    },
    [staleOffset]
  );

  const loadAlerts = useCallback(
    async (signal?: AbortSignal) => {
      const seq = ++alertsSeqRef.current;
      setAlertsLoading(true);
      setAlertsError(null);
      try {
        const isAck =
          alertAckFilter === "acknowledged"
            ? true
            : alertAckFilter === "unacknowledged"
              ? false
              : undefined;
        const data = await fetchReliabilityAlerts(
          {
            severity: alertSeverity || undefined,
            is_acknowledged: isAck,
            limit: ALERTS_LIMIT,
            offset: alertsOffset,
          },
          signal
        );
        if (seq === alertsSeqRef.current) {
          setAlerts(data.items);
          setAlertsTotal(data.total);
          setUnacknowledgedCount(data.unacknowledged_count);
        }
      } catch (err) {
        if (!isAbortError(err) && seq === alertsSeqRef.current) {
          setAlertsError(
            formatEndpointFailure("GET /api/reliability/alerts", err, "Failed to load alerts.")
          );
        }
      } finally {
        if (seq === alertsSeqRef.current) {
          setAlertsLoading(false);
        }
      }
    },
    [alertSeverity, alertAckFilter, alertsOffset]
  );

  const refreshAll = useCallback(
    async (signal?: AbortSignal) => {
      await Promise.allSettled([
        loadOverview(signal),
        loadMetrics(signal),
        loadFailures(signal),
        loadBreakers(signal),
        loadStale(signal),
        loadAlerts(signal),
        loadReadiness(signal),
      ]);
    },
    [loadOverview, loadMetrics, loadFailures, loadBreakers, loadStale, loadAlerts, loadReadiness]
  );

  // Scoped effects so changing one panel's filter doesn't re-fetch unrelated endpoints unnecessarily
  useEffect(() => {
    if (dateValidationError) {
      return;
    }
    const controller = new AbortController();
    void loadOverview(controller.signal);
    return () => controller.abort();
  }, [loadOverview, dateValidationError]);

  useEffect(() => {
    if (dateValidationError) {
      return;
    }
    const controller = new AbortController();
    void loadMetrics(controller.signal);
    return () => controller.abort();
  }, [loadMetrics, dateValidationError]);

  useEffect(() => {
    if (dateValidationError) {
      return;
    }
    const controller = new AbortController();
    void loadFailures(controller.signal);
    return () => controller.abort();
  }, [loadFailures, dateValidationError]);

  useEffect(() => {
    const controller = new AbortController();
    void loadBreakers(controller.signal);
    void loadReadiness(controller.signal);
    return () => controller.abort();
  }, [loadBreakers, loadReadiness]);

  useEffect(() => {
    const controller = new AbortController();
    void loadStale(controller.signal);
    return () => controller.abort();
  }, [loadStale]);

  useEffect(() => {
    const controller = new AbortController();
    void loadAlerts(controller.signal);
    return () => controller.abort();
  }, [loadAlerts]);

  useEffect(() => {
    if (!autoRefresh) {
      return;
    }
    const controller = new AbortController();
    const timer = window.setInterval(() => {
      if (typeof document !== "undefined" && document.hidden) {
        return;
      }
      void refreshAll(controller.signal);
    }, AUTO_REFRESH_MS);
    return () => {
      window.clearInterval(timer);
      controller.abort();
    };
  }, [autoRefresh, refreshAll]);

  const handleResetBreaker = async (serviceKey: string) => {
    setResettingKey(serviceKey);
    try {
      const res = await resetCircuitBreaker(serviceKey, {
        reason: "Manual operator reset from Reliability Dashboard.",
      });
      onNotify("success", res.message);
      await Promise.allSettled([loadBreakers(), loadOverview(), loadReadiness()]);
    } catch (err) {
      onNotify(
        "error",
        err instanceof Error ? err.message : "Failed to reset circuit breaker."
      );
    } finally {
      setResettingKey(null);
    }
  };

  const handleRecoverExecution = async (executionId: string, resume: boolean) => {
    setRecoveringId(executionId);
    try {
      const res = await recoverStaleExecution(executionId, { resume });
      onNotify(res.recovered ? "success" : "error", res.message);
      await Promise.allSettled([loadStale(), loadOverview(), loadAlerts(), loadReadiness()]);
    } catch (err) {
      onNotify(
        "error",
        err instanceof Error ? err.message : "Failed to recover stale execution."
      );
    } finally {
      setRecoveringId(null);
    }
  };

  const handleAcknowledgeAlert = async (alertId: string) => {
    setAcknowledgingId(alertId);
    try {
      const res = await acknowledgeReliabilityAlert(alertId);
      onNotify("success", res.message);
      await Promise.allSettled([loadAlerts(), loadOverview()]);
    } catch (err) {
      onNotify(
        "error",
        err instanceof Error ? err.message : "Failed to acknowledge alert."
      );
    } finally {
      setAcknowledgingId(null);
    }
  };

  const kpiCards = [
    {
      label: "Total Executions",
      value: overview ? String(overview.total_executions) : "—",
      tone: "text-white",
    },
    {
      label: "Successful Executions",
      value: overview ? String(overview.successful_executions) : "—",
      tone: "text-emerald-300",
    },
    {
      label: "Failed Executions",
      value: overview ? String(overview.failed_executions) : "—",
      tone: "text-rose-300",
    },
    {
      label: "Running Executions",
      value: overview ? String(overview.running_executions) : "—",
      tone: "text-sky-300",
    },
    {
      label: "Stale Executions",
      value: overview ? String(overview.stale_executions) : "—",
      tone: overview && overview.stale_executions > 0 ? "text-amber-300" : "text-slate-200",
    },
    {
      label: "Success Rate",
      value: overview ? formatPercentRate(overview.success_rate) : "—",
      tone: "text-emerald-300",
    },
    {
      label: "Avg Execution Duration",
      value: overview ? formatDurationMs(overview.avg_execution_duration_ms) : "—",
      tone: "text-indigo-300",
    },
    {
      label: "Open Circuit Breakers",
      value: overview ? String(overview.open_circuit_breakers) : "—",
      tone: overview && overview.open_circuit_breakers > 0 ? "text-rose-300" : "text-emerald-300",
    },
    {
      label: "Unacknowledged Alerts",
      value: overview ? String(overview.unacknowledged_alerts) : "—",
      tone: overview && overview.unacknowledged_alerts > 0 ? "text-amber-300" : "text-slate-200",
    },
  ];

  return (
    <div className="space-y-6">
      {/* Page Header & Date Controls */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-6 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
        <div>
          <h2 className="text-xl font-semibold text-white">
            Reliability &amp; Monitoring Dashboard
          </h2>
          <p className="text-sm text-slate-400 mt-1">
            Monitor execution telemetry, circuit-breaker states, stale lease recovery, and system
            readiness from live backend APIs.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <div className="flex items-center gap-1.5">
            <label htmlFor="rel-start-date" className="text-xs text-slate-400">
              From
            </label>
            <input
              id="rel-start-date"
              type="date"
              value={startDate}
              onChange={(e) => {
                setStartDate(e.target.value);
                setFailuresOffset(0);
              }}
              className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-indigo-500 focus:outline-none"
            />
          </div>
          <div className="flex items-center gap-1.5">
            <label htmlFor="rel-end-date" className="text-xs text-slate-400">
              To
            </label>
            <input
              id="rel-end-date"
              type="date"
              value={endDate}
              onChange={(e) => {
                setEndDate(e.target.value);
                setFailuresOffset(0);
              }}
              className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-indigo-500 focus:outline-none"
            />
          </div>
          {(startDate || endDate) && (
            <button
              type="button"
              onClick={() => {
                setStartDate("");
                setEndDate("");
                setFailuresOffset(0);
              }}
              className="rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs text-slate-300 hover:bg-slate-700 cursor-pointer"
            >
              Clear Dates
            </button>
          )}
          <label className="inline-flex items-center gap-1.5 rounded-lg border border-slate-800 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={autoRefresh}
              onChange={(e) => setAutoRefresh(e.target.checked)}
              className="rounded border-slate-600 bg-slate-900 text-indigo-500 focus:ring-indigo-500"
            />
            <span>Auto-refresh (30s)</span>
          </label>
          <button
            type="button"
            onClick={() => void refreshAll()}
            className="rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 cursor-pointer"
          >
            Refresh All
          </button>
        </div>
      </div>

      {dateValidationError && (
        <div
          role="alert"
          className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-xs text-amber-200"
        >
          {dateValidationError}
        </div>
      )}

      {overviewError && (
        <div
          role="alert"
          className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-xs text-rose-200 flex items-center justify-between gap-4"
        >
          <span>{overviewError}</span>
          <button
            type="button"
            onClick={() => void loadOverview()}
            className="rounded-md border border-rose-400/40 px-2.5 py-1 text-xs font-medium hover:bg-rose-500/20 cursor-pointer"
          >
            Retry
          </button>
        </div>
      )}

      {/* KPI Overview Grid */}
      <section aria-label="Reliability KPIs">
        {overviewLoading && !overview ? (
          <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-5 gap-3">
            {Array.from({ length: 9 }).map((_, idx) => (
              <div
                key={idx}
                className="h-24 rounded-xl border border-slate-800 bg-slate-900/70 animate-pulse"
              />
            ))}
          </div>
        ) : (
          <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-5 gap-3">
            {kpiCards.map((card) => (
              <div
                key={card.label}
                className="rounded-xl border border-slate-800 bg-slate-900/70 p-4 hover:border-slate-700 transition-colors"
              >
                <p className="text-xs text-slate-400">{card.label}</p>
                <p className={`text-2xl font-semibold mt-1.5 ${card.tone}`}>{card.value}</p>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Execution & Latency Charts */}
      <ReliabilityChartsPanel
        overview={overview}
        metrics={metrics}
        failures={failures}
        loading={metricsLoading || overviewLoading}
        metricsError={metricsError}
        interval={metricsInterval}
        componentFilter={metricsComponent}
        onIntervalChange={setMetricsInterval}
        onComponentFilterChange={setMetricsComponent}
      />

      {/* System Readiness */}
      <SystemReadinessPanel
        readiness={readiness}
        loading={readinessLoading}
        error={readinessError}
        onRefresh={() => void loadReadiness()}
      />

      {/* Circuit Breakers */}
      <CircuitBreakersPanel
        breakers={breakers}
        loading={breakersLoading}
        error={breakersError}
        resettingKey={resettingKey}
        onResetBreaker={handleResetBreaker}
      />

      {/* Stale Executions */}
      <StaleExecutionsPanel
        items={staleItems}
        total={staleTotal}
        limit={STALE_LIMIT}
        offset={staleOffset}
        loading={staleLoading}
        error={staleError}
        recoveringId={recoveringId}
        onPageChange={setStaleOffset}
        onRecover={handleRecoverExecution}
      />

      {/* Failure Analytics & Alerts */}
      <FailureAnalyticsPanel
        items={failures}
        total={failuresTotal}
        limit={FAILURES_LIMIT}
        offset={failuresOffset}
        loading={failuresLoading}
        error={failuresError}
        categoryFilter={failureCategory}
        componentFilter={failureComponent}
        onCategoryFilterChange={(val) => {
          setFailureCategory(val);
          setFailuresOffset(0);
        }}
        onComponentFilterChange={(val) => {
          setFailureComponent(val);
          setFailuresOffset(0);
        }}
        onPageChange={setFailuresOffset}
      />

      <ReliabilityAlertsPanel
        items={alerts}
        total={alertsTotal}
        unacknowledgedCount={unacknowledgedCount}
        limit={ALERTS_LIMIT}
        offset={alertsOffset}
        loading={alertsLoading}
        error={alertsError}
        severityFilter={alertSeverity}
        ackFilter={alertAckFilter}
        acknowledgingId={acknowledgingId}
        onSeverityFilterChange={(val) => {
          setAlertSeverity(val);
          setAlertsOffset(0);
        }}
        onAckFilterChange={(val) => {
          setAlertAckFilter(val);
          setAlertsOffset(0);
        }}
        onPageChange={setAlertsOffset}
        onAcknowledge={handleAcknowledgeAlert}
      />
    </div>
  );
}

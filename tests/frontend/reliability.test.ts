import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import {
  acknowledgeReliabilityAlert,
  clearAccessToken,
  fetchCircuitBreakers,
  fetchReadinessStatus,
  fetchReliabilityAlerts,
  fetchReliabilityFailures,
  fetchReliabilityMetrics,
  fetchReliabilityOverview,
  fetchStaleExecutions,
  recoverStaleExecution,
  resetCircuitBreaker,
  setAccessToken,
} from "../../frontend/src/lib/api.ts";
import {
  aggregateFailuresByCategory,
  buildExecutionOutcomeBreakdown,
  buildLatencySummaryBars,
  formatDurationMs,
  formatEndpointFailure,
  formatPercentRate,
  formatReliabilityTimestamp,
  isAbortError,
  sanitizeDisplayText,
  validateDateRangeInputs,
} from "../../frontend/src/components/reliability/reliabilityHelpers.ts";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, "..", "..");

function makeJsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

test("reliabilityHelpers handle zero values, durations, date validation, and category aggregation", () => {
  assert.equal(formatDurationMs(null), "—");
  assert.equal(formatDurationMs(420), "420ms");
  assert.equal(formatDurationMs(1750), "1.75s");
  assert.equal(formatPercentRate(0), "0.0%");
  assert.equal(formatPercentRate(87.45), "87.5%");
  assert.equal(formatReliabilityTimestamp(null), "—");

  assert.equal(validateDateRangeInputs("2026-12-10", "2026-12-09"), "Start date must be on or before end date.");
  assert.equal(validateDateRangeInputs("2026-01-01", "2026-12-31"), "Selected date window cannot exceed 90 days.");
  assert.equal(validateDateRangeInputs("2026-12-01", "2026-12-15"), null);

  // Zero-execution division safety
  const zeroOutcome = buildExecutionOutcomeBreakdown({
    start_date: null,
    end_date: null,
    total_executions: 0,
    successful_executions: 0,
    failed_executions: 0,
    running_executions: 0,
    stale_executions: 0,
    success_rate: 0,
    avg_execution_duration_ms: 0,
    total_reliability_events: 0,
    open_circuit_breakers: 0,
    unacknowledged_alerts: 0,
    recent_failure_count: 0,
    generated_at: "2026-12-15T00:00:00Z",
  });
  assert.deepEqual(zeroOutcome, {
    total: 0,
    succeededPct: 0,
    failedPct: 0,
    runningPct: 0,
    stalePct: 0,
  });

  const nonZeroOutcome = buildExecutionOutcomeBreakdown({
    start_date: null,
    end_date: null,
    total_executions: 10,
    successful_executions: 6,
    failed_executions: 2,
    running_executions: 2,
    stale_executions: 1,
    success_rate: 75,
    avg_execution_duration_ms: 210,
    total_reliability_events: 15,
    open_circuit_breakers: 1,
    unacknowledged_alerts: 2,
    recent_failure_count: 2,
    generated_at: "2026-12-15T00:00:00Z",
  });
  assert.equal(nonZeroOutcome.succeededPct, 60);
  assert.equal(nonZeroOutcome.failedPct, 20);
  assert.equal(nonZeroOutcome.runningPct, 10);
  assert.equal(nonZeroOutcome.stalePct, 10);

  const latencyBars = buildLatencySummaryBars({
    start_date: "2026-12-08T00:00:00Z",
    end_date: "2026-12-15T00:00:00Z",
    interval: "hour",
    component: null,
    operation: null,
    status: null,
    total_requests: 10,
    success_count: 8,
    failure_count: 2,
    success_rate: 80,
    average_duration_ms: 55,
    p50_duration_ms: 50,
    p95_duration_ms: 95,
    p99_duration_ms: 100,
    buckets: [],
  });
  assert.equal(latencyBars.length, 4);
  assert.equal(latencyBars[3].widthPct, 100);

  const cats = aggregateFailuresByCategory([
    {
      failure_category: "TIMEOUT",
      component: "LLM",
      operation: "llm_call:openai",
      error_code: "LLM_TIMEOUT",
      occurrence_count: 3,
      latest_occurrence: "2026-12-15T10:00:00Z",
      related_entity_id: null,
      max_retry_attempt: 2,
      avg_retry_attempt: 1.0,
    },
    {
      failure_category: "SECURITY",
      component: "EXECUTION",
      operation: "execute_session",
      error_code: "AUTH_ERROR",
      occurrence_count: 1,
      latest_occurrence: "2026-12-15T09:00:00Z",
      related_entity_id: null,
      max_retry_attempt: 0,
      avg_retry_attempt: 0,
    },
  ]);
  assert.equal(cats[0].category, "TIMEOUT");
  assert.equal(cats[0].sharePct, 75);
  assert.equal(cats[1].sharePct, 25);

  assert.equal(isAbortError({ name: "AbortError" }), true);
  assert.equal(
    formatEndpointFailure("GET /api/reliability/overview", new Error("AES256GCM:v1:abc"), "fallback"),
    "GET /api/reliability/overview: [REDACTED]"
  );
  assert.equal(sanitizeDisplayText("bad AES256GCM:v1:secret123"), "bad [REDACTED]");
});

test("reliability API client handles responses, filters, errors, 403 unauthorized reset, and 503 readiness", async () => {
  const originalFetch = globalThis.fetch;
  const recordedCalls: Array<{ url: string; method: string; body?: string }> = [];
  setAccessToken("in-memory-jwt-test");

  try {
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      recordedCalls.push({
        url,
        method,
        body: typeof init?.body === "string" ? init.body : undefined,
      });

      if (url.startsWith("/api/reliability/overview")) {
        return makeJsonResponse(200, { total_executions: 4, success_rate: 75 });
      }
      if (url.startsWith("/api/reliability/metrics")) {
        return makeJsonResponse(200, { total_requests: 10, p99_duration_ms: 99.1, buckets: [] });
      }
      if (url.startsWith("/api/reliability/failures")) {
        return makeJsonResponse(200, { items: [], total: 0, limit: 10, offset: 0 });
      }
      if (url === "/api/reliability/circuit-breakers") {
        return makeJsonResponse(200, { items: [{ service_key: "llm:openai", state: "OPEN" }], total: 1 });
      }
      if (url.includes("/circuit-breakers/llm%3Aopenai/reset")) {
        return makeJsonResponse(403, {
          detail: "Only authorized reliability administrators can reset system circuit breakers.",
        });
      }
      if (url.includes("/circuit-breakers/user%3A1%3Atool/reset")) {
        return makeJsonResponse(200, {
          circuit_breaker: { service_key: "user:1:tool", state: "CLOSED" },
          previous_state: "OPEN",
          message: "Reset OK",
        });
      }
      if (url.startsWith("/api/reliability/stale-executions/") && url.endsWith("/recover")) {
        return makeJsonResponse(200, {
          execution_id: "exec-1",
          recovered_status: "SUCCEEDED",
          recovered: true,
          message: "Recovered cleanly",
        });
      }
      if (url.startsWith("/api/reliability/stale-executions")) {
        return makeJsonResponse(200, { items: [], total: 0, limit: 10, offset: 0 });
      }
      if (url.startsWith("/api/reliability/alerts/") && url.endsWith("/acknowledge")) {
        return makeJsonResponse(200, {
          alert: { id: "alert-1", is_acknowledged: true },
          acknowledged: true,
          message: "Acknowledged",
        });
      }
      if (url.startsWith("/api/reliability/alerts")) {
        return makeJsonResponse(200, { items: [], total: 0, unacknowledged_count: 0, limit: 10, offset: 0 });
      }
      if (url === "/api/health/readiness") {
        return makeJsonResponse(503, {
          status: "not_ready",
          ready: false,
          timestamp: "2026-12-15T00:00:00Z",
          checks: [{ name: "database", status: "error", detail: "DB offline", latency_ms: null, metadata: {} }],
        });
      }
      return makeJsonResponse(500, { detail: "Unexpected URL" });
    }) as typeof fetch;

    const ov = await fetchReliabilityOverview({ start_date: "2026-12-01T00:00:00Z" });
    assert.equal(ov.total_executions, 4);

    const met = await fetchReliabilityMetrics({ component: "LLM", interval: "day" });
    assert.equal(met.p99_duration_ms, 99.1);

    await fetchReliabilityFailures({ failure_category: "TIMEOUT", limit: 10, offset: 20 });
    const breakers = await fetchCircuitBreakers();
    assert.equal(breakers.total, 1);

    // Unauthorized 403 reset must throw clear error
    await assert.rejects(
      () => resetCircuitBreaker("llm:openai", { reason: "test" }),
      /Only authorized reliability administrators/
    );

    // Authorized user-scoped reset succeeds
    const resetRes = await resetCircuitBreaker("user:1:tool");
    assert.equal(resetRes.circuit_breaker.state, "CLOSED");

    await fetchStaleExecutions({ limit: 10, offset: 0 });
    const recRes = await recoverStaleExecution("exec-1", { resume: true });
    assert.equal(recRes.recovered, true);

    await fetchReliabilityAlerts({ severity: "CRITICAL", is_acknowledged: false });
    const ackRes = await acknowledgeReliabilityAlert("alert-1");
    assert.equal(ackRes.acknowledged, true);

    // Readiness preserves structured 503 payload cleanly
    const readiness503 = await fetchReadinessStatus();
    assert.equal(readiness503.ready, false);
    assert.equal(readiness503.status, "not_ready");

    assert.ok(recordedCalls.some((c) => c.url.includes("component=LLM") && c.url.includes("interval=day")));
    assert.ok(recordedCalls.some((c) => c.url.includes("failure_category=TIMEOUT") && c.url.includes("offset=20")));
    assert.ok(recordedCalls.some((c) => c.url.includes("is_acknowledged=false")));
  } finally {
    clearAccessToken();
    globalThis.fetch = originalFetch;
  }
});

test("reliability dashboard components enforce security, navigation, confirmations, and responsive layouts", () => {
  const files = [
    "frontend/src/components/ReliabilityView.tsx",
    "frontend/src/components/reliability/ReliabilityChartsPanel.tsx",
    "frontend/src/components/reliability/CircuitBreakersPanel.tsx",
    "frontend/src/components/reliability/StaleExecutionsPanel.tsx",
    "frontend/src/components/reliability/FailureAnalyticsPanel.tsx",
    "frontend/src/components/reliability/ReliabilityAlertsPanel.tsx",
    "frontend/src/components/reliability/SystemReadinessPanel.tsx",
    "frontend/src/components/reliability/reliabilityHelpers.ts",
    "frontend/src/components/reliability/reliabilityBadges.tsx",
  ];

  for (const relPath of files) {
    const content = fs.readFileSync(path.join(repoRoot, relPath), "utf8");
    assert.equal(
      content.includes("localStorage.setItem") || content.includes("sessionStorage.setItem"),
      false,
      `${relPath} must never persist credentials or secrets in web storage`
    );
  }

  const viewSrc = fs.readFileSync(
    path.join(repoRoot, "frontend/src/components/ReliabilityView.tsx"),
    "utf8"
  );
  assert.equal(viewSrc.includes("AbortController"), true);
  assert.equal(viewSrc.includes("Promise.allSettled"), true);
  assert.equal(viewSrc.includes("GET /api/reliability/overview"), true);
  assert.equal(viewSrc.includes("GET /api/reliability/metrics"), true);
  assert.equal(viewSrc.includes("GET /api/reliability/failures"), true);
  assert.equal(viewSrc.includes("GET /api/reliability/circuit-breakers"), true);
  assert.equal(viewSrc.includes("GET /api/reliability/stale-executions"), true);
  assert.equal(viewSrc.includes("GET /api/reliability/alerts"), true);
  assert.equal(viewSrc.includes("GET /api/health/readiness"), true);

  const cbSrc = fs.readFileSync(
    path.join(repoRoot, "frontend/src/components/reliability/CircuitBreakersPanel.tsx"),
    "utf8"
  );
  assert.equal(cbSrc.includes("ConfirmDialog"), true);
  assert.equal(cbSrc.includes("resettingKey !== null"), true);

  const staleSrc = fs.readFileSync(
    path.join(repoRoot, "frontend/src/components/reliability/StaleExecutionsPanel.tsx"),
    "utf8"
  );
  assert.equal(staleSrc.includes("ConfirmDialog"), true);
  assert.equal(staleSrc.includes("item.recovery_eligible"), true);
  assert.equal(staleSrc.includes("Manual Review Required"), true);

  const appSrc = fs.readFileSync(path.join(repoRoot, "frontend/src/App.tsx"), "utf8");
  assert.equal(appSrc.includes('{ id: "reliability", label: "Reliability" }'), true);
  assert.equal(appSrc.includes('{ id: "governance", label: "Governance" }'), true);
  assert.equal(appSrc.includes("resolveTabFromLocation"), true);
  assert.equal(appSrc.includes("<ReliabilityView"), true);
});

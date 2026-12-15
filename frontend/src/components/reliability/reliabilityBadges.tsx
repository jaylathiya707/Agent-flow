import type {
  CircuitBreakerStatus,
  FailureCategory,
  ReliabilityAlertSeverity,
} from "../../types/api";

export function CircuitStateBadge({ state }: { state: CircuitBreakerStatus }) {
  const cls: Record<CircuitBreakerStatus, string> = {
    CLOSED: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
    HALF_OPEN: "bg-amber-500/15 text-amber-300 border-amber-500/30",
    OPEN: "bg-rose-500/20 text-rose-200 border-rose-500/40 font-semibold",
  };
  const dot: Record<CircuitBreakerStatus, string> = {
    CLOSED: "bg-emerald-400",
    HALF_OPEN: "bg-amber-400",
    OPEN: "bg-rose-400",
  };
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${cls[state]}`}
    >
      <span className={`h-1.5 w-1.5 rounded-full ${dot[state]}`} />
      {state}
    </span>
  );
}

export function AlertSeverityBadge({ severity }: { severity: ReliabilityAlertSeverity }) {
  const cls: Record<ReliabilityAlertSeverity, string> = {
    INFO: "bg-sky-500/15 text-sky-300 border-sky-500/30",
    WARNING: "bg-amber-500/15 text-amber-300 border-amber-500/30",
    CRITICAL: "bg-rose-500/20 text-rose-200 border-rose-500/50 font-semibold",
  };
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${cls[severity]}`}
    >
      {severity}
    </span>
  );
}

export function ReadinessStatusBadge({ status }: { status: "ok" | "warn" | "error" | "ready" | "not_ready" }) {
  const cls =
    status === "ok" || status === "ready"
      ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
      : status === "warn"
        ? "bg-amber-500/15 text-amber-300 border-amber-500/30"
        : "bg-rose-500/20 text-rose-200 border-rose-500/40";
  const label =
    status === "ready"
      ? "READY"
      : status === "not_ready"
        ? "NOT READY"
        : status.toUpperCase();
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${cls}`}
    >
      {label}
    </span>
  );
}

export function FailureCategoryBadge({ category }: { category: FailureCategory }) {
  const cls =
    category === "SECURITY" || category === "APPROVAL" || category === "CIRCUIT_OPEN"
      ? "bg-rose-500/15 text-rose-300 border-rose-500/30"
      : category === "TIMEOUT" || category === "RATE_LIMIT" || category === "TRANSIENT"
        ? "bg-amber-500/15 text-amber-300 border-amber-500/30"
        : category === "NONE"
          ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
          : "bg-slate-800 text-slate-200 border-slate-700";
  return (
    <span
      className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-medium ${cls}`}
    >
      {category}
    </span>
  );
}

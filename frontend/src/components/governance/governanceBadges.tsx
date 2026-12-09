import type {
  ApprovalAuditEventType,
  ApprovalEntityType,
  ApprovalStatus,
  GovernanceNotificationType,
  RiskLevel,
} from "../../types/api";
import { formatEntityTypeLabel } from "./governanceHelpers";

export function RiskBadge({ risk }: { risk: RiskLevel }) {
  const classes: Record<RiskLevel, string> = {
    LOW: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
    MEDIUM: "bg-sky-500/15 text-sky-300 border-sky-500/30",
    HIGH: "bg-amber-500/15 text-amber-300 border-amber-500/30",
    CRITICAL: "bg-rose-500/20 text-rose-200 border-rose-500/50 font-semibold",
  };
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${classes[risk]}`}
    >
      <span
        className={`h-1.5 w-1.5 rounded-full ${
          risk === "CRITICAL"
            ? "bg-rose-400"
            : risk === "HIGH"
              ? "bg-amber-400"
              : risk === "MEDIUM"
                ? "bg-sky-400"
                : "bg-emerald-400"
        }`}
      />
      {risk}
    </span>
  );
}

export function ApprovalStatusBadge({ status }: { status: ApprovalStatus }) {
  const classes: Record<ApprovalStatus, string> = {
    PENDING: "bg-amber-500/15 text-amber-300 border-amber-500/30",
    APPROVED: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
    REJECTED: "bg-rose-500/15 text-rose-300 border-rose-500/30",
    EXPIRED: "bg-slate-800 text-slate-300 border-slate-600",
    CANCELLED: "bg-slate-800/80 text-slate-400 border-slate-700",
  };
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${classes[status]}`}
    >
      {status}
    </span>
  );
}

export function EntityTypeBadge({ entityType }: { entityType: ApprovalEntityType }) {
  return (
    <span className="inline-flex items-center rounded-md border border-indigo-500/30 bg-indigo-500/10 px-2 py-0.5 text-[11px] font-medium text-indigo-200">
      {formatEntityTypeLabel(entityType)}
    </span>
  );
}

export function AuditEventBadge({ eventType }: { eventType: ApprovalAuditEventType }) {
  const cls =
    eventType === "APPROVED" || eventType === "CONSUMED"
      ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
      : eventType === "REJECTED" || eventType === "HASH_MISMATCH_BLOCKED"
        ? "bg-rose-500/15 text-rose-300 border-rose-500/30"
        : eventType === "EXPIRED" || eventType === "CANCELLED"
          ? "bg-amber-500/15 text-amber-300 border-amber-500/30"
          : "bg-slate-800 text-slate-200 border-slate-700";
  return (
    <span className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-medium ${cls}`}>
      {eventType}
    </span>
  );
}

export function NotificationTypeBadge({ type }: { type: GovernanceNotificationType }) {
  const labelMap: Record<GovernanceNotificationType, string> = {
    APPROVAL_REQUIRED: "Action Required",
    APPROVAL_EXPIRING_SOON: "Expiring Soon",
    APPROVAL_EXPIRED: "Expired",
    APPROVAL_DECIDED: "Decision Recorded",
  };
  const cls =
    type === "APPROVAL_REQUIRED"
      ? "bg-amber-500/15 text-amber-300 border-amber-500/30"
      : type === "APPROVAL_EXPIRED" || type === "APPROVAL_EXPIRING_SOON"
        ? "bg-rose-500/15 text-rose-300 border-rose-500/30"
        : "bg-indigo-500/15 text-indigo-200 border-indigo-500/30";
  return (
    <span className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-medium ${cls}`}>
      {labelMap[type] ?? type}
    </span>
  );
}

import { useCallback, useEffect, useState } from "react";
import {
  approveGovernanceRequest,
  createGovernancePolicy,
  fetchGovernanceApprovalAudit,
  fetchGovernanceApprovalDetail,
  fetchGovernanceApprovals,
  fetchGovernanceAuditLogs,
  fetchGovernanceNotificationDetail,
  fetchGovernanceNotifications,
  fetchGovernancePolicies,
  fetchGovernancePolicyDetail,
  markAllGovernanceNotificationsRead,
  markGovernanceNotificationRead,
  rejectGovernanceRequest,
  updateGovernancePolicy,
} from "../lib/api";
import type {
  ApprovalAuditLogItem,
  ApprovalEntityType,
  ApprovalPolicyCreatePayload,
  ApprovalPolicyItem,
  ApprovalPolicyUpdatePayload,
  ApprovalRequestItem,
  ApprovalStatus,
  GovernanceNotificationItem,
  RiskLevel,
} from "../types/api";
import { ApprovalInboxTab } from "./governance/ApprovalInboxTab";
import { AuditHistoryTab } from "./governance/AuditHistoryTab";
import { NotificationCenterTab } from "./governance/NotificationCenterTab";
import { PolicyManagementTab } from "./governance/PolicyManagementTab";
import { AuditEventBadge, EntityTypeBadge, RiskBadge } from "./governance/governanceBadges";
import { formatGovernanceTimestamp, toIsoDateBoundary } from "./governance/governanceHelpers";

type GovernanceSubTab = "inbox" | "policies" | "audit" | "notifications";

interface GovernanceViewProps {
  onNotify: (type: "success" | "error", text: string) => void;
  onUnreadCountChange: (unreadCount: number) => void;
}

interface OverviewMetrics {
  pendingCount: number;
  criticalHighPendingCount: number;
  approvedCount: number;
  rejectedCount: number;
  unreadNotificationsCount: number;
}

function getSafeErrorMessage(err: unknown, fallback: string): string {
  if (err instanceof Error && err.message.trim()) {
    return err.message;
  }
  return fallback;
}

function isAbortError(err: unknown): boolean {
  return Boolean(err && typeof err === "object" && (err as { name?: string }).name === "AbortError");
}

function formatEndpointFailure(label: string, err: unknown, fallback: string): string {
  return `${label}: ${getSafeErrorMessage(err, fallback)}`;
}

export function GovernanceView({ onNotify, onUnreadCountChange }: GovernanceViewProps) {
  const [subTab, setSubTab] = useState<GovernanceSubTab>("inbox");

  // Overview state (strictly real backend counts)
  const [overview, setOverview] = useState<OverviewMetrics>({
    pendingCount: 0,
    criticalHighPendingCount: 0,
    approvedCount: 0,
    rejectedCount: 0,
    unreadNotificationsCount: 0,
  });
  const [recentActivity, setRecentActivity] = useState<ApprovalAuditLogItem[]>([]);
  const [overviewLoading, setOverviewLoading] = useState(false);
  const [overviewError, setOverviewError] = useState<string | null>(null);

  // Inbox state
  const [requests, setRequests] = useState<ApprovalRequestItem[]>([]);
  const [requestsTotal, setRequestsTotal] = useState(0);
  const [requestsOffset, setRequestsOffset] = useState(0);
  const requestsLimit = 12;
  const [requestsLoading, setRequestsLoading] = useState(false);
  const [requestsError, setRequestsError] = useState<string | null>(null);
  const [statusFilter, setStatusFilter] = useState<ApprovalStatus | "">("PENDING");
  const [riskFilter, setRiskFilter] = useState<RiskLevel | "">("");
  const [entityTypeFilter, setEntityTypeFilter] = useState<ApprovalEntityType | "">("");
  const [requesterFilter, setRequesterFilter] = useState("");
  const [selectedRequest, setSelectedRequest] = useState<ApprovalRequestItem | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [requestAuditLogs, setRequestAuditLogs] = useState<ApprovalAuditLogItem[]>([]);
  const [requestAuditLoading, setRequestAuditLoading] = useState(false);
  const [deciding, setDeciding] = useState(false);
  const [decisionError, setDecisionError] = useState<string | null>(null);

  // Policies state
  const [policies, setPolicies] = useState<ApprovalPolicyItem[]>([]);
  const [policiesTotal, setPoliciesTotal] = useState(0);
  const [policiesOffset, setPoliciesOffset] = useState(0);
  const policiesLimit = 20;
  const [policiesLoading, setPoliciesLoading] = useState(false);
  const [policiesError, setPoliciesError] = useState<string | null>(null);
  const [includeSystemPolicies, setIncludeSystemPolicies] = useState(true);
  const [policyScopeFilter, setPolicyScopeFilter] = useState("");
  const [policyEnabledFilter, setPolicyEnabledFilter] = useState("");
  const [selectedPolicy, setSelectedPolicy] = useState<ApprovalPolicyItem | null>(null);
  const [policyDetailLoading, setPolicyDetailLoading] = useState(false);
  const [policyDetailError, setPolicyDetailError] = useState<string | null>(null);
  const [policySaving, setPolicySaving] = useState(false);
  const [policySaveError, setPolicySaveError] = useState<string | null>(null);

  // Audit history state
  const [auditLogs, setAuditLogs] = useState<ApprovalAuditLogItem[]>([]);
  const [auditTotal, setAuditTotal] = useState(0);
  const [auditOffset, setAuditOffset] = useState(0);
  const auditLimit = 20;
  const [auditLoading, setAuditLoading] = useState(false);
  const [auditError, setAuditError] = useState<string | null>(null);
  const [auditEventTypeFilter, setAuditEventTypeFilter] = useState("");
  const [auditEntityTypeFilter, setAuditEntityTypeFilter] = useState("");
  const [auditRiskFilter, setAuditRiskFilter] = useState("");
  const [auditAfterDate, setAuditAfterDate] = useState("");
  const [auditBeforeDate, setAuditBeforeDate] = useState("");

  // Notifications state
  const [notifications, setNotifications] = useState<GovernanceNotificationItem[]>([]);
  const [notificationsTotal, setNotificationsTotal] = useState(0);
  const [unreadNotificationsCount, setUnreadNotificationsCount] = useState(0);
  const [notificationsOffset, setNotificationsOffset] = useState(0);
  const notificationsLimit = 15;
  const [notificationsLoading, setNotificationsLoading] = useState(false);
  const [notificationsError, setNotificationsError] = useState<string | null>(null);
  const [unreadOnlyFilter, setUnreadOnlyFilter] = useState(false);
  const [notificationTypeFilter, setNotificationTypeFilter] = useState("");
  const [notificationSeverityFilter, setNotificationSeverityFilter] = useState("");
  const [selectedNotification, setSelectedNotification] =
    useState<GovernanceNotificationItem | null>(null);
  const [notificationDetailLoading, setNotificationDetailLoading] = useState(false);
  const [notificationDetailError, setNotificationDetailError] = useState<string | null>(null);
  const [markingNotificationId, setMarkingNotificationId] = useState<string | null>(null);
  const [markingAllNotifications, setMarkingAllNotifications] = useState(false);

  const loadOverview = useCallback(
    async (signal?: AbortSignal) => {
      setOverviewLoading(true);
      setOverviewError(null);
      try {
        const labels = [
          "Pending approvals (GET /api/governance/approvals?status=PENDING)",
          "High-risk pending (GET /api/governance/approvals?status=PENDING&risk_level=HIGH)",
          "Critical pending (GET /api/governance/approvals?status=PENDING&risk_level=CRITICAL)",
          "Approved count (GET /api/governance/approvals?status=APPROVED)",
          "Rejected count (GET /api/governance/approvals?status=REJECTED)",
          "Unread notifications (GET /api/governance/notifications?unread_only=true)",
          "Recent audit activity (GET /api/governance/audit)",
        ] as const;

        const results = await Promise.allSettled([
          fetchGovernanceApprovals({ status: "PENDING", limit: 1 }, signal),
          fetchGovernanceApprovals({ status: "PENDING", risk_level: "HIGH", limit: 1 }, signal),
          fetchGovernanceApprovals(
            { status: "PENDING", risk_level: "CRITICAL", limit: 1 },
            signal
          ),
          fetchGovernanceApprovals({ status: "APPROVED", limit: 1 }, signal),
          fetchGovernanceApprovals({ status: "REJECTED", limit: 1 }, signal),
          fetchGovernanceNotifications({ unread_only: true, limit: 1 }, signal),
          fetchGovernanceAuditLogs({ limit: 5 }, signal),
        ]);
        if (signal?.aborted) {
          return;
        }

        const failedMessages: string[] = [];
        const recordFailure = (idx: number, res: PromiseRejectedResult) => {
          if (!isAbortError(res.reason)) {
            failedMessages.push(
              formatEndpointFailure(labels[idx], res.reason, "Failed to load governance data.")
            );
          }
        };

        const [
          pendingRes,
          highPendingRes,
          criticalPendingRes,
          approvedRes,
          rejectedRes,
          notifRes,
          recentAuditRes,
        ] = results;

        if (pendingRes.status === "rejected") recordFailure(0, pendingRes);
        if (highPendingRes.status === "rejected") recordFailure(1, highPendingRes);
        if (criticalPendingRes.status === "rejected") recordFailure(2, criticalPendingRes);
        if (approvedRes.status === "rejected") recordFailure(3, approvedRes);
        if (rejectedRes.status === "rejected") recordFailure(4, rejectedRes);
        if (notifRes.status === "rejected") recordFailure(5, notifRes);
        if (recentAuditRes.status === "rejected") recordFailure(6, recentAuditRes);

        setOverview((prev) => ({
          pendingCount:
            pendingRes.status === "fulfilled" ? pendingRes.value.total : prev.pendingCount,
          criticalHighPendingCount:
            highPendingRes.status === "fulfilled" || criticalPendingRes.status === "fulfilled"
              ? (highPendingRes.status === "fulfilled" ? highPendingRes.value.total : 0) +
                (criticalPendingRes.status === "fulfilled"
                  ? criticalPendingRes.value.total
                  : 0)
              : prev.criticalHighPendingCount,
          approvedCount:
            approvedRes.status === "fulfilled" ? approvedRes.value.total : prev.approvedCount,
          rejectedCount:
            rejectedRes.status === "fulfilled" ? rejectedRes.value.total : prev.rejectedCount,
          unreadNotificationsCount:
            notifRes.status === "fulfilled"
              ? notifRes.value.unread_count
              : prev.unreadNotificationsCount,
        }));

        if (notifRes.status === "fulfilled") {
          setUnreadNotificationsCount(notifRes.value.unread_count);
          onUnreadCountChange(notifRes.value.unread_count);
        }
        if (recentAuditRes.status === "fulfilled") {
          setRecentActivity(recentAuditRes.value.items);
        }

        if (failedMessages.length > 0) {
          setOverviewError(failedMessages.join(" | "));
        }
      } finally {
        if (!signal?.aborted) {
          setOverviewLoading(false);
        }
      }
    },
    [onUnreadCountChange]
  );

  const loadInbox = useCallback(
    async (signal?: AbortSignal) => {
      setRequestsLoading(true);
      setRequestsError(null);
      try {
        const res = await fetchGovernanceApprovals(
          {
            status: statusFilter || undefined,
            risk_level: riskFilter || undefined,
            entity_type: entityTypeFilter || undefined,
            requested_by_agent: requesterFilter.trim() || undefined,
            limit: requestsLimit,
            offset: requestsOffset,
          },
          signal
        );
        setRequests(res.items);
        setRequestsTotal(res.total);
      } catch (err) {
        if (isAbortError(err)) {
          return;
        }
        setRequestsError(
          formatEndpointFailure(
            "Approval Inbox (GET /api/governance/approvals)",
            err,
            "Failed to load approval requests."
          )
        );
      } finally {
        setRequestsLoading(false);
      }
    },
    [statusFilter, riskFilter, entityTypeFilter, requesterFilter, requestsOffset]
  );

  const loadRequestDetail = useCallback(async (requestId: string) => {
    setDetailLoading(true);
    setDetailError(null);
    setRequestAuditLoading(true);
    try {
      const [detailResult, auditResult] = await Promise.allSettled([
        fetchGovernanceApprovalDetail(requestId),
        fetchGovernanceApprovalAudit(requestId, { limit: 50 }),
      ]);
      if (detailResult.status === "fulfilled") {
        setSelectedRequest(detailResult.value);
      } else {
        setDetailError(
          formatEndpointFailure(
            `Approval Detail (GET /api/governance/approvals/${requestId})`,
            detailResult.reason,
            "Unable to load approval request details."
          )
        );
      }
      if (auditResult.status === "fulfilled") {
        setRequestAuditLogs(auditResult.value.items);
      } else if (detailResult.status === "fulfilled") {
        setDetailError(
          formatEndpointFailure(
            `Request Audit (GET /api/governance/approvals/${requestId}/audit)`,
            auditResult.reason,
            "Unable to load request audit history."
          )
        );
      }
    } finally {
      setDetailLoading(false);
      setRequestAuditLoading(false);
    }
  }, []);

  const loadPolicies = useCallback(
    async (signal?: AbortSignal) => {
      setPoliciesLoading(true);
      setPoliciesError(null);
      try {
        const res = await fetchGovernancePolicies(
          {
            include_system: includeSystemPolicies,
            scope_type: policyScopeFilter || undefined,
            enabled:
              policyEnabledFilter === "true"
                ? true
                : policyEnabledFilter === "false"
                  ? false
                  : undefined,
            limit: policiesLimit,
            offset: policiesOffset,
          },
          signal
        );
        setPolicies(res.items);
        setPoliciesTotal(res.total);
      } catch (err) {
        if (isAbortError(err)) {
          return;
        }
        setPoliciesError(
          formatEndpointFailure(
            "Governance Policies (GET /api/governance/policies)",
            err,
            "Failed to load governance policies."
          )
        );
      } finally {
        setPoliciesLoading(false);
      }
    },
    [includeSystemPolicies, policyScopeFilter, policyEnabledFilter, policiesOffset]
  );

  const loadAuditHistory = useCallback(
    async (signal?: AbortSignal) => {
      setAuditLoading(true);
      setAuditError(null);
      try {
        const res = await fetchGovernanceAuditLogs(
          {
            event_type: auditEventTypeFilter || undefined,
            entity_type: auditEntityTypeFilter || undefined,
            risk_level: auditRiskFilter || undefined,
            created_after: toIsoDateBoundary(auditAfterDate, false),
            created_before: toIsoDateBoundary(auditBeforeDate, true),
            limit: auditLimit,
            offset: auditOffset,
          },
          signal
        );
        setAuditLogs(res.items);
        setAuditTotal(res.total);
      } catch (err) {
        if (isAbortError(err)) {
          return;
        }
        setAuditError(
          formatEndpointFailure(
            "Audit History (GET /api/governance/audit)",
            err,
            "Failed to load audit history."
          )
        );
      } finally {
        setAuditLoading(false);
      }
    },
    [
      auditEventTypeFilter,
      auditEntityTypeFilter,
      auditRiskFilter,
      auditAfterDate,
      auditBeforeDate,
      auditOffset,
    ]
  );

  const loadNotifications = useCallback(
    async (signal?: AbortSignal) => {
      setNotificationsLoading(true);
      setNotificationsError(null);
      try {
        const res = await fetchGovernanceNotifications(
          {
            unread_only: unreadOnlyFilter || undefined,
            notification_type: notificationTypeFilter || undefined,
            severity: notificationSeverityFilter || undefined,
            limit: notificationsLimit,
            offset: notificationsOffset,
          },
          signal
        );
        setNotifications(res.items);
        setNotificationsTotal(res.total);
        setUnreadNotificationsCount(res.unread_count);
        onUnreadCountChange(res.unread_count);
      } catch (err) {
        if (isAbortError(err)) {
          return;
        }
        setNotificationsError(
          formatEndpointFailure(
            "Notification Center (GET /api/governance/notifications)",
            err,
            "Failed to load governance notifications."
          )
        );
      } finally {
        setNotificationsLoading(false);
      }
    },
    [
      unreadOnlyFilter,
      notificationTypeFilter,
      notificationSeverityFilter,
      notificationsOffset,
      onUnreadCountChange,
    ]
  );

  // Initial overview fetch
  useEffect(() => {
    const controller = new AbortController();
    void loadOverview(controller.signal);
    return () => controller.abort();
  }, [loadOverview]);

  // Sub-tab data sync
  useEffect(() => {
    const controller = new AbortController();
    if (subTab === "inbox") {
      void loadInbox(controller.signal);
    } else if (subTab === "policies") {
      void loadPolicies(controller.signal);
    } else if (subTab === "audit") {
      void loadAuditHistory(controller.signal);
    } else if (subTab === "notifications") {
      void loadNotifications(controller.signal);
    }
    return () => controller.abort();
  }, [subTab, loadInbox, loadPolicies, loadAuditHistory, loadNotifications]);

  const handleSubmitDecision = async (
    requestId: string,
    mode: "approve" | "reject",
    comment: string
  ): Promise<boolean> => {
    if (deciding) {
      return false;
    }
    setDeciding(true);
    setDecisionError(null);
    try {
      const cleaned = comment.trim();
      const res =
        mode === "approve"
          ? await approveGovernanceRequest(requestId, cleaned ? { comment: cleaned } : {})
          : await rejectGovernanceRequest(requestId, cleaned ? { reason: cleaned } : {});

      onNotify("success", res.detail || `Approval request ${mode === "approve" ? "approved" : "rejected"}.`);

      await Promise.all([
        loadOverview(),
        loadInbox(),
        loadRequestDetail(requestId),
        subTab === "notifications" ? loadNotifications() : Promise.resolve(),
      ]);
      return true;
    } catch (err) {
      const message = formatEndpointFailure(
        `Decision (${mode === "approve" ? "POST /api/governance/approvals/.../approve" : "POST /api/governance/approvals/.../reject"})`,
        err,
        `Failed to ${mode} request.`
      );
      setDecisionError(message);
      onNotify("error", message);
      return false;
    } finally {
      setDeciding(false);
    }
  };

  const handleSelectPolicy = async (policy: ApprovalPolicyItem) => {
    setSelectedPolicy(policy);
    setPolicyDetailLoading(true);
    setPolicyDetailError(null);
    try {
      const fresh = await fetchGovernancePolicyDetail(policy.id);
      setSelectedPolicy(fresh);
    } catch (err) {
      setPolicyDetailError(
        formatEndpointFailure(
          `Policy Detail (GET /api/governance/policies/${policy.id})`,
          err,
          "Failed to load policy details."
        )
      );
    } finally {
      setPolicyDetailLoading(false);
    }
  };

  const handleCreatePolicy = async (
    payload: ApprovalPolicyCreatePayload
  ): Promise<boolean> => {
    if (policySaving) {
      return false;
    }
    setPolicySaving(true);
    setPolicySaveError(null);
    try {
      const created = await createGovernancePolicy(payload);
      setSelectedPolicy(created);
      onNotify("success", `Created approval policy for ${created.scope_type}/${created.scope_key}.`);
      await loadPolicies();
      return true;
    } catch (err) {
      const message = formatEndpointFailure(
        "Create Policy (POST /api/governance/policies)",
        err,
        "Failed to create approval policy."
      );
      setPolicySaveError(message);
      onNotify("error", message);
      return false;
    } finally {
      setPolicySaving(false);
    }
  };

  const handleUpdatePolicy = async (
    policyId: string,
    payload: ApprovalPolicyUpdatePayload
  ): Promise<boolean> => {
    if (policySaving) {
      return false;
    }
    setPolicySaving(true);
    setPolicySaveError(null);
    try {
      const updated = await updateGovernancePolicy(policyId, payload);
      setSelectedPolicy(updated);
      onNotify("success", `Updated policy v${updated.policy_version}.`);
      await loadPolicies();
      return true;
    } catch (err) {
      const message = formatEndpointFailure(
        `Update Policy (PUT /api/governance/policies/${policyId})`,
        err,
        "Failed to update approval policy."
      );
      setPolicySaveError(message);
      onNotify("error", message);
      return false;
    } finally {
      setPolicySaving(false);
    }
  };

  const handleSelectNotification = async (notification: GovernanceNotificationItem) => {
    setSelectedNotification(notification);
    setNotificationDetailLoading(true);
    setNotificationDetailError(null);
    try {
      const fresh = await fetchGovernanceNotificationDetail(notification.id);
      setSelectedNotification(fresh);
    } catch (err) {
      setNotificationDetailError(
        formatEndpointFailure(
          `Notification Detail (GET /api/governance/notifications/${notification.id})`,
          err,
          "Failed to inspect notification."
        )
      );
    } finally {
      setNotificationDetailLoading(false);
    }
  };

  const handleMarkNotificationRead = async (notificationId: string) => {
    if (markingNotificationId) {
      return;
    }
    setMarkingNotificationId(notificationId);
    try {
      const updated = await markGovernanceNotificationRead(notificationId);
      if (selectedNotification?.id === notificationId) {
        setSelectedNotification(updated);
      }
      await Promise.all([loadNotifications(), loadOverview()]);
    } catch (err) {
      onNotify(
        "error",
        formatEndpointFailure(
          `Mark Read (POST /api/governance/notifications/${notificationId}/read)`,
          err,
          "Failed to mark notification as read."
        )
      );
    } finally {
      setMarkingNotificationId(null);
    }
  };

  const handleMarkAllNotificationsRead = async () => {
    if (markingAllNotifications) {
      return;
    }
    setMarkingAllNotifications(true);
    try {
      const res = await markAllGovernanceNotificationsRead();
      onNotify("success", res.detail || `Marked ${res.marked_count} notification(s) as read.`);
      if (selectedNotification && !selectedNotification.is_read) {
        setSelectedNotification({
          ...selectedNotification,
          is_read: true,
        });
      }
      await Promise.all([loadNotifications(), loadOverview()]);
    } catch (err) {
      onNotify(
        "error",
        formatEndpointFailure(
          "Mark All Read (POST /api/governance/notifications/read-all)",
          err,
          "Failed to mark notifications as read."
        )
      );
    } finally {
      setMarkingAllNotifications(false);
    }
  };

  const handleOpenRequestFromSubView = (requestId: string) => {
    setStatusFilter("");
    setRiskFilter("");
    setEntityTypeFilter("");
    setRequesterFilter("");
    setRequestsOffset(0);
    setSubTab("inbox");
    void loadRequestDetail(requestId);
  };

  return (
    <div className="space-y-6">
      {/* Header Banner */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/60 p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-lg font-semibold text-white">
                Human-in-the-Loop Governance Center
              </h2>
              <span className="rounded-full border border-indigo-500/30 bg-indigo-500/15 px-2.5 py-0.5 text-[11px] font-medium text-indigo-200">
                Phase 10 Governance
              </span>
            </div>
            <p className="text-xs text-slate-400 mt-1 max-w-3xl">
              Review server-classified risk assessments, decide pending restricted actions with
              immutable audit trails, configure user policies within safety floors, and track
              governance notifications.
            </p>
          </div>
          <button
            type="button"
            onClick={() => {
              void loadOverview();
              if (subTab === "inbox") void loadInbox();
              if (subTab === "policies") void loadPolicies();
              if (subTab === "audit") void loadAuditHistory();
              if (subTab === "notifications") void loadNotifications();
            }}
            disabled={overviewLoading}
            className="rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50 transition-colors cursor-pointer"
          >
            {overviewLoading ? "Syncing..." : "Sync Governance Data"}
          </button>
        </div>

        {overviewError && (
          <div
            role="alert"
            className="mt-4 rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs text-rose-200"
          >
            {overviewError}
          </div>
        )}

        {/* Real Metrics Grid */}
        <div className="mt-5 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
          <button
            type="button"
            onClick={() => {
              setStatusFilter("PENDING");
              setRiskFilter("");
              setRequestsOffset(0);
              setSubTab("inbox");
            }}
            className="text-left rounded-xl border border-amber-500/30 bg-amber-500/5 p-4 hover:bg-amber-500/10 transition-colors cursor-pointer"
          >
            <p className="text-[11px] font-medium text-amber-300 uppercase tracking-wide">
              Pending Approvals
            </p>
            <p className="mt-1.5 text-2xl font-bold text-white">
              {overviewLoading ? "…" : overview.pendingCount}
            </p>
            <p className="mt-1 text-[11px] text-slate-400">Awaiting human decision</p>
          </button>

          <button
            type="button"
            onClick={() => {
              setStatusFilter("PENDING");
              setRiskFilter("CRITICAL");
              setRequestsOffset(0);
              setSubTab("inbox");
            }}
            className="text-left rounded-xl border border-rose-500/30 bg-rose-500/5 p-4 hover:bg-rose-500/10 transition-colors cursor-pointer"
          >
            <p className="text-[11px] font-medium text-rose-300 uppercase tracking-wide">
              High / Critical Pending
            </p>
            <p className="mt-1.5 text-2xl font-bold text-white">
              {overviewLoading ? "…" : overview.criticalHighPendingCount}
            </p>
            <p className="mt-1 text-[11px] text-slate-400">Mandatory safety review</p>
          </button>

          <button
            type="button"
            onClick={() => {
              setStatusFilter("APPROVED");
              setRiskFilter("");
              setRequestsOffset(0);
              setSubTab("inbox");
            }}
            className="text-left rounded-xl border border-emerald-500/30 bg-emerald-500/5 p-4 hover:bg-emerald-500/10 transition-colors cursor-pointer"
          >
            <p className="text-[11px] font-medium text-emerald-300 uppercase tracking-wide">
              Approved
            </p>
            <p className="mt-1.5 text-2xl font-bold text-white">
              {overviewLoading ? "…" : overview.approvedCount}
            </p>
            <p className="mt-1 text-[11px] text-slate-400">Authorized actions</p>
          </button>

          <button
            type="button"
            onClick={() => {
              setStatusFilter("REJECTED");
              setRiskFilter("");
              setRequestsOffset(0);
              setSubTab("inbox");
            }}
            className="text-left rounded-xl border border-slate-700 bg-slate-950/60 p-4 hover:bg-slate-800/70 transition-colors cursor-pointer"
          >
            <p className="text-[11px] font-medium text-slate-300 uppercase tracking-wide">
              Rejected
            </p>
            <p className="mt-1.5 text-2xl font-bold text-white">
              {overviewLoading ? "…" : overview.rejectedCount}
            </p>
            <p className="mt-1 text-[11px] text-slate-400">Blocked by reviewers</p>
          </button>

          <button
            type="button"
            onClick={() => setSubTab("notifications")}
            className="text-left rounded-xl border border-indigo-500/30 bg-indigo-500/5 p-4 hover:bg-indigo-500/10 transition-colors cursor-pointer"
          >
            <p className="text-[11px] font-medium text-indigo-300 uppercase tracking-wide">
              Unread Alerts
            </p>
            <p className="mt-1.5 text-2xl font-bold text-white">
              {overviewLoading ? "…" : overview.unreadNotificationsCount}
            </p>
            <p className="mt-1 text-[11px] text-slate-400">Open notification center</p>
          </button>
        </div>

        {/* Recent Approval Activity Strip */}
        <div className="mt-5 rounded-xl border border-slate-800 bg-slate-950/50 p-4">
          <div className="flex items-center justify-between mb-2.5">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-300">
              Recent Governance Activity
            </h3>
            <button
              type="button"
              onClick={() => setSubTab("audit")}
              className="text-[11px] font-medium text-indigo-300 hover:text-indigo-200 cursor-pointer"
            >
              View Full Audit Trail →
            </button>
          </div>
          {overviewLoading && recentActivity.length === 0 ? (
            <p className="text-xs text-slate-400">Loading recent activity...</p>
          ) : recentActivity.length === 0 ? (
            <p className="text-xs text-slate-500">
              No governance activity recorded yet. Trigger a gated workflow, tool, plan, or
              execution action to populate the audit trail.
            </p>
          ) : (
            <div className="space-y-2">
              {recentActivity.map((event) => (
                <div
                  key={event.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800/80 bg-slate-900/50 px-3 py-2 text-xs"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <AuditEventBadge eventType={event.event_type} />
                    <RiskBadge risk={event.risk_level} />
                    <EntityTypeBadge entityType={event.entity_type} />
                    <span className="text-slate-300">{event.requested_by_agent}</span>
                  </div>
                  <div className="flex items-center gap-3">
                    {event.approval_request_id && (
                      <button
                        type="button"
                        onClick={() =>
                          handleOpenRequestFromSubView(event.approval_request_id!)
                        }
                        className="text-[11px] text-indigo-300 hover:text-indigo-200 underline cursor-pointer"
                      >
                        Inspect
                      </button>
                    )}
                    <span className="text-[11px] text-slate-500">
                      {formatGovernanceTimestamp(event.created_at)}
                    </span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </section>

      {/* Sub-navigation tabs */}
      <div
        className="flex flex-wrap items-center gap-2 rounded-xl border border-slate-800 bg-slate-900/70 p-1.5"
        role="tablist"
        aria-label="Governance sections"
      >
        {(
          [
            {
              id: "inbox" as const,
              label: "Approval Inbox",
              badge: overview.pendingCount > 0 ? overview.pendingCount : null,
              badgeClass: "bg-amber-500/20 text-amber-200 border-amber-500/40",
            },
            {
              id: "policies" as const,
              label: "Policies",
              badge: null,
              badgeClass: "",
            },
            {
              id: "audit" as const,
              label: "Audit History",
              badge: null,
              badgeClass: "",
            },
            {
              id: "notifications" as const,
              label: "Notifications",
              badge:
                unreadNotificationsCount > 0 ? unreadNotificationsCount : null,
              badgeClass: "bg-indigo-500/25 text-indigo-100 border-indigo-400/40",
            },
          ] as const
        ).map((tab) => (
          <button
            key={tab.id}
            type="button"
            role="tab"
            aria-selected={subTab === tab.id}
            onClick={() => setSubTab(tab.id)}
            className={`inline-flex items-center gap-2 rounded-lg px-3.5 py-2 text-xs font-medium transition-colors cursor-pointer ${
              subTab === tab.id
                ? "bg-indigo-600 text-white shadow-sm"
                : "text-slate-300 hover:bg-slate-800 hover:text-white"
            }`}
          >
            <span>{tab.label}</span>
            {tab.badge !== null && (
              <span
                className={`rounded-full border px-1.5 py-0.2 text-[10px] font-semibold ${
                  subTab === tab.id
                    ? "border-white/30 bg-white/15 text-white"
                    : tab.badgeClass
                }`}
              >
                {tab.badge}
              </span>
            )}
          </button>
        ))}
      </div>

      {/* Sub-Tab Content */}
      {subTab === "inbox" && (
        <ApprovalInboxTab
          requests={requests}
          total={requestsTotal}
          limit={requestsLimit}
          offset={requestsOffset}
          loading={requestsLoading}
          error={requestsError}
          statusFilter={statusFilter}
          riskFilter={riskFilter}
          entityTypeFilter={entityTypeFilter}
          requesterFilter={requesterFilter}
          selectedRequest={selectedRequest}
          detailLoading={detailLoading}
          detailError={detailError}
          requestAuditLogs={requestAuditLogs}
          requestAuditLoading={requestAuditLoading}
          deciding={deciding}
          decisionError={decisionError}
          onStatusFilterChange={(val) => {
            setStatusFilter(val);
            setRequestsOffset(0);
          }}
          onRiskFilterChange={(val) => {
            setRiskFilter(val);
            setRequestsOffset(0);
          }}
          onEntityTypeFilterChange={(val) => {
            setEntityTypeFilter(val);
            setRequestsOffset(0);
          }}
          onRequesterFilterChange={(val) => {
            setRequesterFilter(val);
            setRequestsOffset(0);
          }}
          onPageChange={setRequestsOffset}
          onRefresh={() => {
            void loadOverview();
            void loadInbox();
            if (selectedRequest) {
              void loadRequestDetail(selectedRequest.id);
            }
          }}
          onSelectRequest={(requestId) => void loadRequestDetail(requestId)}
          onSubmitDecision={handleSubmitDecision}
          onClearDecisionError={() => setDecisionError(null)}
        />
      )}

      {subTab === "policies" && (
        <PolicyManagementTab
          policies={policies}
          total={policiesTotal}
          limit={policiesLimit}
          offset={policiesOffset}
          loading={policiesLoading}
          error={policiesError}
          includeSystem={includeSystemPolicies}
          scopeFilter={policyScopeFilter}
          enabledFilter={policyEnabledFilter}
          selectedPolicy={selectedPolicy}
          detailLoading={policyDetailLoading}
          detailError={policyDetailError}
          saving={policySaving}
          saveError={policySaveError}
          onIncludeSystemChange={(val) => {
            setIncludeSystemPolicies(val);
            setPoliciesOffset(0);
          }}
          onScopeFilterChange={(val) => {
            setPolicyScopeFilter(val);
            setPoliciesOffset(0);
          }}
          onEnabledFilterChange={(val) => {
            setPolicyEnabledFilter(val);
            setPoliciesOffset(0);
          }}
          onPageChange={setPoliciesOffset}
          onRefresh={() => void loadPolicies()}
          onSelectPolicy={(policy) => void handleSelectPolicy(policy)}
          onCreatePolicy={handleCreatePolicy}
          onUpdatePolicy={handleUpdatePolicy}
          onClearSaveError={() => setPolicySaveError(null)}
        />
      )}

      {subTab === "audit" && (
        <AuditHistoryTab
          logs={auditLogs}
          total={auditTotal}
          limit={auditLimit}
          offset={auditOffset}
          loading={auditLoading}
          error={auditError}
          eventTypeFilter={auditEventTypeFilter}
          entityTypeFilter={auditEntityTypeFilter}
          riskFilter={auditRiskFilter}
          createdAfterDate={auditAfterDate}
          createdBeforeDate={auditBeforeDate}
          onEventTypeFilterChange={(val) => {
            setAuditEventTypeFilter(val);
            setAuditOffset(0);
          }}
          onEntityTypeFilterChange={(val) => {
            setAuditEntityTypeFilter(val);
            setAuditOffset(0);
          }}
          onRiskFilterChange={(val) => {
            setAuditRiskFilter(val);
            setAuditOffset(0);
          }}
          onCreatedAfterDateChange={(val) => {
            setAuditAfterDate(val);
            setAuditOffset(0);
          }}
          onCreatedBeforeDateChange={(val) => {
            setAuditBeforeDate(val);
            setAuditOffset(0);
          }}
          onClearFilters={() => {
            setAuditEventTypeFilter("");
            setAuditEntityTypeFilter("");
            setAuditRiskFilter("");
            setAuditAfterDate("");
            setAuditBeforeDate("");
            setAuditOffset(0);
          }}
          onPageChange={setAuditOffset}
          onRefresh={() => void loadAuditHistory()}
          onOpenRequest={handleOpenRequestFromSubView}
        />
      )}

      {subTab === "notifications" && (
        <NotificationCenterTab
          notifications={notifications}
          total={notificationsTotal}
          unreadCount={unreadNotificationsCount}
          limit={notificationsLimit}
          offset={notificationsOffset}
          loading={notificationsLoading}
          error={notificationsError}
          unreadOnly={unreadOnlyFilter}
          typeFilter={notificationTypeFilter}
          severityFilter={notificationSeverityFilter}
          selectedNotification={selectedNotification}
          detailLoading={notificationDetailLoading}
          detailError={notificationDetailError}
          markingId={markingNotificationId}
          markingAll={markingAllNotifications}
          onUnreadOnlyChange={(val) => {
            setUnreadOnlyFilter(val);
            setNotificationsOffset(0);
          }}
          onTypeFilterChange={(val) => {
            setNotificationTypeFilter(val);
            setNotificationsOffset(0);
          }}
          onSeverityFilterChange={(val) => {
            setNotificationSeverityFilter(val);
            setNotificationsOffset(0);
          }}
          onPageChange={setNotificationsOffset}
          onRefresh={() => {
            void loadOverview();
            void loadNotifications();
          }}
          onSelectNotification={(item) => void handleSelectNotification(item)}
          onMarkRead={(id) => void handleMarkNotificationRead(id)}
          onMarkAllRead={() => void handleMarkAllNotificationsRead()}
          onOpenApprovalRequest={handleOpenRequestFromSubView}
        />
      )}
    </div>
  );
}

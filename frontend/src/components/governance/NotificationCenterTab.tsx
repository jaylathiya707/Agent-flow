import type { GovernanceNotificationItem } from "../../types/api";
import { NotificationTypeBadge } from "./governanceBadges";
import { formatGovernanceTimestamp, sanitizeDisplayText } from "./governanceHelpers";

interface NotificationCenterTabProps {
  notifications: GovernanceNotificationItem[];
  total: number;
  unreadCount: number;
  limit: number;
  offset: number;
  loading: boolean;
  error: string | null;
  unreadOnly: boolean;
  typeFilter: string;
  severityFilter: string;
  selectedNotification: GovernanceNotificationItem | null;
  detailLoading: boolean;
  detailError: string | null;
  markingId: string | null;
  markingAll: boolean;
  onUnreadOnlyChange: (value: boolean) => void;
  onTypeFilterChange: (value: string) => void;
  onSeverityFilterChange: (value: string) => void;
  onPageChange: (nextOffset: number) => void;
  onRefresh: () => void;
  onSelectNotification: (notification: GovernanceNotificationItem) => void;
  onMarkRead: (notificationId: string) => void;
  onMarkAllRead: () => void;
  onOpenApprovalRequest?: (requestId: string) => void;
}

export function NotificationCenterTab({
  notifications,
  total,
  unreadCount,
  limit,
  offset,
  loading,
  error,
  unreadOnly,
  typeFilter,
  severityFilter,
  selectedNotification,
  detailLoading,
  detailError,
  markingId,
  markingAll,
  onUnreadOnlyChange,
  onTypeFilterChange,
  onSeverityFilterChange,
  onPageChange,
  onRefresh,
  onSelectNotification,
  onMarkRead,
  onMarkAllRead,
  onOpenApprovalRequest,
}: NotificationCenterTabProps) {
  const currentPage = Math.floor(offset / Math.max(limit, 1)) + 1;
  const totalPages = Math.max(1, Math.ceil(total / Math.max(limit, 1)));
  const hasPrev = offset > 0;
  const hasNext = offset + notifications.length < total;

  return (
    <div className="space-y-4">
      {/* Controls bar */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/60 p-4">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div className="flex flex-wrap items-end gap-3">
            <div>
              <label
                htmlFor="notif-type-filter"
                className="block text-[11px] font-medium text-slate-400 mb-1"
              >
                Notification Type
              </label>
              <select
                id="notif-type-filter"
                value={typeFilter}
                onChange={(e) => onTypeFilterChange(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none focus:ring-2 focus:ring-indigo-500"
              >
                <option value="">All Types</option>
                <option value="APPROVAL_REQUIRED">Action Required</option>
                <option value="APPROVAL_EXPIRING_SOON">Expiring Soon</option>
                <option value="APPROVAL_EXPIRED">Expired</option>
                <option value="APPROVAL_DECIDED">Decision Recorded</option>
              </select>
            </div>

            <div>
              <label
                htmlFor="notif-severity-filter"
                className="block text-[11px] font-medium text-slate-400 mb-1"
              >
                Severity
              </label>
              <select
                id="notif-severity-filter"
                value={severityFilter}
                onChange={(e) => onSeverityFilterChange(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none focus:ring-2 focus:ring-indigo-500"
              >
                <option value="">All Severities</option>
                <option value="INFO">INFO</option>
                <option value="WARNING">WARNING</option>
                <option value="CRITICAL">CRITICAL</option>
              </select>
            </div>

            <label className="inline-flex items-center gap-2 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-1.5 text-xs text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={unreadOnly}
                onChange={(e) => onUnreadOnlyChange(e.target.checked)}
                className="rounded border-slate-600 bg-slate-900 text-indigo-600 focus:ring-indigo-500"
              />
              Unread only ({unreadCount})
            </label>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onRefresh}
              disabled={loading}
              className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50 transition-colors cursor-pointer"
            >
              {loading ? "Loading..." : "Refresh"}
            </button>
            <button
              type="button"
              onClick={onMarkAllRead}
              disabled={markingAll || unreadCount === 0}
              className="rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50 transition-colors cursor-pointer"
            >
              {markingAll ? "Marking..." : "Mark All Read"}
            </button>
          </div>
        </div>
      </section>

      {error && (
        <div
          role="alert"
          className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs text-rose-200"
        >
          {error}
        </div>
      )}

      {/* Split List & Inspector */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
        <div className="lg:col-span-7 rounded-2xl border border-slate-800 bg-slate-900/60 overflow-hidden">
          <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
            <h3 className="text-sm font-semibold text-white">
              Notifications ({total} • {unreadCount} unread)
            </h3>
            <span className="text-xs text-slate-400">
              Page {currentPage} of {totalPages}
            </span>
          </div>

          {loading && notifications.length === 0 ? (
            <div className="p-8 text-center text-xs text-slate-400">Loading notifications...</div>
          ) : notifications.length === 0 ? (
            <div className="p-8 text-center text-xs text-slate-400">
              No governance notifications match the current filters.
            </div>
          ) : (
            <div className="divide-y divide-slate-800/80">
              {notifications.map((item) => {
                const isSelected = selectedNotification?.id === item.id;
                const safeTitle = sanitizeDisplayText(item.title);
                const safeMessage = sanitizeDisplayText(item.message);
                return (
                  <div
                    key={item.id}
                    className={`p-3.5 transition-colors ${
                      isSelected
                        ? "bg-indigo-950/25 border-l-2 border-l-indigo-500"
                        : !item.is_read
                          ? "bg-amber-500/5 border-l-2 border-l-amber-400"
                          : "hover:bg-slate-950/30"
                    }`}
                  >
                    <div className="flex items-start justify-between gap-3">
                      <button
                        type="button"
                        onClick={() => onSelectNotification(item)}
                        className="text-left flex-1 space-y-1 cursor-pointer focus:outline-none"
                      >
                        <div className="flex flex-wrap items-center gap-2">
                          {!item.is_read && (
                            <span
                              className="h-2 w-2 rounded-full bg-amber-400"
                              aria-label="Unread notification"
                            />
                          )}
                          <NotificationTypeBadge type={item.notification_type} />
                          <span className="text-[11px] font-mono text-slate-400 uppercase">
                            {item.severity}
                          </span>
                          <span className="text-[11px] text-slate-500">
                            {formatGovernanceTimestamp(item.created_at)}
                          </span>
                        </div>
                        <p
                          className={`text-xs ${
                            item.is_read ? "font-medium text-slate-200" : "font-semibold text-white"
                          }`}
                        >
                          {safeTitle}
                        </p>
                        <p className="text-xs text-slate-400 line-clamp-2">{safeMessage}</p>
                      </button>

                      {!item.is_read && (
                        <button
                          type="button"
                          disabled={markingId === item.id}
                          onClick={() => onMarkRead(item.id)}
                          className="shrink-0 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50 cursor-pointer"
                        >
                          {markingId === item.id ? "Marking..." : "Mark Read"}
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          <div className="flex items-center justify-between border-t border-slate-800 px-4 py-3 text-xs text-slate-400">
            <span>
              Showing {notifications.length === 0 ? 0 : offset + 1}–{offset + notifications.length}{" "}
              of {total}
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={!hasPrev || loading}
                onClick={() => onPageChange(Math.max(0, offset - limit))}
                className="rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1 text-slate-200 hover:bg-slate-700 disabled:opacity-40 cursor-pointer"
              >
                Previous
              </button>
              <button
                type="button"
                disabled={!hasNext || loading}
                onClick={() => onPageChange(offset + limit)}
                className="rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1 text-slate-200 hover:bg-slate-700 disabled:opacity-40 cursor-pointer"
              >
                Next
              </button>
            </div>
          </div>
        </div>

        {/* Notification Detail Panel */}
        <section className="lg:col-span-5 rounded-2xl border border-slate-800 bg-slate-900/60 p-5">
          {!selectedNotification ? (
            <div className="py-10 text-center text-xs text-slate-400">
              Select a notification to read its sanitized details and navigate to any linked approval
              request.
            </div>
          ) : (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <NotificationTypeBadge type={selectedNotification.notification_type} />
                <span
                  className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${
                    selectedNotification.is_read
                      ? "border-slate-700 bg-slate-800 text-slate-400"
                      : "border-amber-500/30 bg-amber-500/15 text-amber-300"
                  }`}
                >
                  {selectedNotification.is_read ? "Read" : "Unread"}
                </span>
              </div>

              {detailLoading && (
                <p className="text-xs text-indigo-300">Loading notification detail...</p>
              )}
              {detailError && (
                <div
                  role="alert"
                  className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200"
                >
                  {detailError}
                </div>
              )}

              <div>
                <h4 className="text-sm font-semibold text-white">
                  {sanitizeDisplayText(selectedNotification.title)}
                </h4>
                <p className="mt-2 rounded-xl border border-slate-800 bg-slate-950/60 p-3 text-xs text-slate-200 leading-relaxed">
                  {sanitizeDisplayText(selectedNotification.message)}
                </p>
              </div>

              <dl className="grid grid-cols-2 gap-3 text-xs">
                <div>
                  <dt className="text-[11px] text-slate-400">Severity</dt>
                  <dd className="mt-0.5 text-slate-200 font-medium">
                    {selectedNotification.severity}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] text-slate-400">Created</dt>
                  <dd className="mt-0.5 text-slate-300">
                    {formatGovernanceTimestamp(selectedNotification.created_at)}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] text-slate-400">Read At</dt>
                  <dd className="mt-0.5 text-slate-300">
                    {formatGovernanceTimestamp(selectedNotification.read_at)}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] text-slate-400">Notification ID</dt>
                  <dd className="mt-0.5 font-mono text-[11px] text-slate-400">
                    {selectedNotification.id.slice(0, 12)}…
                  </dd>
                </div>
              </dl>

              <div className="flex flex-wrap items-center justify-end gap-2 pt-2 border-t border-slate-800">
                {!selectedNotification.is_read && (
                  <button
                    type="button"
                    disabled={markingId === selectedNotification.id}
                    onClick={() => onMarkRead(selectedNotification.id)}
                    className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50 cursor-pointer"
                  >
                    {markingId === selectedNotification.id ? "Marking..." : "Mark Read"}
                  </button>
                )}
                {selectedNotification.approval_request_id && onOpenApprovalRequest && (
                  <button
                    type="button"
                    onClick={() =>
                      onOpenApprovalRequest(selectedNotification.approval_request_id!)
                    }
                    className="rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 transition-colors cursor-pointer"
                  >
                    Open Approval Request
                  </button>
                )}
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

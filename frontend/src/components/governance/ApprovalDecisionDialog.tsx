import { useEffect, useState } from "react";
import type { ApprovalRequestItem } from "../../types/api";
import { ApprovalStatusBadge, EntityTypeBadge, RiskBadge } from "./governanceBadges";
import { describeApprovalRequestTitle, validateDecisionComment } from "./governanceHelpers";

interface ApprovalDecisionDialogProps {
  open: boolean;
  mode: "approve" | "reject";
  request: ApprovalRequestItem | null;
  submitting: boolean;
  serverError: string | null;
  onConfirm: (comment: string) => Promise<void>;
  onCancel: () => void;
}

export function ApprovalDecisionDialog({
  open,
  mode,
  request,
  submitting,
  serverError,
  onConfirm,
  onCancel,
}: ApprovalDecisionDialogProps) {
  const [comment, setComment] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setComment("");
      setLocalError(null);
    }
  }, [open, mode, request?.id]);

  useEffect(() => {
    if (!open || submitting) {
      return;
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onCancel();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, submitting, onCancel]);

  if (!open || !request) {
    return null;
  }

  const commentCheck = validateDecisionComment(request, mode, comment);
  const displayError = localError || serverError;

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (submitting) {
      return;
    }
    const check = validateDecisionComment(request, mode, comment);
    if (!check.valid) {
      setLocalError(check.error);
      return;
    }
    setLocalError(null);
    await onConfirm(comment.trim());
  };

  const isApprove = mode === "approve";

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-labelledby="gov-decision-dialog-title"
    >
      <form
        onSubmit={(e) => void handleSubmit(e)}
        className="w-full max-w-lg rounded-2xl border border-slate-800 bg-slate-900 p-6 shadow-2xl space-y-5"
      >
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <EntityTypeBadge entityType={request.entity_type} />
            <RiskBadge risk={request.risk_level} />
            <ApprovalStatusBadge status={request.status} />
          </div>
          <h3 id="gov-decision-dialog-title" className="text-lg font-semibold text-white">
            {isApprove ? "Confirm Human Approval" : "Confirm Rejection"}
          </h3>
          <p className="text-sm text-slate-300 leading-relaxed">
            {isApprove
              ? "Approving authorizes this server-verified specification to execute once under active safety and hash integrity checks."
              : "Rejecting permanently blocks execution of this request and records your reason in the immutable audit trail."}
          </p>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3.5 space-y-1.5 text-xs">
          <p className="font-medium text-white">{describeApprovalRequestTitle(request)}</p>
          <p className="text-slate-400">
            Requested by <span className="text-slate-200">{request.requested_by_agent}</span> •
            Risk Score <span className="text-slate-200">{request.risk_score}/100</span>
          </p>
        </div>

        <div className="space-y-1.5">
          <label
            htmlFor="gov-decision-comment"
            className="block text-xs font-medium text-slate-200"
          >
            {isApprove ? "Approval Comment" : "Rejection Reason"}{" "}
            {commentCheck.required ? (
              <span className="text-rose-400">* Required by policy</span>
            ) : (
              <span className="text-slate-400">(optional)</span>
            )}
          </label>
          <textarea
            id="gov-decision-comment"
            rows={3}
            maxLength={2000}
            value={comment}
            disabled={submitting}
            onChange={(e) => {
              setComment(e.target.value);
              if (localError) {
                setLocalError(null);
              }
            }}
            placeholder={
              isApprove
                ? "Document why this action is safe to authorize..."
                : "Explain why this request is rejected..."
            }
            className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3.5 py-2.5 text-sm text-slate-100 placeholder:text-slate-500 focus:border-indigo-500 focus:outline-none disabled:opacity-60"
          />
          <p className="text-[11px] text-slate-400">
            Comments are sanitized before persistence and recorded permanently in the governance audit log.
          </p>
        </div>

        {displayError && (
          <div
            role="alert"
            className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-3.5 py-2.5 text-xs text-rose-200"
          >
            {displayError}
          </div>
        )}

        <div className="flex items-center justify-end gap-3 pt-1">
          <button
            type="button"
            onClick={onCancel}
            disabled={submitting}
            className="rounded-lg border border-slate-700 bg-slate-800 px-4 py-2 text-sm font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50 cursor-pointer"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={submitting}
            className={`rounded-lg px-4 py-2 text-sm font-medium text-white disabled:opacity-50 cursor-pointer transition-colors ${
              isApprove
                ? "bg-emerald-600 hover:bg-emerald-500"
                : "bg-rose-600 hover:bg-rose-500"
            }`}
          >
            {submitting
              ? isApprove
                ? "Approving..."
                : "Rejecting..."
              : isApprove
                ? "Confirm Approval"
                : "Confirm Rejection"}
          </button>
        </div>
      </form>
    </div>
  );
}

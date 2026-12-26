"use client";
import { useState } from "react";
import { api, messageOf, money, riskFromText, type ApproveResult, type ReviewTask } from "../lib/api";
import type { Mode } from "./TopBar";
import { AlertIcon } from "./icons";

export type Outcome = { kind: "posted"; erpId: string; dup: boolean } | { kind: "rejected" };

export function ReviewQueue({
    mode,
    tasks,
    outcomes,
    reviewerKey,
    onReviewerKey,
    onLoad,
    onOutcome,
    loadError,
    loading,
}: {
    mode: Mode;
    tasks: ReviewTask[] | null;
    outcomes: Record<string, Outcome>;
    reviewerKey: string;
    onReviewerKey: (k: string) => void;
    onLoad: () => void;
    onOutcome: (taskId: string, o: Outcome) => void;
    loadError: string | null;
    loading: boolean;
}) {
    const [busy, setBusy] = useState<string | null>(null);
    const [error, setError] = useState<string | null>(null);
    const live = mode === "live";

    async function act(task: ReviewTask, action: "approve" | "reject") {
        setError(null);
        if (!live) {
            const n = Object.values(outcomes).filter((o) => o.kind === "posted").length + 2;
            onOutcome(
                task.task_id,
                action === "approve"
                    ? { kind: "posted", erpId: `MOCK-${String(n).padStart(6, "0")}`, dup: false }
                    : { kind: "rejected" },
            );
            return;
        }
        setBusy(task.task_id);
        try {
            const res = await api<ApproveResult>(`/api/review-queue/${action}`, {
                method: "POST",
                headers: { "Content-Type": "application/json", "X-Reviewer-Key": reviewerKey },
                body: JSON.stringify({ task_id: task.task_id }),
            });
            onOutcome(
                task.task_id,
                action === "approve"
                    ? { kind: "posted", erpId: res.erp_id ?? "posted", dup: !!res.duplicate_write_prevented }
                    : { kind: "rejected" },
            );
        } catch (e) {
            setError(`${task.task_id}: ${messageOf(e)}`);
        } finally {
            setBusy(null);
        }
    }

    return (
        <section aria-labelledby="queue-title">
            <h2 className="h2" id="queue-title">
                Invoices waiting for a person
            </h2>
            <p className="muted" style={{ marginTop: 0, maxWidth: "70ch" }}>
                {live
                    ? "Approving posts the invoice to the ERP. The write is idempotent, so approving twice never posts twice."
                    : "Sample data: the four escalated sample invoices. Approve and Reject change only this page."}
            </p>

            {live && (
                <form
                    className="queue-tools"
                    onSubmit={(e) => {
                        e.preventDefault();
                        onLoad();
                    }}
                >
                    <label>
                        Reviewer key
                        <input
                            className="field"
                            type="password"
                            autoComplete="off"
                            value={reviewerKey}
                            onChange={(e) => onReviewerKey(e.target.value)}
                            placeholder="From REVIEWER_KEYS in .env"
                            style={{ width: 280 }}
                        />
                    </label>
                    <button type="submit" className="btn" disabled={!reviewerKey || loading}>
                        {loading ? "Loading…" : tasks ? "Refresh queue" : "Load queue"}
                    </button>
                </form>
            )}

            {(error || loadError) && (
                <p className="error" role="alert" style={{ marginBottom: 16 }}>
                    <AlertIcon />
                    {error ?? loadError}
                </p>
            )}

            {tasks && tasks.length === 0 && (
                <div className="empty">
                    <b>Nothing waiting.</b>
                    <p className="muted">
                        Invoices the agent escalates land here. Process the quantity mismatch or prompt injection
                        sample to see one arrive.
                    </p>
                </div>
            )}

            {tasks && tasks.length > 0 && (
                <table className="queue">
                    <thead>
                        <tr>
                            <th scope="col">Vendor</th>
                            <th scope="col">Invoice</th>
                            <th scope="col">PO</th>
                            <th scope="col" className="num">
                                Total
                            </th>
                            <th scope="col">Risk</th>
                            <th scope="col">Why it was escalated</th>
                            <th scope="col">
                                <span className="sr-only">Decision</span>
                            </th>
                        </tr>
                    </thead>
                    <tbody>
                        {tasks.map((t) => {
                            const risk = riskFromText(t.reason);
                            const o = outcomes[t.task_id];
                            return (
                                <tr key={t.task_id}>
                                    <td>
                                        <b>{t.vendor_name}</b>
                                        <div className="muted">{t.task_id}</div>
                                    </td>
                                    <td>{t.invoice_number}</td>
                                    <td>{t.po_number ?? (live && t.po_number === undefined ? "Not recorded" : "None")}</td>
                                    <td className="num">{money.format(t.grand_total)}</td>
                                    <td>
                                        <span className={`risk risk-${risk}`}>{risk}</span>
                                    </td>
                                    <td className="reason">
                                        {t.reason}
                                        {t.clarification && (
                                            <details className="draft">
                                                <summary>Drafted vendor message (not sent)</summary>
                                                <p className="draft-subject">{t.clarification.subject}</p>
                                                <pre className="draft-body">{t.clarification.body}</pre>
                                                {t.clarification.agent_note && (
                                                    <p className="muted">Agent&rsquo;s note: {t.clarification.agent_note}</p>
                                                )}
                                            </details>
                                        )}
                                    </td>
                                    <td>
                                        {o ? (
                                            <span
                                                className={`outcome outcome-${o.kind}`}
                                                role="status"
                                            >
                                                {o.kind === "posted"
                                                    ? o.dup
                                                        ? `Already posted as ${o.erpId}`
                                                        : `Posted as ${o.erpId}`
                                                    : "Rejected"}
                                            </span>
                                        ) : (
                                            <div className="acts">
                                                <button
                                                    type="button"
                                                    className="btn btn-sm"
                                                    disabled={busy !== null}
                                                    onClick={() => act(t, "approve")}
                                                    aria-label={`Approve and post ${t.invoice_number} from ${t.vendor_name}`}
                                                >
                                                    {busy === t.task_id ? "Posting…" : "Approve and post"}
                                                </button>
                                                <button
                                                    type="button"
                                                    className="btn btn-sm btn-quiet"
                                                    disabled={busy !== null}
                                                    onClick={() => act(t, "reject")}
                                                    aria-label={`Reject ${t.invoice_number} from ${t.vendor_name}`}
                                                >
                                                    Reject
                                                </button>
                                            </div>
                                        )}
                                    </td>
                                </tr>
                            );
                        })}
                    </tbody>
                </table>
            )}
        </section>
    );
}

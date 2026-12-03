"use client";
import { useState } from "react";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8015";

type Tab = "process" | "policy" | "review";

type TraceStep =
    | { type: "tool_call"; name: string; args: Record<string, unknown> }
    | { type: "tool_result"; name: string; result: unknown };

type ProcessResult = { summary: string; trace: TraceStep[] };

type Citation = { doc_title: string; version: string; heading: string };
type PolicyAnswer = { answer: string; citations: Citation[] };

type ReviewTask = {
    task_id: string;
    vendor_name: string;
    invoice_number: string;
    grand_total: number;
    reason: string;
    status: string;
};

/** fetch() that turns network failures and API errors into readable messages. */
async function api<T>(path: string, init?: RequestInit): Promise<T> {
    let res: Response;
    try {
        res = await fetch(`${API_URL}${path}`, init);
    } catch {
        throw new Error(`Can't reach the API at ${API_URL}. Is the backend running?`);
    }
    if (!res.ok) {
        let detail = `Request failed (${res.status})`;
        try {
            const body = await res.json();
            if (typeof body.detail === "string") detail = body.detail;
        } catch {}
        throw new Error(detail);
    }
    return res.json() as Promise<T>;
}

function messageOf(e: unknown): string {
    return e instanceof Error ? e.message : "Something went wrong";
}

const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });

export default function Home() {
    const [tab, setTab] = useState<Tab>("process");
    // Lives here, not in the Review tab, so switching tabs doesn't forget it.
    // Held in memory only (never in the page bundle or storage); re-entered after a reload.
    const [reviewerKey, setReviewerKey] = useState("");

    return (
        <main className="min-h-screen bg-neutral-950 text-neutral-100 p-8">
            <h1 className="text-2xl font-semibold mb-2">Invoice-to-ERP AI Agent</h1>
            <p className="text-neutral-400 mb-6 max-w-2xl text-sm">
                Multi-agent invoice processing: Gemini vision extraction → validation → PO/GRN
                matching → policy RAG → risk assessment → tool-calling approval routing.
            </p>

            <div className="flex gap-2 border-b border-neutral-800 mb-6" role="tablist">
                {(["process", "policy", "review"] as Tab[]).map((t) => (
                    <button
                        key={t}
                        role="tab"
                        aria-selected={tab === t}
                        onClick={() => setTab(t)}
                        className={`px-4 py-2 text-sm font-medium border-b-2 -mb-px ${tab === t ? "border-orange-500 text-orange-400" : "border-transparent text-neutral-400"
                            }`}
                    >
                        {t === "process" ? "Process Invoice" : t === "policy" ? "Ask Policy" : "Review Queue"}
                    </button>
                ))}
            </div>

            {tab === "process" && <ProcessInvoice />}
            {tab === "policy" && <AskPolicy />}
            {tab === "review" && <ReviewQueue reviewerKey={reviewerKey} onReviewerKey={setReviewerKey} />}
        </main>
    );
}

function ProcessInvoice() {
    const [file, setFile] = useState<File | null>(null);
    const [loading, setLoading] = useState(false);
    const [result, setResult] = useState<ProcessResult | null>(null);
    const [error, setError] = useState("");

    async function handleProcess() {
        if (!file) return;
        setLoading(true);
        setError("");
        setResult(null);
        try {
            const formData = new FormData();
            formData.append("file", file);
            setResult(await api<ProcessResult>("/api/process-invoice", { method: "POST", body: formData }));
        } catch (e) {
            setError(messageOf(e));
        } finally {
            setLoading(false);
        }
    }

    return (
        <div className="max-w-3xl">
            <input
                type="file"
                accept=".png,.jpg,.jpeg,.webp"
                aria-label="Invoice image"
                onChange={(e) => setFile(e.target.files?.[0] ?? null)}
                className="block mb-4 text-sm"
            />
            <button
                onClick={handleProcess}
                disabled={!file || loading}
                className="bg-orange-600 hover:bg-orange-500 disabled:opacity-40 disabled:cursor-not-allowed px-4 py-2 rounded-md font-medium text-sm"
            >
                {loading ? "Processing… (usually 15-30s)" : "Process"}
            </button>

            {error && <p role="alert" className="text-red-400 mt-4 text-sm">{error}</p>}

            {result && (
                <div className="mt-6 space-y-4">
                    <div className="bg-neutral-900 border border-neutral-800 rounded-md p-4 whitespace-pre-wrap text-sm">
                        {result.summary}
                    </div>
                    <details className="bg-neutral-900 border border-neutral-800 rounded-md p-4">
                        <summary className="cursor-pointer text-sm text-neutral-400">
                            Agent trace ({result.trace.length} steps)
                        </summary>
                        <pre className="text-xs mt-3 overflow-x-auto">{JSON.stringify(result.trace, null, 2)}</pre>
                    </details>
                </div>
            )}
        </div>
    );
}

function AskPolicy() {
    const [question, setQuestion] = useState("");
    const [loading, setLoading] = useState(false);
    const [answer, setAnswer] = useState<PolicyAnswer | null>(null);
    const [error, setError] = useState("");

    async function handleAsk() {
        if (!question.trim()) return;
        setLoading(true);
        setAnswer(null);
        setError("");
        try {
            setAnswer(await api<PolicyAnswer>("/api/ask-policy", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ question }),
            }));
        } catch (e) {
            setError(messageOf(e));
        } finally {
            setLoading(false);
        }
    }

    return (
        <div className="max-w-3xl">
            <textarea
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                placeholder="e.g. What happens if an invoice has no purchase order number?"
                aria-label="Policy question"
                rows={3}
                className="w-full bg-neutral-900 border border-neutral-800 rounded-md p-3 text-sm mb-4"
            />
            <button
                onClick={handleAsk}
                disabled={loading || !question.trim()}
                className="bg-orange-600 hover:bg-orange-500 disabled:opacity-40 disabled:cursor-not-allowed px-4 py-2 rounded-md font-medium text-sm"
            >
                {loading ? "Asking…" : "Ask"}
            </button>

            {error && <p role="alert" className="text-red-400 mt-4 text-sm">{error}</p>}

            {answer && (
                <div className="mt-6 bg-neutral-900 border border-neutral-800 rounded-md p-4 text-sm space-y-3">
                    <p>{answer.answer}</p>
                    {answer.citations.length > 0 && (
                        <div className="text-xs text-neutral-400 space-y-1">
                            <p className="font-medium text-neutral-300">Sources:</p>
                            {answer.citations.map((c, i) => (
                                <p key={i}>• {c.doc_title} — {c.heading}</p>
                            ))}
                        </div>
                    )}
                </div>
            )}
        </div>
    );
}

function ReviewQueue({ reviewerKey, onReviewerKey }: { reviewerKey: string; onReviewerKey: (key: string) => void }) {
    const [tasks, setTasks] = useState<ReviewTask[] | null>(null);
    const [status, setStatus] = useState(reviewerKey ? "" : "Enter your reviewer key to see the queue.");
    const [isError, setIsError] = useState(false);
    const [busyTask, setBusyTask] = useState<string | null>(null);
    const [keyDraft, setKeyDraft] = useState(reviewerKey);

    function show(message: string, error = false) {
        setStatus(message);
        setIsError(error);
    }

    async function refresh(key = reviewerKey) {
        if (!key) {
            setTasks(null);
            show("Enter your reviewer key to see the queue.");
            return;
        }
        try {
            setTasks(await api<ReviewTask[]>("/api/review-queue", { headers: { "X-Reviewer-Key": key } }));
            show("");
        } catch (e) {
            setTasks(null);
            show(messageOf(e), true);
        }
    }

    function submitKey() {
        const key = keyDraft.trim();
        onReviewerKey(key);
        refresh(key);
    }

    async function act(task: ReviewTask, action: "approve" | "reject") {
        setBusyTask(task.task_id);
        try {
            const body = await api<{ status: string; erp_id?: string }>(`/api/review-queue/${action}`, {
                method: "POST",
                headers: { "Content-Type": "application/json", "X-Reviewer-Key": reviewerKey },
                body: JSON.stringify({ task_id: task.task_id }),
            });
            await refresh();
            show(action === "approve"
                ? `Approved ${task.invoice_number} from ${task.vendor_name}; posted to ERP as ${body.erp_id}.`
                : `Rejected ${task.invoice_number} from ${task.vendor_name}.`);
        } catch (e) {
            show(messageOf(e), true);
        } finally {
            setBusyTask(null);
        }
    }

    return (
        <div className="max-w-5xl">
            <form
                className="flex gap-3 items-center mb-4"
                onSubmit={(e) => { e.preventDefault(); submitKey(); }}
            >
                <input
                    type="password"
                    value={keyDraft}
                    onChange={(e) => setKeyDraft(e.target.value)}
                    aria-label="Reviewer key"
                    placeholder="Reviewer key (from REVIEWER_KEYS in the server's .env)"
                    autoComplete="off"
                    className="bg-neutral-900 border border-neutral-800 rounded-md px-3 py-2 text-sm flex-1"
                />
                <button type="submit" className="bg-neutral-800 hover:bg-neutral-700 px-4 py-2 rounded-md text-sm font-medium">
                    {tasks ? "Refresh" : "Show queue"}
                </button>
            </form>

            {status && (
                <p role={isError ? "alert" : "status"} className={`text-sm mb-4 ${isError ? "text-red-400" : "text-neutral-400"}`}>
                    {status}
                </p>
            )}

            {tasks && (
                <div className="overflow-x-auto border border-neutral-800 rounded-md">
                    <table className="w-full text-sm">
                        <thead className="bg-neutral-900 text-left">
                            <tr>
                                <th className="p-3">Vendor</th>
                                <th className="p-3">Invoice #</th>
                                <th className="p-3 text-right">Amount</th>
                                <th className="p-3">Reason</th>
                                <th className="p-3"><span className="sr-only">Actions</span></th>
                            </tr>
                        </thead>
                        <tbody>
                            {tasks.map((t) => (
                                <tr key={t.task_id} className="border-t border-neutral-800 align-top">
                                    <td className="p-3">{t.vendor_name}</td>
                                    <td className="p-3">
                                        {t.invoice_number}
                                        <div className="font-mono text-xs text-neutral-500">{t.task_id}</div>
                                    </td>
                                    <td className="p-3 text-right tabular-nums">{money.format(t.grand_total)}</td>
                                    <td className="p-3 text-neutral-400 text-xs max-w-sm">{t.reason}</td>
                                    <td className="p-3">
                                        <div className="flex gap-2 justify-end">
                                            <button
                                                onClick={() => act(t, "approve")}
                                                disabled={busyTask !== null}
                                                aria-label={`Approve ${t.invoice_number}`}
                                                className="bg-orange-600 hover:bg-orange-500 disabled:opacity-40 px-3 py-1.5 rounded-md text-xs font-medium"
                                            >
                                                {busyTask === t.task_id ? "…" : "Approve"}
                                            </button>
                                            <button
                                                onClick={() => act(t, "reject")}
                                                disabled={busyTask !== null}
                                                aria-label={`Reject ${t.invoice_number}`}
                                                className="bg-red-700 hover:bg-red-600 disabled:opacity-40 px-3 py-1.5 rounded-md text-xs font-medium"
                                            >
                                                Reject
                                            </button>
                                        </div>
                                    </td>
                                </tr>
                            ))}
                            {tasks.length === 0 && (
                                <tr><td colSpan={5} className="p-3 text-neutral-500 text-center">No pending reviews</td></tr>
                            )}
                        </tbody>
                    </table>
                </div>
            )}
        </div>
    );
}

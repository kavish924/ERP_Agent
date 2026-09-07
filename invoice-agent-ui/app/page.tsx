"use client";
import { useEffect, useState } from "react";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8015";

type Tab = "process" | "policy" | "review";

export default function Home() {
    const [tab, setTab] = useState<Tab>("process");

    return (
        <main className="min-h-screen bg-neutral-950 text-neutral-100 p-8">
            <h1 className="text-2xl font-semibold mb-2">Invoice-to-ERP AI Agent</h1>
            <p className="text-neutral-400 mb-6 max-w-2xl text-sm">
                Multi-agent invoice processing: Gemini vision extraction → validation → PO/GRN
                matching → policy RAG → risk assessment → tool-calling approval routing.
            </p>

            <div className="flex gap-2 border-b border-neutral-800 mb-6">
                {(["process", "policy", "review"] as Tab[]).map((t) => (
                    <button
                        key={t}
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
            {tab === "review" && <ReviewQueue />}
        </main>
    );
}

function ProcessInvoice() {
    const [file, setFile] = useState<File | null>(null);
    const [loading, setLoading] = useState(false);
    const [result, setResult] = useState<any>(null);
    const [error, setError] = useState("");

    async function handleProcess() {
        if (!file) return;
        setLoading(true);
        setError("");
        setResult(null);
        try {
            const formData = new FormData();
            formData.append("file", file);
            const res = await fetch(`${API_URL}/api/process-invoice`, { method: "POST", body: formData });
            if (!res.ok) throw new Error(`Request failed: ${res.status}`);
            setResult(await res.json());
        } catch (e: any) {
            setError(e.message || "Something went wrong");
        } finally {
            setLoading(false);
        }
    }

    return (
        <div className="max-w-3xl">
            <input
                type="file"
                accept="image/*"
                onChange={(e) => {
                    const f = e.target.files?.[0] || null;
                    console.log("File selected:", f);
                    setFile(f);
                }}
                className="block mb-4 text-sm"
            />
            <button
                onClick={handleProcess}
                disabled={!file || loading}
                className="bg-orange-600 hover:bg-orange-500 disabled:opacity-40 disabled:cursor-not-allowed px-4 py-2 rounded-md font-medium text-sm"
            >
                {loading ? "Processing… (usually 15-30s)" : "Process"}
            </button>

            {error && <p className="text-red-400 mt-4 text-sm">{error}</p>}

            {result && (
                <div className="mt-6 space-y-4">
                    <div className="bg-neutral-900 border border-neutral-800 rounded-md p-4 whitespace-pre-wrap text-sm">
                        {result.summary}
                    </div>
                    <details className="bg-neutral-900 border border-neutral-800 rounded-md p-4">
                        <summary className="cursor-pointer text-sm text-neutral-400">
                            Agent trace ({result.trace?.length ?? 0} steps)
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
    const [answer, setAnswer] = useState<any>(null);

    async function handleAsk() {
        if (!question.trim()) return;
        setLoading(true);
        setAnswer(null);
        try {
            const res = await fetch(`${API_URL}/api/ask-policy`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ question }),
            });
            setAnswer(await res.json());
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
                rows={3}
                className="w-full bg-neutral-900 border border-neutral-800 rounded-md p-3 text-sm mb-4"
            />
            <button
                onClick={handleAsk}
                disabled={loading}
                className="bg-orange-600 hover:bg-orange-500 disabled:opacity-40 px-4 py-2 rounded-md font-medium text-sm"
            >
                {loading ? "Asking…" : "Ask"}
            </button>

            {answer && (
                <div className="mt-6 bg-neutral-900 border border-neutral-800 rounded-md p-4 text-sm space-y-3">
                    <p>{answer.answer}</p>
                    {answer.citations?.length > 0 && (
                        <div className="text-xs text-neutral-400 space-y-1">
                            <p className="font-medium text-neutral-300">Sources:</p>
                            {answer.citations.map((c: any, i: number) => (
                                <p key={i}>• {c.doc_title} — {c.heading}</p>
                            ))}
                        </div>
                    )}
                </div>
            )}
        </div>
    );
}

function ReviewQueue() {
    const [tasks, setTasks] = useState<any[]>([]);
    const [taskId, setTaskId] = useState("");
    const [status, setStatus] = useState("");

    async function refresh() {
        const res = await fetch(`${API_URL}/api/review-queue`);
        setTasks(await res.json());
    }

    useEffect(() => {
        refresh();
    }, []);

    async function act(action: "approve" | "reject") {
        if (!taskId.trim()) return;
        const res = await fetch(`${API_URL}/api/review-queue/${action}`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ task_id: taskId }),
        });
        if (res.ok) {
            setStatus(`${action === "approve" ? "Approved" : "Rejected"} ${taskId}`);
            setTaskId("");
            refresh();
        } else {
            setStatus(`Task ${taskId} not found`);
        }
    }

    return (
        <div className="max-w-4xl">
            <div className="overflow-x-auto border border-neutral-800 rounded-md mb-4">
                <table className="w-full text-sm">
                    <thead className="bg-neutral-900 text-left">
                        <tr>
                            <th className="p-3">Task ID</th>
                            <th className="p-3">Vendor</th>
                            <th className="p-3">Invoice #</th>
                            <th className="p-3">Amount</th>
                            <th className="p-3">Reason</th>
                        </tr>
                    </thead>
                    <tbody>
                        {tasks.map((t) => (
                            <tr key={t.task_id} className="border-t border-neutral-800">
                                <td className="p-3 font-mono text-xs">{t.task_id}</td>
                                <td className="p-3">{t.vendor_name}</td>
                                <td className="p-3">{t.invoice_number}</td>
                                <td className="p-3">${t.grand_total}</td>
                                <td className="p-3 text-neutral-400 text-xs">{t.reason}</td>
                            </tr>
                        ))}
                        {tasks.length === 0 && (
                            <tr><td colSpan={5} className="p-3 text-neutral-500 text-center">No pending reviews</td></tr>
                        )}
                    </tbody>
                </table>
            </div>
            <button onClick={refresh} className="text-sm text-neutral-400 underline mb-6">Refresh</button>

            <div className="flex gap-3 items-center">
                <input
                    value={taskId}
                    onChange={(e) => setTaskId(e.target.value)}
                    placeholder="REVIEW-xxxxxxxx"
                    className="bg-neutral-900 border border-neutral-800 rounded-md px-3 py-2 text-sm flex-1"
                />
                <button onClick={() => act("approve")} className="bg-orange-600 hover:bg-orange-500 px-4 py-2 rounded-md text-sm font-medium">Approve</button>
                <button onClick={() => act("reject")} className="bg-red-700 hover:bg-red-600 px-4 py-2 rounded-md text-sm font-medium">Reject</button>
            </div>
            {status && <p className="text-sm text-neutral-400 mt-3">{status}</p>}
        </div>
    );
}
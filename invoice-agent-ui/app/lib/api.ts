export const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8015";

export type TraceStep =
    | { type: "tool_call"; name: string; args: Record<string, unknown>; by?: "code" }
    | { type: "tool_result"; name: string; result: unknown; by?: "code" };

/** What one live run cost, as the server measured it. */
export type RunStats = {
    seconds: number;
    gemini_calls: number;
    input_tokens: number;
    output_tokens: number;
    cache_hits: number;
    tool_calls?: number;
    /** Set when a step, token or time budget stopped the agent. */
    budget_stop?: "steps" | "tokens" | "seconds" | null;
};

export type ProcessResult = {
    summary: string;
    trace: TraceStep[];
    /** Present on live runs: the run's trace in Jaeger / Cloud Trace, and its cost. */
    trace_id?: string;
    correlation_id?: string;
    stats?: RunStats;
    /** "agent" chooses its own checks; "pipeline" runs the fixed sequence. */
    mode?: "agent" | "pipeline";
};

export type Citation = { doc_title: string; version: string; heading: string };
export type PolicyAnswer = { answer: string; citations: Citation[] };

export type ReviewTask = {
    task_id: string;
    vendor_name: string;
    invoice_number: string;
    po_number?: string | null;
    grand_total: number;
    reason: string;
    status: string;
    /** A message the agent drafted for the vendor. Never sent by the app. */
    clarification?: { draft_id: string; subject: string; body: string; agent_note: string | null; missing: string[] } | null;
};

export type ApproveResult = { status: string; erp_id?: string; duplicate_write_prevented?: boolean };

export type Risk = "low" | "medium" | "high";

/** fetch() that turns network failures and API errors into readable messages. */
export async function api<T>(path: string, init?: RequestInit): Promise<T> {
    let res: Response;
    try {
        res = await fetch(`${API_URL}${path}`, init);
    } catch {
        throw new Error(`Can't reach the API at ${API_URL}. Start the backend, or switch to sample data.`);
    }
    if (!res.ok) {
        let detail = `The API answered ${res.status}.`;
        try {
            const body = await res.json();
            if (typeof body.detail === "string") detail = body.detail;
        } catch {}
        throw new Error(detail);
    }
    return res.json() as Promise<T>;
}

type JobError = { status: number; detail: string };
type JobState = {
    status: "queued" | "running" | "done" | "error";
    steps: TraceStep[];
    result: ProcessResult | null;
    error: JobError | null;
};

export type JobHandlers = {
    onStep: (step: TraceStep) => void;
    onDone: (result: ProcessResult) => void;
    onError: (message: string) => void;
};

/** Upload an invoice; the server answers with a job id at once and runs the agent in the background. */
export async function startJob(file: File): Promise<string> {
    const form = new FormData();
    form.append("file", file);
    const { job_id } = await api<{ job_id: string }>("/api/jobs", { method: "POST", body: form });
    return job_id;
}

/**
 * Follow a job: each tool call and result as it happens, then the final result.
 * Streams over server-sent events; if the stream drops before the end (a proxy
 * timeout, a network blip), it switches to polling and carries on from the last
 * step it delivered. Returns a function that stops watching.
 */
export function watchJob(jobId: string, on: JobHandlers): () => void {
    let delivered = 0;
    let stopped = false;
    let pollTimer: ReturnType<typeof setTimeout> | undefined;
    const source = new EventSource(`${API_URL}/api/jobs/${jobId}/events`);

    const stop = () => {
        stopped = true;
        source.close();
        if (pollTimer) clearTimeout(pollTimer);
    };
    const finish = (job: Pick<JobState, "status" | "result" | "error">) => {
        if (stopped) return;
        stop();
        if (job.status === "done" && job.result) on.onDone(job.result);
        else on.onError(job.error?.detail ?? "The agent couldn't finish this invoice. Try again.");
    };

    source.addEventListener("step", (e) => {
        delivered += 1;
        on.onStep(JSON.parse((e as MessageEvent).data));
    });
    source.addEventListener("done", (e) => finish({ status: "done", result: JSON.parse((e as MessageEvent).data), error: null }));
    // A named "error" event carries the job's error; a plain error event means the connection failed.
    source.addEventListener("error", (e) => {
        const data = (e as MessageEvent).data;
        if (typeof data === "string") {
            finish({ status: "error", result: null, error: JSON.parse(data) });
            return;
        }
        if (stopped) return;
        source.close();
        poll();
    });

    async function poll() {
        if (stopped) return;
        try {
            const job = await api<JobState>(`/api/jobs/${jobId}`);
            if (stopped) return;
            job.steps.slice(delivered).forEach((step) => on.onStep(step));
            delivered = job.steps.length;
            if (job.status === "done" || job.status === "error") {
                finish(job);
                return;
            }
        } catch (e) {
            if (stopped) return;
            stop();
            on.onError(messageOf(e));
            return;
        }
        pollTimer = setTimeout(poll, 2000);
    }

    return stop;
}

/** What the agent is doing, in words, judged from its latest step. */
export function activityOf(steps: TraceStep[]): string {
    const last = steps[steps.length - 1];
    if (!last) return "Agent starting";
    const doing: Record<string, [string, string]> = {
        extract_and_assess_invoice: ["Reading the invoice and checking each rule", "Choosing where to send it"],
        extract_invoice: ["Reading the invoice", "Deciding what to check"],
        validate_invoice: ["Checking the fields and arithmetic", "Deciding what to check next"],
        match_po_grn: ["Matching it to the PO and receipt", "Deciding what to check next"],
        check_duplicate_invoice: ["Checking for a duplicate", "Deciding what to check next"],
        assess_risk: ["Running every check together", "Choosing where to send it"],
        get_po_details: ["Looking up the purchase order", "Weighing what it found"],
        get_grn_details: ["Looking up the goods receipt", "Weighing what it found"],
        lookup_vendor_history: ["Looking up the vendor's history", "Weighing what it found"],
        request_vendor_clarification: ["Drafting a message to the vendor", "Choosing where to send it"],
        query_policy: ["Looking up the AP policy", "Choosing where to send it"],
        tool_post_to_erp: ["Asking code to post it to the ERP", "Writing the summary"],
        create_human_review_task: ["Sending it to the review desk", "Writing the summary"],
    };
    const [calling, after] = doing[last.name] ?? ["Working", "Working"];
    return last.type === "tool_call" ? calling : after;
}

export function messageOf(e: unknown): string {
    return e instanceof Error ? e.message : "Something went wrong. Try again.";
}

export const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });

/** The backend's own rule: duplicates and injection are high risk, every other escalation medium. */
export function riskFromText(text: string): Risk {
    const t = text.toLowerCase();
    // What the backend rates high (_assess in agents/adk_tools.py), as flags or in the
    // agent's own words.
    if (/duplicate|injection|payment.details|bank (account|details)|automation_note/.test(t)) return "high";
    return "medium";
}

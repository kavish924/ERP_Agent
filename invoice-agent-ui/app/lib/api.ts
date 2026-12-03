export const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8015";

export type TraceStep =
    | { type: "tool_call"; name: string; args: Record<string, unknown> }
    | { type: "tool_result"; name: string; result: unknown };

export type ProcessResult = { summary: string; trace: TraceStep[] };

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

export function messageOf(e: unknown): string {
    return e instanceof Error ? e.message : "Something went wrong. Try again.";
}

export const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });

/** The backend's own rule: duplicates and injection are high risk, every other escalation medium. */
export function riskFromText(text: string): Risk {
    const t = text.toLowerCase();
    if (t.includes("duplicate") || t.includes("injection")) return "high";
    return "medium";
}

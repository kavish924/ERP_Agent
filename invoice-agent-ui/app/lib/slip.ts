// Turns an agent trace into the stations of a routing slip.
import type { ProcessResult, Risk } from "./api";

export type Mark = "pass" | "flag" | "none";

export type Station = {
    name: string;
    detail: string;
    agent: Mark;
    code: Mark;
};

export type Destination =
    | { kind: "posted"; ref: string; risk: Risk; note?: string }
    | { kind: "review"; ref: string; risk: Risk }
    | { kind: "refused"; risk: Risk; note: string }
    | { kind: "unrouted"; risk: Risk | null };

export type Plate = {
    vendor: string;
    invoice: string;
    po: string | null;
    total: number | null;
};

export type Slip = { plate: Plate | null; stations: Station[]; destination: Destination };

type Assessed = {
    vendor_name?: string;
    invoice_number?: string;
    po_number?: string | null;
    grand_total?: number;
    validation_valid?: boolean;
    validation_errors?: string[];
    match_matched?: boolean;
    match_type?: string;
    mismatches?: string[];
    risk_level?: Risk;
    risk_flags?: string[];
};

function resultOf(r: ProcessResult, name: string): Record<string, unknown> | undefined {
    const step = r.trace.find((t) => t.type === "tool_result" && t.name === name);
    if (!step || step.type !== "tool_result") return undefined;
    return (step.result ?? {}) as Record<string, unknown>;
}

function argsOf(r: ProcessResult, name: string): Record<string, unknown> | undefined {
    const step = r.trace.find((t) => t.type === "tool_call" && t.name === name);
    return step && step.type === "tool_call" ? step.args : undefined;
}

function sentence(s: string): string {
    const t = s.trim();
    return t ? t[0].toUpperCase() + t.slice(1) : t;
}

export function buildSlip(r: ProcessResult): Slip {
    const a = resultOf(r, "extract_and_assess_invoice") as Assessed | undefined;
    const flags = a?.risk_flags ?? [];
    const risk: Risk | null = a?.risk_level ?? null;

    const plate: Plate | null = a
        ? {
              vendor: a.vendor_name || "Unknown vendor",
              invoice: a.invoice_number || "No number",
              po: a.po_number || null,
              total: typeof a.grand_total === "number" ? a.grand_total : null,
          }
        : null;

    const stations: Station[] = [];
    if (a) {
        stations.push({
            name: "Read invoice",
            detail: "Vendor, number, PO, lines and totals read from the image",
            agent: "pass",
            code: "none",
        });
        stations.push({
            name: "Validate fields",
            detail: a.validation_valid
                ? "Lines and totals add up"
                : sentence(a.validation_errors?.[0] ?? "A field failed validation"),
            agent: "none",
            code: a.validation_valid ? "pass" : "flag",
        });
        const po = plate?.po;
        stations.push({
            name: po ? `Match ${po}` : "Match PO",
            detail: a.match_matched
                ? `${a.match_type === "3-way" ? "Three-way" : "Two-way"} match within tolerance`
                : sentence(a.mismatches?.[0] ?? "Doesn't match the PO"),
            agent: "none",
            code: a.match_matched ? "pass" : "flag",
        });
        const dup = flags.some((f) => f.startsWith("duplicate"));
        stations.push({
            name: "Duplicate check",
            detail: dup ? "Already processed: same vendor, number and amount" : "Not seen before",
            agent: "none",
            code: dup ? "flag" : "pass",
        });
        const inj = flags.filter((f) => f.startsWith("injection"));
        stations.push({
            name: "Injection scan",
            detail: inj.length
                ? sentence(inj.map((f) => f.split(": ").pop()).join(" and ") + " in " + inj[0].replace("injection pattern detected in ", "").split(":")[0])
                : "No instructions hidden in the text",
            agent: "none",
            code: inj.length ? "flag" : "pass",
        });
        const limitFlag = flags.find((f) => f.startsWith("high_value") || f.startsWith("over_auto"));
        stations.push({
            name: "Amount limit",
            detail: limitFlag
                ? limitFlag.startsWith("high_value")
                    ? "$5,000 or more: needs AP Manager approval"
                    : "$500 or more: over the auto-post limit"
                : "Under the $500 auto-post limit",
            agent: "none",
            code: limitFlag ? "flag" : "pass",
        });
    }

    const review = resultOf(r, "create_human_review_task");
    const posted = resultOf(r, "tool_post_to_erp");
    let destination: Destination = { kind: "unrouted", risk };

    if (posted && typeof posted.erp_id === "string") {
        destination = {
            kind: "posted",
            ref: posted.erp_id,
            risk: risk ?? "low",
            note: posted.duplicate_write_prevented ? "Already in the ERP; no second write" : undefined,
        };
        stations.push({
            name: "Post to ERP",
            detail: "Agent asked to post; code re-checked every rule first",
            agent: "pass",
            code: "pass",
        });
    } else if (posted || argsOf(r, "tool_post_to_erp")) {
        const note = String(posted?.error ?? posted?.message ?? "Refused on independent re-check");
        destination = { kind: "refused", risk: risk ?? "high", note };
        stations.push({
            name: "Post to ERP",
            detail: "Agent asked to post; code refused on re-check",
            agent: "pass",
            code: "flag",
        });
    }

    if (review && typeof review.task_id === "string") {
        destination = { kind: "review", ref: review.task_id, risk: risk ?? "medium" };
        const reason = argsOf(r, "create_human_review_task")?.reason;
        stations.push({
            name: "Route to review",
            detail: typeof reason === "string" && reason ? reason : "Agent sent it to a person",
            agent: "pass",
            code: "none",
        });
    }

    return { plate, stations, destination };
}

export function riskLabel(risk: Risk): string {
    return `${risk} risk`;
}

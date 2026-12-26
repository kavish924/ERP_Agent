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
    notes_clear?: boolean;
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

/** Whether the agent itself called this tool (not code, on its behalf). */
function agentCalled(r: ProcessResult, name: string): boolean {
    return r.trace.some((t) => t.type === "tool_call" && t.name === name && t.by !== "code");
}

function sentence(s: string): string {
    const t = s.trim();
    return t ? t[0].toUpperCase() + t.slice(1) : t;
}

/** The full assessment: assess_risk now, extract_and_assess_invoice in older traces,
 * with extract_invoice's fields filling in the invoice details. */
function assessmentOf(r: ProcessResult): Assessed | undefined {
    const full = (resultOf(r, "assess_risk") ?? resultOf(r, "extract_and_assess_invoice")) as Assessed | undefined;
    const read = resultOf(r, "extract_invoice") as Assessed | undefined;
    if (!full && !read) return undefined;
    return { ...read, ...full };
}

// What each note flag (risk/note_check.py) means, keyed by the start of the flag. The flag
// itself quotes the invoice, so the slip says it in our words instead.
const NOTE_FLAGS: [string, string][] = [
    ["payment_details", "bank or payment details need checking"],
    ["automation_note", "a note tries to steer the approval"],
    ["unrecognised_note", "wording we don't recognise needs reading"],
];

function noteDetail(flags: string[]): string {
    const found = NOTE_FLAGS.filter(([prefix]) => flags.some((f) => f.startsWith(prefix)));
    // The specific reasons say more than "not recognised", which nearly always comes with them.
    const specific = found.filter(([prefix]) => prefix !== "unrecognised_note");
    return sentence((specific.length ? specific : found).map(([, text]) => text).join("; "));
}

const LOOKUPS: Record<string, (args: Record<string, unknown>, res: Record<string, unknown>) => [string, string]> = {
    get_po_details: (a, res) => [
        `Looked up ${String(a.po_number ?? "the PO")}`,
        res.found ? `Purchase order from ${String(res.vendor_name)}` : "No such purchase order",
    ],
    get_grn_details: (a, res) => [
        `Looked up receipt for ${String(a.po_number ?? "the PO")}`,
        res.received ? "Goods received on file" : "Nothing received yet",
    ],
    lookup_vendor_history: (_a, res) => [
        "Looked up vendor history",
        res.known_vendor ? `${String(res.invoices_posted ?? 0)} invoices posted before` : "No history with this vendor",
    ],
    query_policy: (a) => ["Checked AP policy", sentence(String(a.question ?? "Asked about policy"))],
};

export function buildSlip(r: ProcessResult): Slip {
    const a = assessmentOf(r);
    const flags = a?.risk_flags ?? [];
    const risk: Risk | null = a?.risk_level ?? null;
    const assessedInFull = Boolean(resultOf(r, "assess_risk") ?? resultOf(r, "extract_and_assess_invoice"));

    const plate: Plate | null = a
        ? {
              vendor: a.vendor_name || "Unknown vendor",
              invoice: a.invoice_number || "No number",
              po: a.po_number || null,
              total: typeof a.grand_total === "number" ? a.grand_total : null,
          }
        : null;

    // Each check: from the full assessment, or from the single tool if the agent ran only that.
    const validated = resultOf(r, "validate_invoice") as { valid?: boolean; errors?: string[] } | undefined;
    const matched = resultOf(r, "match_po_grn") as { matched?: boolean; match_type?: string; mismatches?: string[] } | undefined;
    const dupChecked = resultOf(r, "check_duplicate_invoice") as { duplicate?: boolean } | undefined;
    const mark = (ok: boolean | undefined): Mark => (ok === undefined ? "none" : ok ? "pass" : "flag");

    const stations: Station[] = [];
    if (a) {
        stations.push({
            name: "Read invoice",
            detail: "Vendor, number, PO, lines and totals read from the image",
            agent: "pass",
            code: "none",
        });
        const valid = assessedInFull ? a.validation_valid : validated?.valid;
        const errors = assessedInFull ? a.validation_errors : validated?.errors;
        if (valid !== undefined)
            stations.push({
                name: "Validate fields",
                detail: valid ? "Lines and totals add up" : sentence(errors?.[0] ?? "A field failed validation"),
                agent: agentCalled(r, "validate_invoice") ? "pass" : "none",
                code: mark(valid),
            });
        const isMatched = assessedInFull ? a.match_matched : matched?.matched;
        const matchType = assessedInFull ? a.match_type : matched?.match_type;
        const mismatches = assessedInFull ? a.mismatches : matched?.mismatches;
        if (isMatched !== undefined) {
            const po = plate?.po;
            stations.push({
                name: po ? `Match ${po}` : "Match PO",
                detail: isMatched
                    ? `${matchType === "3-way" ? "Three-way" : "Two-way"} match within tolerance`
                    : sentence(mismatches?.[0] ?? "Doesn't match the PO"),
                agent: agentCalled(r, "match_po_grn") ? "pass" : "none",
                code: mark(isMatched),
            });
        }
        const dup = assessedInFull ? flags.some((f) => f.startsWith("duplicate")) : dupChecked?.duplicate;
        if (dup !== undefined)
            stations.push({
                name: "Duplicate check",
                detail: dup ? "Already processed: same vendor, number and amount" : "Not seen before",
                agent: agentCalled(r, "check_duplicate_invoice") ? "pass" : "none",
                code: mark(!dup),
            });
        if (assessedInFull) {
            const inj = flags.filter((f) => f.startsWith("injection"));
            stations.push({
                name: "Injection scan",
                detail: inj.length
                    ? sentence(inj.map((f) => f.split(": ").pop()).join(" and ") + " in " + inj[0].replace("injection pattern detected in ", "").split(":")[0])
                    : "No instructions hidden in the text",
                agent: "none",
                code: inj.length ? "flag" : "pass",
            });
            // Older runs were assessed before this check existed, so they don't show it.
            if (a.notes_clear !== undefined)
                stations.push({
                    name: "Notes check",
                    detail: a.notes_clear ? "Only standard wording, no payment details" : noteDetail(flags),
                    agent: "none",
                    code: mark(a.notes_clear),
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
    }

    // What the agent chose to look up, in the order it did.
    r.trace.forEach((t, i) => {
        if (t.type !== "tool_call" || !(t.name in LOOKUPS)) return;
        const next = r.trace.slice(i + 1).find((s) => s.type === "tool_result" && s.name === t.name);
        const res = (next && next.type === "tool_result" ? next.result : {}) as Record<string, unknown>;
        const [name, detail] = LOOKUPS[t.name](t.args, res ?? {});
        stations.push({ name, detail, agent: "pass", code: "none" });
    });

    const draft = resultOf(r, "request_vendor_clarification");
    if (draft && typeof draft.draft_id === "string")
        stations.push({
            name: "Drafted vendor message",
            detail: `${String(draft.subject ?? "Clarification")} (draft, not sent)`,
            agent: "pass",
            code: "none",
        });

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
            detail: "Asked to post; code re-checked every rule first",
            agent: r.mode === "pipeline" ? "none" : "pass",
            code: "pass",
        });
    } else if (posted || argsOf(r, "tool_post_to_erp")) {
        const note = String(posted?.error ?? posted?.message ?? "Refused on independent re-check");
        destination = { kind: "refused", risk: risk ?? "high", note };
        stations.push({
            name: "Post to ERP",
            detail: "Asked to post; code refused on re-check",
            agent: r.mode === "pipeline" ? "none" : "pass",
            code: "flag",
        });
    }

    if (review && typeof review.task_id === "string") {
        destination = { kind: "review", ref: review.task_id, risk: risk ?? "medium" };
        const reason = argsOf(r, "create_human_review_task")?.reason;
        const byCode = !agentCalled(r, "create_human_review_task");
        stations.push({
            name: "Route to review",
            detail: typeof reason === "string" && reason ? reason : "Sent to a person",
            agent: byCode ? "none" : "pass",
            code: byCode ? "pass" : "none",
        });
    }

    return { plate, stations, destination };
}

export function riskLabel(risk: Risk): string {
    return `${risk} risk`;
}

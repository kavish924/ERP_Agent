import type { RunStats, TraceStep } from "../lib/api";
import { buildSlip, type Destination, type Mark, type Slip } from "../lib/slip";
import { CrossMark } from "./icons";

const BLANK_STATIONS = ["Read invoice", "Validate fields", "Match PO", "Duplicate check", "Injection scan", "Amount limit", "Route"];

function MarkCell({ mark, who, i }: { mark: Mark; who: "agent" | "code"; i: number }) {
    const style = { "--i": i } as React.CSSProperties;
    if (mark === "pass") {
        return (
            <span>
                <span className="ini" style={style} aria-hidden="true">
                    {who === "agent" ? "ag" : "ok"}
                </span>
                <span className="sr-only">{who === "agent" ? "Agent: done." : "Code: passed."}</span>
            </span>
        );
    }
    if (mark === "flag") {
        return (
            <span>
                <span className="mark-x" style={style}>
                    <CrossMark />
                </span>
                <span className="sr-only">{who === "agent" ? "Agent: flagged." : "Code: flagged."}</span>
            </span>
        );
    }
    return <span />;
}

function Stamp({ d, i }: { d: Destination; i: number }) {
    const style = { "--i": i } as React.CSSProperties;
    if (d.kind === "posted") {
        return (
            <div className="stamp stamp-posted" style={style}>
                POSTED TO ERP
                <small>
                    {d.ref} · <span className={`risk risk-${d.risk}`}>{d.risk} risk</span>
                </small>
            </div>
        );
    }
    if (d.kind === "review") {
        return (
            <div className="stamp stamp-review" style={style}>
                AP REVIEW DESK
                <small>
                    {d.ref} · <span className={`risk risk-${d.risk}`}>{d.risk} risk</span>
                </small>
            </div>
        );
    }
    if (d.kind === "refused") {
        return (
            <div className="stamp stamp-refused" style={style}>
                ERP WRITE REFUSED
                <small><span className={`risk risk-${d.risk}`}>{d.risk} risk</span></small>
            </div>
        );
    }
    return null;
}

function why(d: Destination): string {
    switch (d.kind) {
        case "posted":
            return d.note
                ? `Every check passed. ${d.note}.`
                : "Every check passed, so the agent asked to post it. Code re-ran each rule before writing to the ERP.";
        case "review":
            return "The agent sent it to a person. Even if it had tried to post, code would have refused on re-check.";
        case "refused":
            return `The agent tried to post it, and code refused: ${d.note}`;
        default:
            return "The agent finished without posting or routing this invoice. Read its summary below.";
    }
}

function formatTokens(n: number): string {
    return n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n);
}

export type SlipState =
    | { kind: "idle" }
    | { kind: "running"; label: string; elapsed: number; steps: TraceStep[]; runId: number }
    | {
          kind: "done";
          slip: Slip;
          seconds: number | null;
          summary: string;
          runId: number;
          stats?: RunStats;
          traceId?: string;
          mode?: "agent" | "pipeline";
      }
    | { kind: "error"; message: string };

export function RoutingSlip({ state }: { state: SlipState }) {
    const filled = state.kind === "done";
    const running = state.kind === "running" ? state : null;
    // While the agent works, the slip fills in from the steps streamed so far.
    const slip = filled ? state.slip : running ? buildSlip({ summary: "", trace: running.steps }) : null;
    const stations = slip?.stations ?? [];
    // Stations not reached yet stay blank; the next one is marked as in progress.
    const blanks = filled ? [] : BLANK_STATIONS.slice(stations.length);
    const count = filled ? stations.length : stations.length + blanks.length;
    const runId = filled || running ? (state as { runId: number }).runId : 0;

    let meta = `${count} stations`;
    if (state.kind === "done" && state.seconds != null) meta += ` · ${state.seconds.toFixed(1)} s`;
    if (state.kind === "done" && state.stats) {
        const { gemini_calls: calls, input_tokens, output_tokens } = state.stats;
        meta += ` · ${calls} Gemini ${calls === 1 ? "call" : "calls"} · ${formatTokens(input_tokens + output_tokens)} tokens`;
        if (state.stats.budget_stop) meta += ` · stopped by its ${state.stats.budget_stop} budget`;
    }
    if (state.kind === "done" && state.mode) meta = `${state.mode === "pipeline" ? "Fixed pipeline" : "Agent"} · ${meta}`;
    if (state.kind === "running") meta = `In transit · ${state.elapsed} s`;

    return (
        <section
            className={`slip${filled ? " is-filled" : ""}${runId > 0 ? " is-animated" : ""}`}
            aria-labelledby="slip-title"
            aria-busy={running ? true : undefined}
            // One key per run, so a slip that filled in live isn't redrawn when the run ends.
            key={runId > 0 ? runId : state.kind}
        >
            <div className="slip-head">
                <h2 className="h2" id="slip-title">
                    Routing slip
                </h2>
                <small aria-live="polite">{meta}</small>
            </div>

            <div className="slip-cols" aria-hidden="true">
                <span />
                <span>Station</span>
                <span>Agent</span>
                <span>Code</span>
            </div>

            <ol className="stations">
                {stations.map((s, i) => (
                          <li
                              key={s.name + i}
                              className={`station${s.agent === "flag" || s.code === "flag" ? " is-flag" : ""}`}
                          >
                              <span className="n" aria-hidden="true">
                                  {i + 1}
                              </span>
                              <div>
                                  <b>{s.name}</b>
                                  <p>{s.detail}</p>
                              </div>
                              <MarkCell mark={s.agent} who="agent" i={i} />
                              <MarkCell mark={s.code} who="code" i={i} />
                          </li>
                      ))}
                {blanks.map((name, j) => {
                    const current = running && j === 0;
                    return (
                        <li
                            key={name}
                            className={`station is-blank${current ? " is-current" : ""}`}
                            aria-current={current ? "step" : undefined}
                        >
                            <span className="n" aria-hidden="true">
                                {stations.length + j + 1}
                            </span>
                            <div>
                                <b>{name}</b>
                            </div>
                            <span>{current && <span className="transit-dot" aria-hidden="true" />}</span>
                            <span />
                        </li>
                    );
                })}
            </ol>

            <div className="slip-foot">
                {state.kind === "idle" && (
                    <p className="why">
                        Pick an invoice and press <b>Process invoice</b>. The agent initials each station it
                        handles, code initials each rule it checks, and the slip is stamped with where the invoice
                        went.
                    </p>
                )}
                {state.kind === "running" && (
                    <div className="transit" role="status">
                        <span className="transit-dot" aria-hidden="true" />
                        {state.label}
                    </div>
                )}
                {state.kind === "error" && (
                    <p className="error why" role="alert">
                        {state.message}
                    </p>
                )}
                {filled && (
                    <>
                        <p className="why">{why(state.slip.destination)}</p>
                        <Stamp d={state.slip.destination} i={stations.length} />
                    </>
                )}
            </div>

            {filled && state.summary && (
                <p className="summary">
                    <b>Agent&rsquo;s note:</b> {state.summary}
                </p>
            )}
            {filled && state.traceId && (
                <p className="trace-id">
                    Trace ID <code>{state.traceId}</code>
                </p>
            )}
        </section>
    );
}

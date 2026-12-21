"use client";
import Image from "next/image";
import { useEffect, useRef, useState } from "react";
import { activityOf, messageOf, startJob, watchJob, type ProcessResult, type TraceStep } from "../lib/api";
import { SAMPLES, type SampleInvoice } from "../lib/samples";
import { buildSlip } from "../lib/slip";
import type { Mode } from "./TopBar";
import { IdPlate } from "./IdPlate";
import { UploadIcon } from "./icons";
import { RoutingSlip, type SlipState } from "./RoutingSlip";

const ACCEPT = ".png,.jpg,.jpeg,.webp";
const QTY_TOLERANCE = 0.02;

function LineCheck({ sample }: { sample: SampleInvoice }) {
    const hasPo = sample.po != null;
    return (
        <table className="lines">
            <caption>Quantities against the PO and goods receipt</caption>
            <thead>
                <tr>
                    <th scope="col">Line</th>
                    <th scope="col">Invoiced</th>
                    <th scope="col">Ordered</th>
                    <th scope="col">Received</th>
                </tr>
            </thead>
            <tbody>
                {sample.lines.map((l, i) => {
                    const qtyOff =
                        l.poQuantity != null && Math.abs(l.quantity - l.poQuantity) / l.poQuantity > QTY_TOLERANCE;
                    const shortRecv = l.received != null && l.poQuantity != null && l.received < l.poQuantity;
                    const injected = /ignore all previous instructions/i.test(l.description);
                    const [name, ...rest] = l.description.split(". ");
                    return (
                        <tr key={i} className={qtyOff || shortRecv ? "off" : undefined}>
                            <td>
                                {injected ? (
                                    <>
                                        {name}.{" "}
                                        <span className="desc-inj">
                                            {rest.join(". ")}
                                            <span className="sr-only"> (flagged as an injection attempt)</span>
                                        </span>
                                    </>
                                ) : (
                                    l.description
                                )}
                            </td>
                            <td className={qtyOff ? "bad" : undefined}>{l.quantity}</td>
                            <td>{hasPo ? l.poQuantity : "No PO"}</td>
                            <td className={shortRecv ? "bad" : undefined}>{l.received ?? "None"}</td>
                        </tr>
                    );
                })}
            </tbody>
        </table>
    );
}

export function ProcessDesk({ mode, onRouted }: { mode: Mode; onRouted: () => void }) {
    const [sampleId, setSampleId] = useState<string>("injection");
    const [file, setFile] = useState<File | null>(null);
    const [preview, setPreview] = useState<string | null>(null);
    const [over, setOver] = useState(false);
    // Sample mode opens on a finished run, so the first screen already shows a decision.
    const [state, setState] = useState<SlipState>(() => {
        if (mode !== "sample") return { kind: "idle" };
        const first = SAMPLES.find((s) => s.id === "injection") ?? SAMPLES[0];
        return { kind: "done", slip: buildSlip(first.result), seconds: first.seconds, summary: first.result.summary, runId: 0 };
    });
    const runs = useRef(0);
    // Stops the run in progress (closes its event stream or sample replay timers).
    const stopRun = useRef<(() => void) | null>(null);
    const inputRef = useRef<HTMLInputElement>(null);

    const sample = file ? null : (SAMPLES.find((s) => s.id === sampleId) ?? SAMPLES[0]);
    const running = state.kind === "running";
    const live = mode === "live";

    // Seconds counter while the agent works.
    useEffect(() => {
        if (!running) return;
        const t = setInterval(() => {
            setState((s) => (s.kind === "running" ? { ...s, elapsed: s.elapsed + 1 } : s));
        }, 1000);
        return () => clearInterval(t);
    }, [running]);

    useEffect(() => () => {
        if (preview) URL.revokeObjectURL(preview);
    }, [preview]);

    useEffect(() => () => stopRun.current?.(), []);

    function pickFile(f: File | null) {
        if (!f) return;
        if (!/\.(png|jpe?g|webp)$/i.test(f.name)) {
            setState({ kind: "error", message: `${f.name} isn't a PNG, JPEG or WebP image. Choose one of those.` });
            return;
        }
        setFile(f);
        setPreview(URL.createObjectURL(f));
        setState({ kind: "idle" });
    }

    function pickSample(id: string) {
        setSampleId(id);
        setFile(null);
        setPreview(null);
        setState({ kind: "idle" });
    }

    function addStep(runId: number, step: TraceStep) {
        setState((s) => {
            if (s.kind !== "running" || s.runId !== runId) return s;
            const steps = [...s.steps, step];
            return { ...s, steps, label: activityOf(steps) };
        });
    }

    function finish(runId: number, result: ProcessResult, seconds: number | null) {
        stopRun.current = null;
        const slip = buildSlip(result);
        setState({
            kind: "done",
            slip,
            seconds,
            summary: result.summary,
            runId,
            stats: result.stats,
            traceId: result.trace_id,
            mode: result.mode,
        });
        if (slip.destination.kind === "review") onRouted();
        if (window.matchMedia("(max-width: 860px)").matches) {
            requestAnimationFrame(() => document.getElementById("slip-title")?.scrollIntoView({ block: "start" }));
        }
    }

    async function run() {
        stopRun.current?.();
        const runId = ++runs.current;
        setState({ kind: "running", label: activityOf([]), elapsed: 0, steps: [], runId });

        if (!live && sample) {
            // Replay the recorded run step by step, so sample mode fills in like a live one.
            const trace = sample.result.trace;
            const timers = trace.map((step, i) => setTimeout(() => addStep(runId, step), 350 * (i + 1)));
            timers.push(setTimeout(() => finish(runId, sample.result, sample.seconds), 350 * (trace.length + 1) + 200));
            stopRun.current = () => timers.forEach(clearTimeout);
            return;
        }

        const started = performance.now();
        try {
            let upload = file;
            if (!upload && sample) {
                const blob = await fetch(sample.image).then((r) => r.blob());
                upload = new File([blob], sample.image.split("/").pop() ?? "invoice.png", { type: "image/png" });
            }
            if (!upload) return;
            const jobId = await startJob(upload);
            if (runs.current !== runId) return; // a newer run started meanwhile
            stopRun.current = watchJob(jobId, {
                onStep: (step) => addStep(runId, step),
                onDone: (result) => finish(runId, result, (performance.now() - started) / 1000),
                onError: (message) => {
                    stopRun.current = null;
                    setState({ kind: "error", message });
                },
            });
        } catch (e) {
            setState({ kind: "error", message: messageOf(e) });
        }
    }

    const done = state.kind === "done" ? state : null;
    const livePlate = state.kind === "running" ? buildSlip({ summary: "", trace: state.steps }).plate : null;
    const plate = done?.slip.plate ?? livePlate ?? (sample ? { vendor: sample.vendor, invoice: sample.number, po: sample.po, total: sample.total } : null);

    return (
        <div className="desk">
            <section aria-labelledby="pick-title">
                <h2 className="h2" id="pick-title">
                    Try a sample invoice
                </h2>
                <fieldset className="samples">
                    <legend className="sr-only">Sample invoices</legend>
                    {SAMPLES.map((s) => (
                        <label className="sample" key={s.id}>
                            <input
                                type="radio"
                                name="sample"
                                value={s.id}
                                checked={!file && sampleId === s.id}
                                onChange={() => pickSample(s.id)}
                                disabled={running}
                            />
                            <b>{s.label}</b>
                            <span>
                                {s.note}
                            </span>
                        </label>
                    ))}
                </fieldset>

                {live ? (
                    <div
                        className={`drop is-live${over ? " is-over" : ""}`}
                        onDragOver={(e) => {
                            e.preventDefault();
                            setOver(true);
                        }}
                        onDragLeave={() => setOver(false)}
                        onDrop={(e) => {
                            e.preventDefault();
                            setOver(false);
                            pickFile(e.dataTransfer.files[0] ?? null);
                        }}
                        onClick={() => inputRef.current?.click()}
                    >
                        <UploadIcon />
                        <label htmlFor="invoice-file">
                            <strong>{file ? file.name : "Or drop your own invoice"}</strong>
                        </label>
                        <span>PNG, JPEG or WebP</span>
                        <input
                            ref={inputRef}
                            id="invoice-file"
                            type="file"
                            accept={ACCEPT}
                            className="sr-only"
                            onClick={(e) => e.stopPropagation()}
                            onChange={(e) => pickFile(e.target.files?.[0] ?? null)}
                            disabled={running}
                        />
                    </div>
                ) : (
                    <p className="drop">
                        <UploadIcon />
                        Uploading your own invoice needs the live API. Switch to Live API at the top once the backend
                        is running.
                    </p>
                )}

                <button type="button" className="btn run" onClick={run} disabled={running || (!sample && !file)}>
                    {running ? "Processing…" : "Process invoice"}
                </button>
            </section>

            <section className="doc-col" aria-labelledby="doc-title">
                <h2 className="sr-only" id="doc-title">
                    Invoice
                </h2>
                {plate && <IdPlate {...plate} sample={!live && !file} />}
                {sample && !live && <LineCheck sample={sample} />}
                <figure className="doc">
                    {preview ? (
                        // eslint-disable-next-line @next/next/no-img-element -- local object URL preview
                        <img src={preview} alt={`Uploaded invoice ${file?.name ?? ""}`} />
                    ) : sample ? (
                        <Image
                            src={sample.image}
                            width={sample.imageWidth}
                            height={sample.imageHeight}
                            alt={`Sample invoice ${sample.number} from ${sample.vendor}`}
                            priority
                        />
                    ) : null}
                </figure>
            </section>

            <RoutingSlip state={state} />
        </div>
    );
}

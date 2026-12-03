"use client";
import { useState } from "react";
import { api, messageOf, type PolicyAnswer } from "../lib/api";
import { SAMPLE_POLICY } from "../lib/samples";
import type { Mode } from "./TopBar";
import { AlertIcon } from "./icons";

type State =
    | { kind: "idle" }
    | { kind: "loading"; question: string }
    | { kind: "done"; question: string; answer: PolicyAnswer }
    | { kind: "error"; question: string; message: string };

export function AskPolicy({ mode }: { mode: Mode }) {
    const [question, setQuestion] = useState("");
    const [state, setState] = useState<State>({ kind: "idle" });

    async function ask(q: string) {
        const text = q.trim();
        if (!text) return;
        setQuestion(text);
        if (mode === "sample") {
            const hit = SAMPLE_POLICY.find((p) => p.question.toLowerCase() === text.toLowerCase());
            setState(
                hit
                    ? { kind: "done", question: text, answer: hit.answer }
                    : {
                          kind: "error",
                          question: text,
                          message:
                              "Sample data only answers the questions listed here. Switch to Live API to ask anything about the AP policies.",
                      },
            );
            return;
        }
        setState({ kind: "loading", question: text });
        try {
            const answer = await api<PolicyAnswer>("/api/ask-policy", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ question: text }),
            });
            setState({ kind: "done", question: text, answer });
        } catch (e) {
            setState({ kind: "error", question: text, message: messageOf(e) });
        }
    }

    return (
        <div className="policy">
            <section aria-labelledby="ask-title">
                <h2 className="h2" id="ask-title">
                    Ask about AP policy
                </h2>
                <p className="muted" style={{ marginTop: 0 }}>
                    Answers come only from the three policy documents, with the section each one relies on.
                </p>
                <form
                    onSubmit={(e) => {
                        e.preventDefault();
                        ask(question);
                    }}
                >
                    <label htmlFor="policy-q" className="sr-only">
                        Your question
                    </label>
                    <textarea
                        id="policy-q"
                        className="field"
                        rows={3}
                        value={question}
                        onChange={(e) => setQuestion(e.target.value)}
                        placeholder="Can an invoice without a PO be auto-processed?"
                        onKeyDown={(e) => {
                            if (e.key === "Enter" && !e.shiftKey) {
                                e.preventDefault();
                                ask(question);
                            }
                        }}
                    />
                    <button
                        type="submit"
                        className="btn run"
                        disabled={state.kind === "loading" || !question.trim()}
                    >
                        {state.kind === "loading" ? "Searching the policies…" : "Ask"}
                    </button>
                </form>
                <h3 className="h2" style={{ fontSize: 16, marginTop: 24 }}>
                    {mode === "sample" ? "Questions with sample answers" : "Try one of these"}
                </h3>
                <ul className="asks">
                    {SAMPLE_POLICY.map((p) => (
                        <li key={p.question}>
                            <button type="button" className="ask" onClick={() => ask(p.question)}>
                                {p.question}
                            </button>
                        </li>
                    ))}
                </ul>
            </section>

            <section className="memo" aria-live="polite" aria-labelledby="memo-title">
                <h2 className="sr-only" id="memo-title">
                    Answer
                </h2>
                {state.kind === "idle" && (
                    <p className="memo-a muted">Ask a question, or pick one on the left. The answer appears here.</p>
                )}
                {state.kind === "loading" && (
                    <>
                        <p className="memo-q">{state.question}</p>
                        <p className="transit" role="status">
                            <span className="transit-dot" aria-hidden="true" />
                            Searching the policies
                        </p>
                    </>
                )}
                {state.kind === "error" && (
                    <>
                        <p className="memo-q">{state.question}</p>
                        <p className="error" role="alert">
                            <AlertIcon />
                            {state.message}
                        </p>
                    </>
                )}
                {state.kind === "done" && (
                    <>
                        <p className="memo-q">{state.question}</p>
                        <p className="memo-a">{state.answer.answer}</p>
                        {state.answer.citations.length > 0 ? (
                            <ol className="refs" aria-label="Sources">
                                {state.answer.citations.map((c, i) => (
                                    <li key={i}>
                                        <b>{c.doc_title}</b> v{c.version}, &ldquo;{c.heading}&rdquo;
                                    </li>
                                ))}
                            </ol>
                        ) : (
                            <p className="muted">No policy section supports an answer, so none is given.</p>
                        )}
                    </>
                )}
            </section>
        </div>
    );
}

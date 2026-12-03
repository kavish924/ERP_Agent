"use client";
import { useRef } from "react";

export type Tab = "process" | "policy" | "review";
export type Mode = "sample" | "live";

const TABS: { id: Tab; label: string }[] = [
    { id: "process", label: "Process invoice" },
    { id: "policy", label: "Ask policy" },
    { id: "review", label: "Review queue" },
];

export function TopBar({
    tab,
    onTab,
    mode,
    onMode,
    apiUp,
    pending,
}: {
    tab: Tab;
    onTab: (t: Tab) => void;
    mode: Mode;
    onMode: (m: Mode) => void;
    apiUp: boolean | null;
    pending: number | null;
}) {
    const refs = useRef<(HTMLButtonElement | null)[]>([]);

    function onKey(e: React.KeyboardEvent, i: number) {
        let next = -1;
        if (e.key === "ArrowRight") next = (i + 1) % TABS.length;
        if (e.key === "ArrowLeft") next = (i - 1 + TABS.length) % TABS.length;
        if (e.key === "Home") next = 0;
        if (e.key === "End") next = TABS.length - 1;
        if (next < 0) return;
        e.preventDefault();
        onTab(TABS[next].id);
        refs.current[next]?.focus();
    }

    const liveHint =
        apiUp === null ? "Checking the API…" : apiUp ? "Backend connected" : "Backend not running";

    return (
        <header className="bar">
            <h1 className="brand">Invoice-to-ERP Agent</h1>
            <div className="tabs" role="tablist" aria-label="Tools">
                {TABS.map((t, i) => (
                    <button
                        key={t.id}
                        ref={(el) => {
                            refs.current[i] = el;
                        }}
                        id={`tab-${t.id}`}
                        role="tab"
                        type="button"
                        className="tab"
                        aria-selected={tab === t.id}
                        aria-controls={`panel-${t.id}`}
                        tabIndex={tab === t.id ? 0 : -1}
                        onClick={() => onTab(t.id)}
                        onKeyDown={(e) => onKey(e, i)}
                    >
                        {t.label}
                        {t.id === "review" && pending != null && pending > 0 && (
                            <span className="count">
                                {pending}
                                <span className="sr-only"> waiting</span>
                            </span>
                        )}
                    </button>
                ))}
            </div>
            <div className="mode">
                <span className="mode-note" aria-live="polite">
                    {mode === "sample" ? "Synthetic invoices, no backend" : liveHint}
                </span>
                <div className="mode-switch" role="group" aria-label="Data source">
                    <button type="button" aria-pressed={mode === "sample"} onClick={() => onMode("sample")}>
                        Sample data
                    </button>
                    <button
                        type="button"
                        aria-pressed={mode === "live"}
                        onClick={() => onMode("live")}
                        disabled={!apiUp}
                        title={apiUp ? undefined : "Start the backend on port 8015 to use the live API"}
                    >
                        Live API
                    </button>
                </div>
            </div>
        </header>
    );
}

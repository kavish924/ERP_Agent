"use client";
import { useEffect, useState } from "react";
import { AskPolicy } from "./components/AskPolicy";
import { ProcessDesk } from "./components/ProcessDesk";
import { ReviewQueue, type Outcome } from "./components/ReviewQueue";
import { TopBar, type Mode, type Tab } from "./components/TopBar";
import { API_URL, api, messageOf, type ReviewTask } from "./lib/api";
import { SAMPLE_QUEUE } from "./lib/samples";

export default function Home() {
    const [tab, setTab] = useState<Tab>("process");
    const [mode, setMode] = useState<Mode>("sample");
    const [apiUp, setApiUp] = useState<boolean | null>(null);
    const [waking, setWaking] = useState(false);

    // Held in memory only, never in storage; re-entered after a reload.
    const [reviewerKey, setReviewerKey] = useState("");
    const [liveTasks, setLiveTasks] = useState<ReviewTask[] | null>(null);
    const [loadError, setLoadError] = useState<string | null>(null);
    const [loading, setLoading] = useState(false);
    const [sampleOutcomes, setSampleOutcomes] = useState<Record<string, Outcome>>({});
    const [liveOutcomes, setLiveOutcomes] = useState<Record<string, Outcome>>({});

    useEffect(() => {
        // A hosted backend that scaled to zero holds this request while it starts and loads
        // its models, so wait for it. One that isn't running at all refuses straight away.
        const ctrl = new AbortController();
        const slow = setTimeout(() => setWaking(true), 2500);
        const giveUp = setTimeout(() => ctrl.abort(), 120_000);
        const stop = () => {
            clearTimeout(slow);
            clearTimeout(giveUp);
        };
        fetch(`${API_URL}/api/health`, { signal: ctrl.signal })
            .then((r) => setApiUp(r.ok))
            .catch(() => setApiUp(false))
            .finally(() => {
                stop();
                setWaking(false);
            });
        return () => {
            stop();
            ctrl.abort();
        };
    }, []);

    async function loadQueue() {
        setLoading(true);
        setLoadError(null);
        try {
            setLiveTasks(await api<ReviewTask[]>("/api/review-queue", { headers: { "X-Reviewer-Key": reviewerKey } }));
        } catch (e) {
            setLoadError(messageOf(e));
        } finally {
            setLoading(false);
        }
    }

    const live = mode === "live";
    const outcomes = live ? liveOutcomes : sampleOutcomes;
    const tasks = live ? liveTasks : SAMPLE_QUEUE;
    const pending = tasks ? tasks.filter((t) => !outcomes[t.task_id]).length : null;

    return (
        <>
            <TopBar tab={tab} onTab={setTab} mode={mode} onMode={setMode} apiUp={apiUp} waking={waking} pending={pending} />
            <main className="page">
                <div role="tabpanel" id="panel-process" aria-labelledby="tab-process" hidden={tab !== "process"}>
                    <ProcessDesk
                        key={mode}
                        mode={mode}
                        onRouted={() => {
                            if (live && reviewerKey) loadQueue();
                        }}
                    />
                </div>
                <div role="tabpanel" id="panel-policy" aria-labelledby="tab-policy" hidden={tab !== "policy"}>
                    <AskPolicy key={mode} mode={mode} />
                </div>
                <div role="tabpanel" id="panel-review" aria-labelledby="tab-review" hidden={tab !== "review"}>
                    <ReviewQueue
                        mode={mode}
                        tasks={tasks}
                        outcomes={outcomes}
                        reviewerKey={reviewerKey}
                        onReviewerKey={setReviewerKey}
                        onLoad={loadQueue}
                        onOutcome={(id, o) =>
                            (live ? setLiveOutcomes : setSampleOutcomes)((prev) => ({ ...prev, [id]: o }))
                        }
                        loadError={loadError}
                        loading={loading}
                    />
                </div>
            </main>
        </>
    );
}

# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Primary: portfolio reviewers, meaning recruiters and engineers who open the demo for a few minutes to judge the author's engineering. They arrive without context, usually without running the backend themselves, and want to see quickly what the agent does and why its guardrails matter.

Secondary (the domain the product models): accounts-payable staff who process supplier invoices and review exceptions. The UI should look credible to them, but it is not optimised for all-day use.

## Product Purpose

An AI agent that processes supplier invoices end to end: Gemini reads an invoice image, the invoice is checked against purchase orders, goods receipts and AP policy, and the agent either posts it to an ERP or sends it to a human review queue.

Success for the UI: within a minute, a reviewer has run an invoice, watched the agent's decision unfold, and understood why it posted or escalated, including seeing a prompt-injection attempt get caught.

## Positioning

The agent chooses its own tool calls, but it is never the only gate on an ERP write: plain code re-checks every invoice independently before anything posts, so text inside an invoice cannot approve itself. The UI's job is to make that two-layer decision visible.

## Operating Context

- Three tools in one screen: process an invoice, ask an AP policy question (answers cite the policy section), and review flagged invoices.
- Processing takes 15–30 seconds with live Gemini calls; the response is the agent's summary plus a full trace of tool calls and results.
- The review queue needs a reviewer key; approving posts the invoice to the (mock) ERP and returns an ERP ID.
- Five sample invoices ship with the repo, each exercising one route: clean auto-post, PO quantity mismatch, missing PO, duplicate, prompt injection.

## Capabilities and Constraints

- Frontend: Next.js 16 (App Router), React 19, Tailwind CSS 4, TypeScript. Backend: FastAPI; API base URL from `NEXT_PUBLIC_API_URL`.
- Endpoints: `POST /api/process-invoice` (multipart image), `POST /api/ask-policy`, `GET /api/review-queue`, `POST /api/review-queue/{approve,reject}` (`X-Reviewer-Key` header), `GET /api/health`.
- Accepted uploads: PNG, JPEG, WebP.
- Sample mode (confirmed): the UI can run on realistic synthetic results when the backend is unreachable or not configured, clearly labelled as sample data; the live API is used when it is available.
- Risk vocabulary from the backend: risk level low / medium / high; flags such as `match_mismatch`, `duplicate invoice`, `validation_failed`, `over_auto_process_limit`, `high_value`, and `injection pattern detected in <field>: <kind>`.
- Policy facts: auto-processing only under $500 with a clean match; $5,000+ needs AP Manager approval; PO quantity tolerance 2%, price tolerance 1%; under-receipt always escalates.

## Evidence on Hand

- Sample invoice images: `data/sample_invoices/*.png`.
- Policy documents: `data/policies/*.md` (three policies, with versions and effective dates).
- Golden eval data: `data/eval/*.json`.
- No real customers, usage numbers or benchmark results exist. The last recorded agent eval was 3 of 5 cases before a fix; a fresh run is pending. Never present eval scores, accuracy figures or customer claims that have not been measured.

## Product Principles

1. Show the decision, not just the outcome: every check, tool call and reason behind a post or an escalation is visible and readable.
2. The guardrail is the story: make it obvious that the code re-checks what the agent decided.
3. Honest about data: sample results are always labelled as samples, and nothing claims results that were not measured.
4. Credible to the domain: it should read as a real AP tool, using AP language (PO, GRN, three-way match, tolerance), not an AI demo toy.
5. Respect a short visit: a newcomer can get to a meaningful result in one or two clicks without setup.

## Accessibility & Inclusion

WCAG 2.1 AA as the floor: keyboard operable, visible focus, sufficient contrast, reduced motion respected, status changes announced to screen readers.

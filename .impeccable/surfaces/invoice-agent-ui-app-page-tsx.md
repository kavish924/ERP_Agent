---
version: 1
slug: "invoice-agent-ui-app-page-tsx"
primary_target: "invoice-agent-ui/app/page.tsx"
related_targets: []
---

Scope: the single-page Invoice-to-ERP Agent UI (Process invoice, Ask policy, Review queue). Mode: Operate.
Audience: portfolio reviewers on a short visit first; AP staff second. Job: see why the agent posted or escalated an invoice, and that code re-checks before any ERP write.

## Direction contract

THESIS: Every invoice travels a routing slip; each station is initialled by the agent or by code, and the last line is a stamped destination. Refuses the sidebar-plus-step-timeline AI dashboard.

OWN-WORLD: Manila #E3C47C header bar with ink #2B241D 2px rule; white work surfaces on pale stock #F4EFE4; slip in light manila #F7E7BC with ink rules; ballpoint blue #1F3FBF only on pressables; initials handwritten in ink; stamp red #C8312B for escalation, green #2E7D4F for posted. Archivo, narrow widths for headings, tabular figures. One fixed ID plate (vendor, invoice, PO, total) everywhere; one severity ramp low/medium/high reused by slip, flags and queue; invoice/PO/GRN quantities on one baseline.

STORY: The visitor picks a sample (or uploads), sees the slip fill station by station, and understands the agent decided but code had the final say. They can ask a policy question with citations and approve or reject a queued invoice.

FIRST VIEWPORT: 1440 wide: manila tab bar with "Sample data" badge; left 300px sample list plus upload and the blue "Process invoice" button (primary action); centre ID plate over the invoice line items; right 560px routing slip, stations with Agent/Code columns, rotated destination stamp at its foot.

FORM: Interoffice routing slip, assigned card, position 1 of 3 on the list. seed:67a416bcf8729c1e

Signature interaction: on process, stations initial in sequence (about 130 ms apart, reduced-motion shows them at once) and the stamp lands last.

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance

---
title: Duplicate Invoice Detection Policy
version: "1.0"
effective_date: 2026-01-01
---

## Duplicate Definition

An invoice is considered a duplicate if it matches a previously processed invoice on vendor,
invoice number, and total amount, regardless of the document's file hash — vendors sometimes
resubmit invoices as a different file format or scan quality.

## Handling Detected Duplicates

Any invoice flagged as a likely duplicate must be routed to human review and must never be
auto-processed, even if the original match/validation checks all passed cleanly. The reviewer
must explicitly confirm it is not a duplicate before it can proceed to payment.

## Near-Duplicate Handling

Invoices with the same vendor and amount but a different invoice number within a 7-day window
should be flagged as a near-duplicate for reviewer attention, though they are not auto-blocked
the way exact duplicates are.
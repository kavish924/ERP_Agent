---
name: Invoice-to-ERP Agent
description: An accounts-payable desk where every invoice travels an interoffice routing slip, initialled by the agent and by code, and stamped with where it went.
colors:
  manila: "#e3c47c"
  manila-light: "#f7e7bc"
  manila-tab: "#edd49a"
  stock: "#f4efe4"
  paper: "#ffffff"
  ink: "#2b241d"
  ink-soft: "#5a4d3d"
  ink-muted: "#6b5e4e"
  rule: "#d8cdb7"
  rule-slip: "#c9b27a"
  blue: "#1f3fbf"
  blue-deep: "#172f8f"
  red: "#c8312b"
  red-wash: "#fbe3e0"
  green: "#2e7d4f"
  green-wash: "#e2f0e6"
  ochre: "#8a5400"
  ochre-wash: "#f6e6c8"
typography:
  brand:
    fontFamily: "Archivo, system-ui, sans-serif"
    fontSize: "22px"
    fontWeight: 800
    lineHeight: 1.45
    letterSpacing: "-0.01em"
    fontVariation: "\"wdth\" 75"
  headline:
    fontFamily: "Archivo, system-ui, sans-serif"
    fontSize: "19px"
    fontWeight: 700
    lineHeight: 1.2
    fontVariation: "\"wdth\" 80"
  headline-memo:
    fontFamily: "Archivo, system-ui, sans-serif"
    fontSize: "21px"
    fontWeight: 700
    lineHeight: 1.25
    fontVariation: "\"wdth\" 80"
  title:
    fontFamily: "Archivo, system-ui, sans-serif"
    fontSize: "17px"
    fontWeight: 700
    lineHeight: 1.45
    fontFeature: "\"tnum\" 1"
  body:
    fontFamily: "Archivo, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 400
    lineHeight: 1.45
    fontFeature: "\"tnum\" 1"
  body-small:
    fontFamily: "Archivo, system-ui, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.45
    fontFeature: "\"tnum\" 1"
  body-long:
    fontFamily: "Archivo, system-ui, sans-serif"
    fontSize: "16px"
    fontWeight: 400
    lineHeight: 1.6
  label:
    fontFamily: "Archivo, system-ui, sans-serif"
    fontSize: "12px"
    fontWeight: 600
    lineHeight: 1.45
  stamp:
    fontFamily: "Archivo, system-ui, sans-serif"
    fontSize: "28px"
    fontWeight: 800
    lineHeight: 1
    fontVariation: "\"wdth\" 70"
  hand:
    fontFamily: "Reenie Beanie, cursive"
    fontSize: "30px"
    fontWeight: 400
    lineHeight: 1
rounded:
  swatch: "2px"
  sm: "4px"
  stamp: "6px"
  pill: "11px"
spacing:
  xs: "6px"
  sm: "8px"
  md: "12px"
  lg: "16px"
  xl: "28px"
  gutter: "32px"
components:
  button-primary:
    backgroundColor: "{colors.blue}"
    textColor: "{colors.paper}"
    typography: "{typography.body}"
    rounded: "{rounded.sm}"
    padding: "11px 16px"
  button-primary-hover:
    backgroundColor: "{colors.blue-deep}"
  button-quiet:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.blue}"
    rounded: "{rounded.sm}"
    padding: "11px 16px"
  button-quiet-hover:
    textColor: "{colors.blue-deep}"
  button-sm:
    typography: "{typography.body-small}"
    padding: "6px 12px"
  field:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    rounded: "{rounded.sm}"
    padding: "10px 12px"
  tab:
    textColor: "{colors.ink}"
    padding: "0 18px"
  tab-active:
    backgroundColor: "{colors.manila-tab}"
  count-badge:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.manila}"
    rounded: "{rounded.pill}"
    padding: "1px 6px"
  header-bar:
    backgroundColor: "{colors.manila}"
    textColor: "{colors.ink}"
    height: "64px"
    padding: "0 32px"
  id-plate:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    rounded: "{rounded.sm}"
    padding: "14px 18px"
  routing-slip:
    backgroundColor: "{colors.manila-light}"
    textColor: "{colors.ink}"
    rounded: "{rounded.sm}"
    padding: "20px 22px 24px"
  stamp-posted:
    textColor: "{colors.green}"
    typography: "{typography.stamp}"
    rounded: "{rounded.stamp}"
    padding: "10px 16px"
  stamp-escalated:
    textColor: "{colors.red}"
    typography: "{typography.stamp}"
    rounded: "{rounded.stamp}"
    padding: "10px 16px"
  memo:
    backgroundColor: "{colors.paper}"
    rounded: "{rounded.sm}"
    padding: "22px 26px"
---

# Design System: Invoice-to-ERP Agent

## Overview

**Creative North Star: "The Interoffice Routing Slip"**

Every invoice moves through the office on a manila routing slip. Each station on the slip is initialled twice, once by the agent and once by plain code, and the last line is a rubber stamp naming the destination: posted to the ERP, the AP review desk, or an ERP write refused. The whole interface is that office: a manila header bar ruled in ink, white work sheets on pale stock, and the slip itself in light manila with ink rules. It deliberately refuses the sidebar-plus-step-timeline AI dashboard; the decision is shown as paperwork a clerk would recognise.

Density is that of a working AP desk, not a marketing page: three columns at desktop width (sample list, the invoice under its ID plate, the routing slip), compact 14-15px text, tabular figures throughout. Colour is office stationery. Manila and ink carry the structure, ballpoint blue marks what you can press, and the three severity inks (green, ochre, red) are the only other hues, reused identically wherever risk appears.

There is one authored motion moment. When the user processes an invoice, the stations are initialled in sequence about 130ms apart, each mark written on left to right, and the stamp lands last. The page opens on a finished sample run drawn at rest, and reduced motion always shows the end state. Everything else is still.

**Key Characteristics:**
- Manila, ink and white paper; the slip is the hero object.
- Two columns of initials per station (Agent, Code), handwritten in ink.
- A rotated rubber stamp as the only verdict: green for posted, red for escalation or refusal.
- One fixed ID plate and one severity ramp, reused everywhere.
- Ballpoint blue appears only on pressables and focus.
- Tabular figures everywhere; narrow Archivo widths for headings.

## Colors

Office stationery: manila folders, white sheets, ballpoint ink and two stamp-pad inks.

### Primary
- **Ballpoint Blue** (blue): the press colour. Filled primary buttons, quiet button text, links, the selected sample's border, text carets and every focus ring. Nothing that cannot be pressed is blue.
- **Pressed Ballpoint** (blue-deep): hover and pressed state of blue controls.

### Secondary
- **Folder Manila** (manila): the header bar, text selection, and the ink-on-manila count badge text.
- **Slip Manila** (manila-light): the routing slip surface and the review-queue header row.
- **Tab Manila** (manila-tab): hovered and active header tabs, a half-step darker than the bar.

### Tertiary (the severity ramp)
- **Posted Green** (green) with **Green Wash** (green-wash): low risk, the POSTED TO ERP stamp, and the "posted" queue outcome.
- **Ledger Ochre** (ochre) with **Ochre Wash** (ochre-wash): medium risk.
- **Stamp Red** (red) with **Red Wash** (red-wash): high risk, the AP REVIEW DESK and ERP WRITE REFUSED stamps, flagged stations, the cross mark, off-tolerance quantity rows, injected text and error notices.

### Neutral
- **Office Ink** (ink): body text, the 2px rules on the header bar and slip, the ID plate and table borders, handwritten initials.
- **Faded Ink** (ink-soft): secondary text on manila (station detail, slip meta, column heads).
- **Pencil Grey** (ink-muted): labels on white (plate terms, table heads, placeholders, sample sublines).
- **Paper** (paper): every work sheet: ID plate, invoice image, line table, fields, memo, queue.
- **Stock** (stock): the page behind the sheets.
- **Sheet Rule** (rule): idle borders on fields, samples and the line table.
- **Slip Rule** (rule-slip): lines between stations, hover borders, dashed dividers, scrollbar thumb.

### Named Rules
**The Ballpoint Rule.** Blue (#1f3fbf) is spent only on things you can press and on focus rings. Initials, headings, status and decoration never use it. Not every pressable has to be blue (the header tabs and data-source switch are ink on manila), but anything blue must be pressable.

**The One Ramp Rule.** Risk has exactly one scale: low green, medium ochre, high red. The slip, the stamp sub-line, the line table and the review queue all draw from it. Never introduce a fourth severity hue or a second green/red.

**The Stamp-Pad Rule.** A stamp is red for escalation or refusal and green for posted. There is no blue, ochre or neutral stamp.

## Typography

**Display / Body Font:** Archivo variable, loaded with its width axis (with system-ui, sans-serif)
**Handwriting:** Reenie Beanie (with cursive), for slip initials only

**Character:** A sturdy grotesque that narrows for headings the way a forms printer condenses a title, paired with a quick ballpoint scrawl that exists only where a person (or the agent) signs off.

### Hierarchy
- **Brand** (800, 22px, width 75%, -0.01em): the product name in the header bar, once.
- **Headline** (700, 19px, width 80%, 1.2): section heads such as "Routing slip" and "Pick an invoice".
- **Headline memo** (700, 21px, width 80%, 1.25, max 40ch): the policy question restated at the top of the answer memo.
- **Title** (700, 17px): ID plate values and the line-table caption (caption at width 80%).
- **Body** (400, 15px, 1.45): default text, buttons, tabs.
- **Body small** (400, 14px): station names, table cells, samples, notices, the "why" sentence (max 44ch).
- **Body long** (400, 16px, 1.6, max 68ch): policy answers.
- **Label** (600, 12px, pencil grey): plate terms, table and slip column heads. Sentence case, never uppercase-tracked.
- **Stamp** (800, 28px, width 70%, line-height 1): stamp verdicts in capitals; the 13px/600 sub-line returns to normal width.
- **Hand** (Reenie Beanie 400, 30px, line-height 1): station initials ("ag", "ok").

### Named Rules
**The Tabular Rule.** Tabular figures are set on the root (`font-variant-numeric: tabular-nums`) and apply everywhere: totals, quantities, timers, IDs. Amounts right-align in the plate and tables.

**The Ink Initials Rule.** Initials are handwritten in Office Ink, never blue. Flags are a drawn red cross, not handwriting.

**The Narrow Head Rule.** Headings narrow through the width axis (70-80%) rather than growing large; nothing on the desk exceeds 28px.

## Layout

A full-bleed manila header bar (min 64px, 32px side padding) sits over a page capped at 1600px with 28px 32px 48px padding. Sections are separated by 28px column gaps; stacks inside a column use 6px (lists), 12-16px (blocks).

- **Process desk** at desktop: three columns, sample list (240-300px), the invoice column (flexible), the routing slip (420-540px). Below 1280px the slip drops under the invoice column in the second track. Below 860px everything stacks with the slip second, before the invoice.
- **Policy**: question column (280-420px) beside the answer memo.
- **Review queue**: a full-width table; below 860px rows become stacked cards separated by ink rules.
- Header below 860px: tabs wrap to their own scrolling row beneath brand and data-source switch.

**The One Baseline Rule.** Invoiced, ordered (PO) and received (GRN) quantities for a line sit in one table row on one baseline, right-aligned, so a mismatch reads across, not between panels. An off-tolerance row washes red; the offending cell turns red bold.

**The Once Rule.** Nothing is labelled twice. A term appears once as a label (plate term, column head) and its value carries no repeated prefix; visible column heads that are redundant for assistive tech are hidden from it rather than read twice.

## Elevation & Depth

Flat paperwork. Depth comes from stacking sheets: white paper on stock, manila slip on stock, separated by 1.5px borders (rule colour when idle, ink when the sheet is authoritative: ID plate, memo, queue) and 2px ink rules on the header and slip. There is no ambient shadow vocabulary.

### Shadow Vocabulary
- **Selected sheet** (`box-shadow: 0 2px 6px rgba(31, 63, 191, 0.18)`): the chosen sample only, paired with its blue border. State, not decoration.

### Named Rules
**The Paper-Stack Rule.** Surfaces are flat. Hierarchy comes from border weight (1px hairline, 1.5px sheet, 2px rule) and ink versus rule colour, not from lift.

## Shapes

Nearly square stationery corners: 4px on every sheet, field, button and slip. The stamp has a slightly softer 6px corner, a 4px current-colour border and a fixed -4deg rotation. The pending-count badge is the only pill (11px). The severity swatch before a risk word is a 10px square at 2px radius. The upload drop zone and empty states use dashed 1.5px borders, the drawn look of an unfilled form.

## Components

### Buttons
Ballpoint and decisive.
- **Shape:** 4px corners, 1.5px border matching the fill.
- **Primary:** blue fill, white 700 text, 11px 16px padding; the "Process invoice" run button spans its column.
- **Hover / Focus:** fill and border shift to Pressed Ballpoint over 120ms; focus is a 2px blue outline at 2px offset. Disabled drops to 55% opacity.
- **Quiet:** white fill, blue text and border; hover tints to #eef1fb with deep-blue text. Used for the secondary decision (Reject) beside a primary Approve.
- **Small:** 14px, 6px 12px padding, for queue row actions.

### Header bar and tabs
Manila folder with an ink rule.
- **Tabs:** ink 600 text on manila, 4px transparent bottom border; hover and selected take Tab Manila, selected gets an ink underline. Arrow keys, Home and End move between tabs. Focus ring is inset (-4px).
- **Count badge:** ink pill with manila figures, 12px/700.
- **Data-source switch:** ink-outlined segmented control; the pressed segment is ink-filled with manila text.

### Inputs / Fields
- **Style:** white, 1.5px Sheet Rule border, 4px corners, 10px 12px padding; blue caret.
- **Hover / Focus:** border to Slip Rule on hover; on focus border and a 1px outline go blue.
- **Error:** a notice with 1.5px red border on Red Wash, dark-red text and a drawn alert icon.

### ID Plate (signature)
One fixed plate wherever an invoice appears: Vendor, Invoice, PO, Total, in that order. White, 1.5px ink border, a 1.6fr vendor column then three equal columns; 12px pencil-grey terms over 17px bold values; Total right-aligned. Missing values read "None" or "Not read", never blank. Below 860px it folds to two columns, all left-aligned.

### Routing Slip (signature)
Light manila sheet with a 2px ink border. Columns: number (26px), Station, Agent (54px), Code (54px), under a 2px ink rule; stations ruled in Slip Rule. A pass is handwritten initials ("ag" for agent, "ok" for code); a flag is a red drawn cross and the station name turns red. Before processing, seven blank stations show what will be checked. The foot holds a one-sentence "why" (max 44ch) beside the stamp; an optional agent's note follows under a dashed rule.
- **Motion:** on completion, each mark is written on via a left-to-right clip reveal (420ms, `cubic-bezier(0.16, 1, 0.3, 1)`), staggered 130ms per station; the stamp lands 200ms after the last station, scaling from 1.35 to 1 while fading in (320ms). Reduced motion shows the end state at once. While in transit, a single ink dot pulses beside a status line.

### Stamp
Capitalised verdict in width-70% Archivo 800 at 28px, 4px current-colour border, rotated -4deg, with a 13px sub-line carrying the reference and risk level. POSTED TO ERP is green; AP REVIEW DESK and ERP WRITE REFUSED are red.

### Severity mark
A risk word in 13px/700, preceded by a 10px square swatch in the same colour (low green, medium ochre, high red). Used in the queue and echoed in the stamp sub-line.

### Review queue
White table with a 1.5px ink border and a Slip Manila header row of 12px labels; 1px hairlines between rows; amounts right-aligned; reason text capped at 46ch. Row actions are a small primary (Approve) and small quiet (Reject); resolved rows show a green or red outcome word in place of buttons.

## Do's and Don'ts

### Do:
- **Do** show an invoice through the ID plate (Vendor, Invoice, PO, Total), the same plate every time.
- **Do** draw every risk indication from the one ramp: low green #2E7D4F, medium ochre #8A5400, high red #C8312B.
- **Do** keep invoiced, ordered and received quantities on one row and one baseline.
- **Do** reserve ballpoint blue #1F3FBF for pressables and the 2px focus ring.
- **Do** write initials in Reenie Beanie in Office Ink, and flags as a red drawn cross.
- **Do** stamp red for escalation or refusal and green for posted.
- **Do** keep tabular figures on everywhere and right-align amounts.
- **Do** keep the one motion moment: stations initialled ~130ms apart, stamp last; reduced motion shows the end state.

### Don't:
- **Don't** build a sidebar plus step-timeline AI dashboard; the decision is a routing slip.
- **Don't** colour initials, headings or status blue, or anything that cannot be pressed.
- **Don't** add a fourth severity colour or a separate green/red for status.
- **Don't** label a value twice (a term as label and again as a prefix in the value).
- **Don't** add ambient drop shadows; sheets are flat and separated by rules.
- **Don't** add a second animated moment; the rest of the interface is still.

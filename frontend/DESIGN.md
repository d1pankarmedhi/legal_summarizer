# ClauseSense Design Direction

## Product read

ClauseSense is a contract review desk for legal ops analysts, founders, and consultants who need to know what a specific clause says without reading the whole agreement. It is a working utility, not a marketing site.

**Design Read:** Reading this as a legal contract review workspace for busy document readers, in an ink-and-vellum editorial desk style, with dial **ENERGY 2 / RHYTHM 1 / MOTION 1**.

## Identity

The page is an ink-colored desk with one continuous vellum sheet resting on it. The left side of the sheet is a tinted setup pane (document and clauses), and the right side is the untinted brief surface (streaming summaries). A warm rust accent appears only on active state, citations, focus rings, and errors.

**Identity motif:** the section mark (`§`) inside a cream block on the dark desk, repeated through section numbering, citation markers, and italic serif numerals. The editorial voice comes from Newsreader for display and citations, paired with Public Sans for interface text.

## Dials

| Dial | Value | Reason |
|---|---|---|
| ENERGY | 2 (Balanced) | The dark desk and large serif display give the workspace presence, while the pale sheet keeps legal reading calm. |
| RHYTHM | 1 (Uniform) | One real workflow runs from document to clauses to review. The two-pane sheet keeps the structure predictable. |
| MOTION | 1 (Hover and state only) | No looping pulses, blinking carets, or card entrance animations. Streaming text and active-row tint carry the change. |

## Palette

| Token | Value | Reason |
|---|---|---|
| Desk | `#13241d` | Deep bottle-green ink frame that makes the pale sheet read as paper on a desk; not a generic dark dashboard. |
| Sheet | `#faf7f0` | Warm vellum sheet for sustained reading, with enough contrast against the desk for clear separation. |
| Tint | `#eef0e5` | Quiet sage-tinted setup pane that separates inputs from the brief without a second card. |
| Ink / Ink 2 | `#16231c` / `#3a463e` | Primary headings and body text, calibrated for long reading. |
| Muted / Faint | `#556055` / `#636d61` | Secondary and tertiary text, verified at 4.5:1 or better on sheet and tint. |
| Line / Line strong | `#d9d5c6` / `#878a79` | Hairlines for editorial dividers; stronger borders for interactive controls at 3:1 or better. |
| Accent (rust) | `#9a3c1f` | One deliberate accent for active streaming state, citation section marks, focus rings, and errors. |
| Ok | `#446b52` | Used only on real status dots marking reachable services. |

The only shadow belongs to the outer sheet (it sits on the desk). Summary entries are editorial rows separated by rules, not floating cards. Light working surface is a deliberate choice tied to the printed-document identity, so no dark theme toggle is shipped.

## Typography

- **Newsreader Variable** for the brand, section headings, clause titles, citation marks, and italic numerals. Its editorial contrast suits contract reading and is bundled locally via Fontsource.
- **Public Sans Variable** for body copy, controls, and notes. It stays neutral and legible at 12 to 15 px without competing with the serif voice.
- **System monospace** only for page numbers, timing values, and model strings where tabular alignment matters.

## Layout and hierarchy

- One sheet with two panes: setup on the left (approximately 380 px), brief on the right. On narrow widths the sheet stacks setup above review without horizontal overflow.
- Clause presets are a quiet checklist, not filled pill chips. Selected rows gain a sheet-white ground, hairline border, and an ink check box.
- Done summaries are editorial rows on the sheet; no card boxes. Only the actively streaming clause lifts into a light rust-tinted block so attention lands on live writing.
- All numbers shown are real pipeline data (pages, sections, chunks, timings). No fabricated stats, testimonials, or decorative navigation.

## Interaction and motion

- Native buttons, inputs, links, and `<details>` summaries only. Every control has hover, active, focus-visible, and disabled states.
- No infinite animation. The streaming caret and status dot are static. Transitions are limited to color and border changes on state.
- `prefers-reduced-motion: reduce` disables all transitions.
- Empty, loading, streaming, error, and not-found states each explain the cause and the next action.

## Copy rules

- No em dashes in interface copy.
- No buzzwords or unsupported claims. Copy describes the real pipeline (text layer first, BM25 plus Qdrant fusion, citations from retrieval).
- Honest placeholders and specific button labels: “Choose PDF”, “Summarize clauses”, “Update summaries”, “Download report”.

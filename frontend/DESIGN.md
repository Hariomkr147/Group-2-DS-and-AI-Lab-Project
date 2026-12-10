# Design: Bright classroom

Clean white working surfaces, saturated teal for every action, and a marigold highlighter for "this one": the selected concept, a hint, a mastered subject, the threshold on a mastery bar. Tokens live at the top of `src/styles.css`; nothing else defines colour.

## Type

- **Bricolage Grotesque** (variable, self-hosted in `src/fonts`): `h1`, `h2`, the brand name and scores only.
- **Figtree** (variable, self-hosted): everything else, including labels, buttons, replies and data. Body 16px, replies 16.6px at 1.65 line height.
- Fixed rem scale in the app (h1 2.25rem, h2 1.5rem); only the sign-in headline is fluid.

## Colour roles

| Token | Light | Dark | Use |
|---|---|---|---|
| `--paper` | #f4f8f7 | #0c1716 | page ground |
| `--sheet` | #ffffff | #13211f | panels, inputs |
| `--ink` / `--quiet` | #0f2420 / #4b5f5a | #ecf5f2 / #a7bcb6 | text / secondary text |
| `--accent` | #0b7a6d | #3fcfb9 | primary buttons, links, focus, current tab |
| `--wash` | #e3f4f0 | #1a3a35 | learner bubbles, hover, selected tab |
| `--mark` / `--mark-wash` / `--mark-ink` | #ffb703 / #fff0c2 / #6b4800 | #ffc83d / #3a2f0c / #ffd774 | highlighter: selection, hints, mastered, thresholds |
| `--error` / `--error-bg` | #b3261e / #fde9e7 | #ff9b8f / #3d1c19 | errors |

All text pairs meet WCAG AA (4.5:1) in both themes.

## Shape and depth

Controls 12px radius, buttons fully rounded, panels 20px. One soft shadow (`--shadow`) on the study panel, open side-panel cards and the sign-in form; nothing nests a card inside a card.

## Motion

One moment: a reply arriving. New turns and live pipeline steps rise in with a short blur (480ms, exponential ease-out); turns loaded with an old chat do not animate. Buttons lift 1px on hover and press to 98%. The sign-in page enters once. Everything stops under `prefers-reduced-motion`.

## Rules

- No gradients on buttons or text, no violet, no coloured bar down one side of a box.
- Icons come from the SVG sprite in `components/Icon.jsx`, never Unicode glyphs or emoji.
- Teal means "you can act"; marigold means "look here". Don't swap them.

# UI Modal Forms

Apply these conventions to all modal forms across the project:

- Use the shared `.mp-form-dialog` structure: dialog, `.mp-form-dialog__body`, `.mp-form-dialog__header`, `.mp-form-dialog__scroll-body`, and `.mp-form-dialog__footer`. Keep the header and footer fixed while only the body scrolls.
- Keep modal widths on the shared size variants: default for standard forms, `--compact` for confirmations or short forms, and `--wide` only when the form genuinely needs more room. Do not add one-off modal widths without a clear content need.
- Use the global `.form-grid`: one column on small screens and two equal columns on desktop. Use only `form-grid__cell--half` and `form-grid__cell--full`; long text, notes, and multi-choice groups should span full width. Do not introduce quarter, third, two-thirds, or 12-column form layouts.
- Keep modal headers consistent: concise title, optional muted description, and the shared close control with an accessible label.
- Keep footer actions in a consistent order: secondary/cancel action first, primary/submit action last. Use `.btn-secondary` and `.btn-primary`; do not invent modal-specific button styles. On narrow screens, actions should stack and fill the available width.
- Reuse the shared spacing, typography, and colors from `static/css/input.css`; avoid per-template overrides for modal structure. Update generated `static/css/app.css` with `npm run build:css` when changing shared CSS.
- Preserve form-specific behavior, validation, field names, modal IDs, and permissions while normalizing layout.

When changing modal conventions, add or update focused tests for the shared grid or modal behavior and run the relevant template tests.

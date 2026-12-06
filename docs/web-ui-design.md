# Embykeeper Web UI — design contract

## Scope
An incremental refinement of the existing management console, not a new promotional site. The current green/neutral palette, backend, application routes, configuration editing, terminal, scheduling, and existing interactions are retained. The linked LSF Website Design skill is a methodology reference, not a visual site to reproduce.

## Design direction
A quiet operations console: a stable application shell and readable task states rather than decorative dashboards. Desktop navigation occupies a consistent 208px rail; under 1000px it becomes a compact horizontal navigation. Group modules by user task (check-in, media, Telegram automation, notifications). Give each group a shared surface instead of equal-weight floating cards. Place account selection before statistics. Do not introduce synthetic metrics.

## System
Use existing semantic CSS color variables (light/dark) and an 4/8/12/16/24/32 spacing scale. Panel radius 10px; controls 7px. Use one primary action per local task, neutral secondary actions, and semantic green/red/amber only for real status. Keep data, labels, and controls aligned. No gradients, ornamental illustration, animated icons, hover lift, or newly hand-drawn icons. Native focus, dialog, and existing accessible controls are retained.

## Interaction and typography
Use the existing UI controls and APIs, preserve the current focus when service status refreshes, announce only changed status text, and put account context above per-account counts. Do not show zero as a confirmed count before the worker responds. Keep button and navigation labels together; wrap long site names and detail text. Use tabular numerals for counters, clear mobile action rows, and reduced-motion support. A failed request must not be presented as applied.

## Evidence and limitations
Methodology: LSF Website Design v37, `references/unslop-审查法.md`, `references/排版细节.md`, `references/以人为中心的交互设计.md` and `references/制作流程.md` (https://github.com/leishifu666/lsf-website-design). This is an existing-component refinement: no external component code has been imported, no new imagery or complex motion is required. Existing CodeMirror and xterm integrations remain. The full independent reviewer/Ego Lite/AI Studio pipeline and source-reuse quota are not certified in this environment. No external model receives configuration or credentials.

## Validation
Preserve previous functional browser tests. Capture real container screenshots at 375/768/1440 CSS px in both themes, verify widths 320/390/1200 too, check the navigation geometry and all seven service modules, and retain offline browser asset and configuration/terminal tests. Review actual screenshots before treating visual quality as independently verified. Do not merge/publish until the current CI succeeds.

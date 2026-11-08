# Time slots repairs — 6 November 2026

User approved a single Monday–Saturday entry per weekday, with that day's intervals shown on selection. These are recurring weekday slots, not dated occurrences. No schema/API change is needed.

Replaced the all-days repeated list and horizontal filters with a left weekday selector and a right interval table. Monday opens initially. Each weekday has its slot count; empty days remain selectable and explain how to create slots. The table uses one abbreviated row-group header spanning all intervals. Native buttons retain focus after selection and expose their pressed state; the result region announces the selected weekday. Existing edit/delete handlers and validation remain unchanged. The footer explains that edits apply every week and require confirmation.

Replaced hard-coded light backgrounds with theme tokens for the library, statistics, creation form, weekday checkboxes, inputs, preview, table, hover states, badges, action buttons and slot dialogs. Mobile keeps the weekday selector at the left and allows the labeled, keyboard-focusable interval table to scroll horizontally.

Verification: `node tests/prepare.cjs`, `node --check tests/frontend.js`, `node tests/test_slots.cjs`, `node tests/check_input.cjs`, `node tests/check_frontend.cjs`, `node tests/test_sprint2.cjs`. Slot fixture checks cover six selectors, row grouping, empty Saturday, keyboard/focus, theme colors at 1440/768/390, edit prefill, overlap rejection without writes, delete cancellation, server 409/retry, successful deletion and mobile dialog. Screenshots use synthetic data and mocked APIs. No real slots were created, edited or deleted. No new live database regression run for this UI-only change.

Local app rebuilt for user review. Changes remain on the existing review branch; no remote push/merge. Rollback restores renderSlotTable/setupSlotActions and removes campus-slots-repair CSS. Existing endpoints and database require no rollback.

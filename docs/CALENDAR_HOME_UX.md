# Calendar-first home — 6 November 2026

## Approved design

The user approved Calendar + widgets. After login the calendar is the main content, with a compact source selector and refresh action. Search filters, class editing and administrator preparation/generation/publication controls are native disclosures. Existing handlers, selectors, roles, confirmation dialogs, endpoints and payloads are retained. Disclosure choices persist while navigating and reset on logout.

Desktop: weekly calendar with a 254px overview column. Tablet: overview cards below the calendar. Mobile: existing authorized agenda, followed by stacked overview cards. Light and dark themes use existing theme tokens. Widgets avoid the legacy global aside styling. Class cards prioritize course, time, group and room; instructor details remain in the dialog and mobile agenda.

## Real data and limits

All widgets derive from the server-authorized loaded week, before search filters. The count is the selected week, not an institution-wide total. Today is counted only within the current week. Up next selects the first ongoing or future class within the loaded week; it does not promise to search future unloaded weeks. Simultaneous classes are represented by one class in this widget; the calendar retains them all. Times use the browser local timezone, consistent with the existing calendar. Refresh updates the snapshot.

Administrators see the working draft by default and may select Published. Teachers/students receive only their published classes from the existing API. Status shows the actual publication version/date and clearly distinguishes the displayed draft. Missing student-group assignment is explained. No invented conflict count, attendance, AI score or publication readiness is displayed.

## Verification

- `node tests/prepare.cjs` and `node --check tests/frontend.js`.
- `node tests/test_planning.cjs`: all three roles, filters, disclosure controls, calendar details/focus, publication, generation, error/retry, read-only personal scope. Metrics tested for empty, past, ongoing and future classes. Widget details open without writes and return focus on Escape.
- Planning screenshots at 1440/768/390 for all three roles in light/dark themes; no document overflow. Screenshots use synthetic API data and a fixed Monday 09:30 browser clock to show an ongoing class; these are not real university records.
- `node tests/check_input.cjs`, `node tests/check_frontend.cjs`, `node tests/test_conflict_ux.cjs`, `node tests/test_login.cjs` passed.
- `python -m pytest -q test_planning.py::test_live_browser_generation_publication_and_personal_views --tb=short`: 1 passed in 22.83s against a separate disposable PostgreSQL container. Password login for three roles, catalog CRUD, manual class CRUD/cancel, generation, publication and personal schedule isolation. Test container removed afterward. This live run precedes the final disclosure-reset-only change.

Local app is rebuilt for review. No real schedule generation/publication, migrations, remote push or merge. Changes remain in the existing review branch. No Firefox, Safari or screen-reader certification. Rollback is scoped to `campus-calendar-home` CSS, `campusHomeMetrics`, `campusHomeLayout`, disclosure state and their call sites; the backend requires no rollback.

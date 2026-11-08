# Administrator workflow — 5 November 2026

## Approved slice

Help administrators move from preparation to draft creation, checking and publication. Keep the current backend, role scope, confirmations, filters and schedule-write behavior.

The weekly page now replaces the decorative admin banner with four actionable steps. When a saved draft exists, the primary action opens Conflict check. An expandable preparation checklist links to courses, groups, instructors, rooms and time slots, showing active record counts. Empty catalogs are highlighted and failed/unloaded datasets remain explicitly unverified. With an empty draft, preparation is expanded by default. Saved teaching loads have a separate link because manual assignments are also supported.

Removed duplicate generation/time-slot actions from the planning page header; the legacy calendar retains its controls. Existing toolbar actions remain available. Publish still opens the existing confirmation dialog and performs the same server validation. Merely opening preparation or navigating through steps performs no schedule write.

## Scope of guidance

Counts establish only that catalog records exist. They do not certify room fit, available capacity, instructor availability, workload coverage, feasibility or freshness relative to publication. Conflict checking remains an explicit read operation; no step is automatically marked validated. Existing published version is labelled as an existing official version, not proof that the current draft matches it.

Student/instructor screens are unchanged by this admin-only slice. This is a first usability iteration to review with the user, not a usability certification.

## Verification

Added planning fixture assertions for four steps, hidden duplicate header controls, preparation disclosure/focus, missing/unloaded data distinction, and publication cancellation without writes. Ran the checked-in Node/browser sequence using bundled Node/Playwright and Edge with synthetic API responses. Captured the actual application at 1440/768/390 in light/dark themes; no document overflow in those fixtures. Backend tests were not repeated for this frontend-only slice; the previous 120-test run predates this change.

No database migrations, production writes, secret changes, remote pushes or merges. The local app container is rebuilt for review after checks. Rollback removes `campus-admin-workflow`, `campusAdminWorkflow` and its wiring, restores the admin banner and prior header condition. APIs and database do not need rollback.


## Follow-up: conflict check to publication

The conflict screen now prioritizes opening the draft for corrections when conflicts are reported. With no reported conflicts and a supported publication endpoint, it offers Continue to publication. This opens the existing confirmation; only Validate & publish writes. An empty draft can still produce an empty conflict result: server validation remains authoritative and rejects empty drafts. No claim of full publish readiness is made.

Cancel/Escape restores focus to the invoking button. Server errors stay inside the dialog with retry available. Successful publication from Conflict check returns to the working timetable and announces the published version. Student and instructor actions are unchanged.

Verified with `node tests/test_conflict_ux.cjs`, `node tests/test_planning.cjs`, `node tests/check_input.cjs`, and `node tests/check_frontend.cjs` after `node tests/prepare.cjs`. Browser tests use synthetic API responses: supported/unsupported actions, conflict and empty results, cancel without writes, focus restoration, failed publication, successful publication with one write, and all three roles. Conflict screens checked at 1440/768/390 in light/dark modes. These checks do not constitute a new live database publication test. No real timetable was published during verification.

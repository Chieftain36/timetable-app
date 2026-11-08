# Campus Workspace — first design slice

Approved direction: light university workspace with restrained purple accents and the existing optional dark theme. Branch: `codex/campus-workspace-design`.

## Scope and implementation

1. Keep the existing vanilla HTML/CSS/JavaScript stack and all API contracts.
2. Add a responsive welcome section and decorative CSS calendar to the login screen. The illustration is decorative, not live schedule data.
3. Refine navigation selection, typography, surfaces, filters and timetable cards using a scoped style block in `index.html`.
4. Add finite entrance animations and hover/press feedback. All animation and transitions are disabled with `prefers-reduced-motion: reduce`.
5. Preserve existing event handlers, IDs, input names, account roles, confirmation dialogs and write operations.

Palette: background `#F7F7FB`, ink `#202235`, secondary text `#5B6175`, primary action `#6D3BF5`. System fonts avoid additional downloads. No animation library, remote assets or new runtime dependencies were added. Animata, Aceternity, Eldora and React Bits informed the discussion; their component source was not copied.

The login stacks on narrow screens. Tablet/mobile weekly calendars retain readable column widths and scroll inside their panel; the existing Day view remains available. Catalog tables retain horizontal scrolling. This slice does not implement a new mobile agenda or replace the generator workflow.

## Verification on Windows / Edge

Executed with bundled Node.js and Playwright, `BROWSER_EXECUTABLE_PATH` pointing to installed Microsoft Edge:

- `node tests/prepare.cjs`
- `node tests/check_input.cjs`
- `node tests/check_frontend.cjs`
- All nine browser suites: `test_login`, `test_sprint2`, `test_slots`, `test_instructor_picker`, `test_users`, `test_manual`, `test_catalog`, `test_generation_security`, `test_planning`.

All passed. This is the full checked-in package test sequence, invoked directly because `npm` is unavailable on PATH. Bundled Playwright supplied the browser test dependency; `npm ci` was not run successfully.

Additional local visual QA captured login at 1440/768/390 px, and populated calendar at those widths in light/dark themes. Assertions verified no document horizontal overflow, reduced-motion disabling CSS animation, and login keyboard field order. Screenshots and local QA runners are in ignored `test-results/`.

All browser data and authentication tokens came from synthetic fixtures with intercepted API responses. No live database, generation, publication or production records were used. Backend tests were not rerun for this presentation-only change. This is not a full accessibility or performance certification. Mobile navigation focus behavior and every dialog's keyboard flow have not been independently audited in this slice.

## Review and rollback

## Stage six — motion and loading polish

Added one shared accessible loading presentation to timetable, generation, teaching-load, availability and conflict reads. Skeleton shapes are decorative and hidden from assistive technology; the real request label is a polite status. Loading ends through existing request handlers, without fake percentages or artificial delays. A finite opacity pulse avoids endless background motion, and the global reduced-motion rule disables it along with all other transitions.

Unified button press/hover timing and notification entrance/theme surfaces. The login illustration has a finite CSS entrance. Catalog empty tables explain where to create the first record. No animation library, network assets or API changes were added.

The checked-in browser suites passed with mocked APIs; conflict UX tests now explicitly assert loading semantics, reduced-motion disabling and normal-motion animation. Captures cover loading at 1440/768/390 with responsive transitions settled. The local container was rebuilt for review; no records, credentials or database schema were changed. This stage is visual polish, not the final full project acceptance audit.

Rollback: remove `campus-workspace-stage-six`, replace `campusLoadingMarkup` calls with the prior loading text and restore the catalog empty-cell copy.

## Stage five — availability and conflict guidance

Instructor availability now has a text-and-color legend, semantic state attributes, styled slot controls, a persistent save/unsaved indicator and inline feedback preserving choices on failed writes. Existing state cycling, unavailable-slot limit, minimum workload time, payloads and navigation guards are unchanged. Availability read errors replace the loading state with a retry; stale/session-mismatched results are ignored.

Admin conflict checking now presents readable conflict cards with escaped server reasons, known class labels (raw class ID fallback when not in cache), a next-step suggestion and links back to the working draft. Guidance maps actual backend types: room/instructor/group double booking and room-capacity violations. The interface explicitly states that this endpoint checks capacity and overlapping resources, while publication performs additional validation. Empty, loading, error/retry states and stale-read protection are provided. No automatic fixes or publication occur.

Added `tests/test_conflict_ux.cjs` to the package test sequence, covering reasons, safe escaping, read-only retries, empty state, response-after-navigation and responsive light/dark rendering. Extended availability regression checks for state markers, unsaved/saved indicators and 1440/768/390 captures. The complete checked-in Node sequence passed using bundled Playwright and installed Edge against synthetic API fixtures. No real availability or schedule records were edited for verification; backend policy tests were not rerun for this frontend change.

Stage-five rollback: remove the new stage-five styles, restore previous availability presentation/feedback and `renderConflicts`; remove the new package test entry if reverting the dedicated suite. Database/API rollback is unnecessary.

## Stage four — desktop timetable inspection

Calendar cards now include time range, course name, group, room, instructor and an explicit locked badge where applicable. The current day has a top accent and Today label. In the planning calendar, cards are native buttons that open a read-only class-details dialog; the mobile agenda has a corresponding Details button. The dialog is built only from the authorized schedule rows already loaded for the current role/source, with escaped text. Native modal keyboard behavior, Escape and explicit close restore focus to the trigger. No new write requests or edit permissions are introduced.

Active group/instructor/course/room/search filters appear as removable chips. Removing a chip updates the same planning filter state and restores focus to its associated field. Calendar/list filtering contracts are unchanged.

Expanded existing `test_planning.cjs` with all-role details checks, mouse/Enter/Escape, focus restoration, non-admin record isolation, zero writes on details inspection and individual filter removal. Existing Node/browser regression suites passed. Synthetic visual fixtures cover 1440/768/390 and light/dark calendar/dialog views. No production records or backend policies were changed. Local container rebuilt to expose this stage for review; no remote push or external deployment.

Rollback stage four: remove `campus-workspace-stage-four`, details/chip rendering and `openPlanningSessionDetails`; restore the prior calendar card markup. The database and endpoints need no rollback.

## Stage three — mobile agenda and keyboard access

On screens up to 600 px the existing calendar displays a day-grouped agenda using the same authorized and filtered rows. Each card includes start/end time, course, group, room, instructor and locked state. Week/day navigation, weekend visibility and filters retain existing semantics; larger screens retain the grid. Administrative writes remain in the existing class list and dialogs; the agenda introduces no new endpoints or write actions.

The mobile navigation now moves focus inside its dialog, makes the main content inert, wraps Tab/Shift+Tab, restores focus on Escape/close and clears modal state when resizing to desktop. Account-menu Escape restores focus to the account trigger. Timetable loading is announced as a status; failed reads offer an explicit retry without writing data.

Added regression assertions in `tests/test_planning.cjs` for all three roles: mobile agenda scope, filtering, keyboard wrap, focus return, background inertness, desktop resize recovery and failed-read retry. Updated the two VM fixture environments with a media-query listener stub. The full existing Node/browser sequence and extra responsive visual fixture runs passed. API fixtures are synthetic, not evidence of live data mutations. No backend or database changes in this stage; local container rebuilt for review. Screen-reader testing and a full accessibility audit remain outstanding.

Rollback stage three by removing `campus-workspace-stage-three`, the agenda rendering block and the new menu focus/inert/retry logic. Keep stages one/two and existing backend behavior.

## Stage two — management and generation

Extended the same visual direction to existing catalog creation forms, saved-record tables, user/catalog edit/delete actions, shared dialogs, generator preferences, teaching-period inputs, room rules and student-group links. Removed duplicate catalog headings. Added a form heading, table caption and actual record count; IDs, field names, payloads, validation and mutation handlers are unchanged. The generator retains its existing replacement confirmation and publication behavior.

Validation: reran the complete eleven-step checked-in Node test sequence successfully, including all nine browser suites, against mocked APIs. Extra visual QA exercised Courses, Rooms and Student groups at 1440/768/390 px in light/dark themes, edit dialogs, and reduced-motion behavior. Generator responsive captures came from `test_planning.cjs`. Additional runs after visual corrections covered catalog and generator behavior. Browser tests do not establish live write correctness; no real records were created, edited, deleted, generated or published.

Rebuilt the local app container to make the approved design visible at `http://localhost:8000`; database credentials and schema were not modified during this design stage. No external deployment or GitHub push.

Stage-two rollback: remove `campus-workspace-stage-two` styles and revert the presentation markup in `renderEntityTable` / `renderEntityView`. Keep stage-one changes and data handlers.

Review `index.html` and the local screenshots before deployment. No merge, remote push, migration or deployment was performed. To reverse the presentation change manually, remove the `campus-workspace-design` style block, the `campus-welcome` section and the `campus-login-note` paragraph; application handlers are unchanged.

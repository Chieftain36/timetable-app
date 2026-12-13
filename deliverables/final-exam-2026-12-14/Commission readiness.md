# Commission readiness verification

Verified 2026-12-14 01:51 UTC+05

Public URL: https://timetable-app-oa6b.onrender.com/

API checks: 29/29 passed. Browser views: 10 opened across four roles. No JavaScript page errors were recorded.

## Verified access

- Admin, Instructor, Student and a dedicated examination Coordinator account authenticated on Render.
- Coordinator workload returned HTTP 200. Its timetable access and user-list access returned HTTP 403.
- Student and Instructor user-list access returned HTTP 403.
- Published timetable and both PDF/XLSX export endpoints returned HTTP 200 for the three timetable roles.
- Room free/occupied filters, workload, change requests, versions and publication preview returned HTTP 200.
- Solver preflight and Gemini explanation returned HTTP 200; Gemini returned a nonempty answer.

## Submission readiness

- Dedicated credentials and ready-to-copy comments are stored privately in test-results/exam-access, excluded from Git.
- The public task document contains no credentials.
- Tasks 12–14 require a resettable examination copy. A second hosted database and its reset workflow have not been provisioned or verified.
- Course submission URL has been requested. No LMS files or comments have been posted.
- Existing presentation and video were retained as requested.

## Check details

- Admin login — HTTP 200
- Admin /api/v1/users — HTTP 200
- Admin /api/v1/planning/timetable?source=published&week_start=2026-12-07 — HTTP 200
- Admin /api/v1/insights/export?source=published&format=pdf&week_start=2026-12-07 — HTTP 200
- Admin /api/v1/insights/export?source=published&format=xlsx&week_start=2026-12-07 — HTTP 200
- Admin /api/v1/insights/rooms/availability?source=university&status=free — HTTP 200
- Admin /api/v1/insights/rooms/availability?source=university&status=occupied — HTTP 200
- Admin /api/v1/planning/versions — HTTP 200
- Admin /api/v1/planning/publication-preview — HTTP 200
- Admin /api/v1/planning/change-requests — HTTP 200
- Admin /api/v1/planning/notifications — HTTP 200
- Admin /api/v1/courses — HTTP 200
- Admin /api/v1/teaching-loads — HTTP 200
- Solver preflight — HTTP 200
- Gemini live answer — HTTP 200
- Instructor login — HTTP 200
- Instructor /api/v1/users — HTTP 403
- Instructor /api/v1/planning/timetable?source=published&week_start=2026-12-07 — HTTP 200
- Instructor /api/v1/insights/export?source=published&format=pdf&week_start=2026-12-07 — HTTP 200
- Instructor /api/v1/insights/export?source=published&format=xlsx&week_start=2026-12-07 — HTTP 200
- Student login — HTTP 200
- Student /api/v1/users — HTTP 403
- Student /api/v1/planning/timetable?source=published&week_start=2026-12-07 — HTTP 200
- Student /api/v1/insights/export?source=published&format=pdf&week_start=2026-12-07 — HTTP 200
- Student /api/v1/insights/export?source=published&format=xlsx&week_start=2026-12-07 — HTTP 200
- Coordinator login — HTTP 200
- Coordinator /api/v1/users — HTTP 403
- Coordinator /api/v1/insights/workload?source=university&source_term=2026-2027%201%20term — HTTP 200
- Coordinator /api/v1/planning/timetable?source=published — HTTP 403

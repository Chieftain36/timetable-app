# University Timetable — Sprints 4–7

Sprint 7 adds owner-scoped PDF/Excel exports, room availability, instructor
workload, statistics and an administrator audit history. See
[the Sprint 7 guide](docs/SPRINT7_RU.md) for scope, roles and verification.
Existing databases need the separately reviewed `migrations/006_sprint7.sql`
upgrade for coordinator accounts and audit history. Startup does not migrate
databases or reconstruct earlier history.

Complete FastAPI + Pydantic v2 + PostgreSQL application with an English interface.
This archive contains separate source files, tests, schema and launch scripts.

## Existing installation: read this first

**Sprints 4–5 require a database schema update.** Replacing only index.html is
not sufficient. Follow [the Sprint 4–5 upgrade guide](docs/SPRINT4_5.md#upgrade-an-existing-installation). Keep your existing .env and database.
Do not use the older version-specific update instructions from previous releases.

Latest test evidence: [Sprints 1–5 verification report (Russian)](docs/SPRINTS_1_5_VERIFICATION_RU.md).

## First installation

Start Docker Desktop with Linux containers, extract this archive, and open
PowerShell inside timetable-app:

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

Open http://localhost:8000. On a first installation, start.ps1 creates a
private .env with generated database, JWT and bootstrap administrator credentials.
If .env already exists, the script preserves it unchanged. The script does not
print passwords or other secrets. For initial administrator login, view the local
.env privately (never paste, share, commit or screenshot its values). Do not
assume that an existing or complete project archive is safe to share.
The first Docker build needs internet; the site's styles are embedded locally.
API documentation: http://localhost:8000/docs.

## Local secrets and safe Git preparation

The real .env is private and must never be added to Git or sent with a project
archive. .env.example contains dummy placeholders only. The .gitignore excludes
.env, database dumps, old index.before-*.html copies, and sensitive archives.
The .dockerignore keeps these out of the Docker build context; keep the existing
docs and tests exclusions as well. Inspect Git's staged file list before the
first commit and do not publish secrets, dumps, tokens or credential screenshots.

WARNING: Complete project archives can contain real .env files, database dumps,
credentials, or earlier backups even if .gitignore and .dockerignore are present.
An older archive of this project includes such private files. Treat all existing
project archives as sensitive until their contents have been inspected. Do not
upload or commit archives containing credentials or university records. Build
a separate sanitized source-only archive with private files excluded.

This setup uses PostgreSQL 16 in Docker Compose with a persistent named volume
(timetable-data). Do not remove or recreate that volume during Git preparation.
Changing .env alone does not rotate the password inside an initialized database.
Use the separately reviewed credential-rotation procedure only after approval.


## Rooms

Select Room type, Building and Room number; enter Capacity.

- Practical: blocks D–I, floors 1–3, rooms 01–12 on each floor.
  Examples: D101–D112, D201–D212, D301–D312, through I312.
  Capacity: a whole number from 5 to 25 inclusive.
- Lecture: blocks A–D, floors 1–2. Valid names: A1, A2, B1, B2, C1, C2, D1, D2.
  Capacity: a whole number from 1 to 70 inclusive.

The API and PostgreSQL enforce these combinations. Existing unclassified rooms
remain stored and usable; migration does not rename them or change capacities.
To reclassify an old room, PATCH /api/v1/rooms/{id} with room_type, name, building
and a valid capacity. Changes cannot invalidate its existing scheduled classes.
Groups still require 5–50 students. A practical room cannot hold a group larger
than its capacity; such an assignment is rejected.

## Accounts and instructor availability

Create users in Users. To add an instructor profile, open Instructors, select the
existing instructor account by email and enter its department. UUIDs are selected
automatically. Swagger Example Value contains sample IDs, not database records.
Users has Edit/Delete actions; admin accounts cannot be deleted. Linked profiles
and scheduled classes may restrict other changes. Instructors can be deactivated
with confirmation and reactivated using Activate.

Sign in with an active instructor account and open My availability. Click a slot
to cycle Available → Unavailable → Preferred and save. Both manual scheduling and
automatic generation reject unavailable slots. Deadline, unavailable-slot limits
and workload constraints apply. Already scheduled slots cannot be marked blocked
until the administrator moves or removes those classes.

## Manual scheduling

Open Weekly timetable and click Add class. Select the course, group, instructor,
room and time slot, then save. The chosen entities must be active.

Each class has Edit and Delete buttons. Editing pre-fills the form and updates
that single class; it does not regenerate the timetable. Deletion requires
confirmation; batch deletion is also available. Lists and the weekly grid update
without a full page reload.

Saving rejects:
- Room, instructor or group overlaps, including partial interval overlaps.
- Instructor unavailable slots, inactive entities and Sunday slots.
- Insufficient room capacity.
- Instructor workload or course/group curriculum limits.

Failures keep the entered values and the existing schedule unchanged. Concurrent
writes are serialized in PostgreSQL. Conflict check reports room/instructor/group
conflicts. Automatic generation remains available and respects availability.

## API

POST /api/v1/schedules and PATCH /api/v1/schedules/{id} are admin-only.
POST requires course_id, group_id, instructor_id, room_id and time_slot_id (UUIDs).
PATCH accepts one or more of those fields. Both return the saved IDs, id and
created_at; GET /api/v1/schedules returns the expanded display fields.
Conflicts return 409, invalid input 422 and missing records 404.

Room input includes room_type (practical or lecture; default practical), name,
building, capacity and is_active. Building must match the name's first letter.

## Verification and development

```powershell
pip install -r requirements.txt
pytest -q
npm install
npx playwright install chromium
npm test
```

Set SPRINT2_TEST_DSN to a separate test PostgreSQL database to enable live tests.
The account needs schema/extension creation privileges. Tests create and drop only
their own schemas. Without this variable, two integration tests are skipped.
BROWSER_CHANNEL=msedge selects installed Edge instead of downloaded Chromium.

Version 2.5 passed 80 pytest cases including real PostgreSQL 18 migration,
concurrent scheduling and database room constraints, plus browser tests for
room selectors, manual class creation/editing and the existing features.

After adding Tailwind utility classes, run npm run build:css to update embedded
styles. Node is needed for development/tests only, not for running the app.
docs/UserStories.xlsx remains the unchanged reference workbook.

## Troubleshooting

If localhost refuses a connection, the server is not accepting requests. Check:

```powershell
docker compose ps
docker compose logs --tail=100 app db
```

Replacing files does not start the server. Keep Docker Desktop running.
Use docker compose down to stop while retaining the data volume; never use
`down -v` unless you intend to delete that database.

## Version 2.5

Courses, Rooms and Student groups now have Edit and Delete actions with confirmation and inline server errors. Referenced records cannot be deleted. Room forms default to 25 seats for practical rooms (5�25 allowed) and 70 for lecture rooms (1�70 allowed). Existing values are preserved when opening Edit. Unclassified legacy rooms require an explicit type selection. Build class grid is inside Add a time slot, before the slot library. Session changes clear stale notices.

## Security and restored regression checks

See [Security safeguards and test setup](docs/SECURITY_AND_TESTS.md) for the
restored test sources and safe disposable-database instructions. Schedule reads
are admin-wide or scoped to an active instructor's own profile. Students cannot
read schedules until authorized group membership is implemented. Generation
saves immediately; replacing entries requires confirmation and has no undo.
The Sprint 4–5 workspace now provides separate working drafts and official
publications; see [features and upgrade guide](docs/SPRINT4_5.md).

Protected requests also verify the current persisted account identity. Deleted
accounts and tokens whose role/email no longer matches return 401; the last
administrator cannot be demoted. See [authorization lifecycle](docs/CURRENT_USER_AUTHORIZATION.md)
for session-revocation limits and concurrency tests.

## Timetable assistant

Open **Generate timetable → AI assistant → Check setup** to check the selected
assignments against the scheduler before creating a draft. The check reads the
current data and allows up to two seconds for the solver. The generator and
publication keep their separate confirmation steps.

Ask a question to get a response from **Gemini 3.1 Flash-Lite**. The backend calls
the Gemini `generateContent` API using `GEMINI_API_KEY`; the key must be configured
as a secret in the hosting environment and must never be committed. Set the same
variable in a private local `.env` to enable local AI answers.

The assistant receives the question plus an allowlisted, aggregate summary of the
read-only solver check. It does not receive timetable rows, instructor names,
emails, student data, room names, or database IDs. Email addresses, UUIDs and
known instructor names in the question are redacted. It cannot write or publish
schedule data. “Check setup” runs the deterministic solver without calling Gemini.
Google's free-tier terms state that prompts may be used to improve its products;
the drawer discloses this before the user sends a question. Without a configured
key, setup checks still work and AI questions return a configuration error rather
than pretending a canned answer came from the model.

## Sprint 4–5 workflow

Automatic generation, room/laboratory rules, saved preferences and quality score,
locked draft regeneration, personal published schedules, search/AND filters and
validated publication are available in the current branch. See
[the complete feature, API and test guide](docs/SPRINT4_5.md). Existing installations
need the explicit migration; startup does not apply it automatically.

For the populated local defense demo on port 8000, use
[the defense startup and verification guide](docs/DEFENSE_RU.md). Stop the Docker
app before starting the defense demo because both use the same port.

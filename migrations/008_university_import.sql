-- Explicitly approved local full-document import. No existing schedule is deleted.
BEGIN;
ALTER TABLE rooms ALTER COLUMN capacity DROP NOT NULL;
CREATE TABLE IF NOT EXISTS university_imports (
 id uuid PRIMARY KEY, source_name text NOT NULL, source_sha256 text NOT NULL UNIQUE,
 imported_at timestamptz NOT NULL DEFAULT now(), term text NOT NULL,
 page_count integer NOT NULL, pages jsonb NOT NULL, summary jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS university_sections (
 id uuid PRIMARY KEY, import_id uuid NOT NULL REFERENCES university_imports(id),
 course_id uuid NOT NULL REFERENCES courses(id), code text NOT NULL,
 UNIQUE(import_id,course_id,code)
);
CREATE TABLE IF NOT EXISTS university_meetings (
 id uuid PRIMARY KEY, import_id uuid NOT NULL REFERENCES university_imports(id),
 section_id uuid NOT NULL REFERENCES university_sections(id),
 instructor_id uuid NOT NULL REFERENCES instructors(id), room_id uuid NOT NULL REFERENCES rooms(id),
 time_slot_id uuid NOT NULL REFERENCES time_slots(id), source_page integer NOT NULL,
 source_block integer NOT NULL, source_text text NOT NULL
);
CREATE INDEX IF NOT EXISTS university_meetings_import ON university_meetings(import_id);
CREATE TABLE IF NOT EXISTS university_section_groups (
 section_id uuid NOT NULL REFERENCES university_sections(id),
 group_id uuid NOT NULL REFERENCES student_groups(id),
 PRIMARY KEY(section_id,group_id)
);
COMMIT;

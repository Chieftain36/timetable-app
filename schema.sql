CREATE EXTENSION IF NOT EXISTS pgcrypto;

DO $$
BEGIN
    CREATE TYPE user_role AS ENUM ('admin', 'instructor', 'student', 'coordinator');
EXCEPTION
    WHEN duplicate_object THEN NULL;
END
$$;

CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(320) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    role user_role NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS courses (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code VARCHAR(32) NOT NULL UNIQUE,
    name VARCHAR(200) NOT NULL,
    description TEXT
);

CREATE TABLE IF NOT EXISTS rooms (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(120) NOT NULL,
    building VARCHAR(120) NOT NULL,
    capacity INTEGER NOT NULL CHECK (capacity > 0),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT rooms_name_building_unique UNIQUE (name, building)
);

CREATE TABLE IF NOT EXISTS student_groups (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(120) NOT NULL UNIQUE,
    student_count INTEGER NOT NULL CHECK (student_count > 0)
);

CREATE TABLE IF NOT EXISTS instructors (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    department VARCHAR(120) NOT NULL,
    title VARCHAR(120)
);

CREATE TABLE IF NOT EXISTS time_slots (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    day_of_week SMALLINT NOT NULL CHECK (day_of_week BETWEEN 1 AND 7),
    start_time TIME NOT NULL,
    end_time TIME NOT NULL,
    CONSTRAINT time_slots_valid_range CHECK (start_time < end_time),
    CONSTRAINT time_slots_unique_range UNIQUE (day_of_week, start_time, end_time)
);

CREATE TABLE IF NOT EXISTS schedules (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    course_id UUID NOT NULL REFERENCES courses(id) ON DELETE RESTRICT,
    room_id UUID NOT NULL REFERENCES rooms(id) ON DELETE RESTRICT,
    instructor_id UUID NOT NULL REFERENCES instructors(id) ON DELETE RESTRICT,
    group_id UUID NOT NULL REFERENCES student_groups(id) ON DELETE RESTRICT,
    time_slot_id UUID NOT NULL REFERENCES time_slots(id) ON DELETE RESTRICT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT schedules_room_slot_unique UNIQUE (room_id, time_slot_id),
    CONSTRAINT schedules_instructor_slot_unique UNIQUE (instructor_id, time_slot_id),
    CONSTRAINT schedules_group_slot_unique UNIQUE (group_id, time_slot_id)
);

CREATE INDEX IF NOT EXISTS schedules_group_id_idx ON schedules (group_id);
CREATE INDEX IF NOT EXISTS schedules_room_id_idx ON schedules (room_id);
CREATE INDEX IF NOT EXISTS schedules_instructor_id_idx ON schedules (instructor_id);

-- Sprint 2: also safe to run on an existing Sprint 1 schema.
BEGIN;
CREATE EXTENSION IF NOT EXISTS btree_gist;
-- Existing unclassified rooms remain readable until explicitly classified.
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS room_type VARCHAR(16);
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS is_imported boolean NOT NULL DEFAULT false;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'rooms_type_rules' AND conrelid = 'rooms'::regclass) THEN
        ALTER TABLE rooms ADD CONSTRAINT rooms_type_rules CHECK (
            room_type IS NULL OR (
                (is_imported OR building = left(name, 1)) AND capacity IS NOT NULL AND (
                    (room_type = 'practical' AND (is_imported OR name ~ '^[D-I][1-3](0[1-9]|1[0-2])$') AND capacity BETWEEN 5 AND 25)
                    OR (room_type = 'lecture' AND (is_imported OR name ~ '^[A-D][12]$') AND capacity BETWEEN 1 AND 100)
                )
            )
        );
    END IF;
END $$;
-- Preserve existing rooms; enforce the new limit on subsequent writes.
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'rooms_lecture_capacity_v25' AND conrelid = 'rooms'::regclass) THEN
        ALTER TABLE rooms ADD CONSTRAINT rooms_lecture_capacity_v25
            CHECK (room_type IS DISTINCT FROM 'lecture' OR capacity BETWEEN 1 AND 70) NOT VALID;
    END IF;
END $$;
ALTER TABLE student_groups ADD COLUMN IF NOT EXISTS academic_year VARCHAR(9);
-- Legacy records are assigned to the academic year containing the migration date
-- (September through August). Review this assignment before migrating real data.
UPDATE student_groups SET academic_year =
    (EXTRACT(YEAR FROM CURRENT_DATE)::int - CASE WHEN EXTRACT(MONTH FROM CURRENT_DATE) < 9 THEN 1 ELSE 0 END)::text
    || '-' ||
    (EXTRACT(YEAR FROM CURRENT_DATE)::int + CASE WHEN EXTRACT(MONTH FROM CURRENT_DATE) < 9 THEN 0 ELSE 1 END)::text
WHERE academic_year IS NULL;
ALTER TABLE student_groups ALTER COLUMN academic_year SET NOT NULL;
ALTER TABLE student_groups DROP CONSTRAINT IF EXISTS student_groups_name_key;
CREATE UNIQUE INDEX IF NOT EXISTS student_groups_name_year_unique ON student_groups (name, academic_year);
CREATE UNIQUE INDEX IF NOT EXISTS student_groups_normalized_name_year_unique ON student_groups (upper(btrim(name)), academic_year);
ALTER TABLE student_groups ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE courses ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE courses ADD COLUMN IF NOT EXISTS max_hours INTEGER NOT NULL DEFAULT 40;
ALTER TABLE instructors ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE instructors ADD COLUMN IF NOT EXISTS max_hours INTEGER NOT NULL DEFAULT 40;
-- Preserve exact minute-based limits from the uploaded application.
-- NULL means that max_hours supplies the limit in the hours-based API.
ALTER TABLE instructors ADD COLUMN IF NOT EXISTS max_weekly_minutes INTEGER;
ALTER TABLE instructors ALTER COLUMN max_weekly_minutes DROP NOT NULL;
ALTER TABLE instructors ALTER COLUMN max_weekly_minutes DROP DEFAULT;
ALTER TABLE instructors ADD COLUMN IF NOT EXISTS max_unavailable_slots INTEGER NOT NULL DEFAULT 10;
ALTER TABLE instructors ADD COLUMN IF NOT EXISTS availability_deadline TIMESTAMPTZ;
ALTER TABLE time_slots ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'groups_student_count_range' AND conrelid = 'student_groups'::regclass) THEN
        -- Fail atomically on out-of-range legacy data; never change counts silently.
        ALTER TABLE student_groups ADD CONSTRAINT groups_student_count_range CHECK (student_count BETWEEN 5 AND 50);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'instructor_minutes_positive' AND conrelid = 'instructors'::regclass) THEN
        ALTER TABLE instructors ADD CONSTRAINT instructor_minutes_positive CHECK (max_weekly_minutes > 0);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'groups_year_format' AND conrelid = 'student_groups'::regclass) THEN
        ALTER TABLE student_groups ADD CONSTRAINT groups_year_format CHECK (academic_year ~ '^[0-9]{4}-[0-9]{4}$');
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'instructor_workload_limits' AND conrelid = 'instructors'::regclass) THEN
        ALTER TABLE instructors ADD CONSTRAINT instructor_workload_limits CHECK (max_hours > 0 AND max_unavailable_slots >= 0);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'course_workload_limits' AND conrelid = 'courses'::regclass) THEN
        ALTER TABLE courses ADD CONSTRAINT course_workload_limits CHECK (max_hours > 0);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'slots_no_sunday' AND conrelid = 'time_slots'::regclass) THEN
        -- Existing Sundays remain readable, but cannot be newly created/updated.
        ALTER TABLE time_slots ADD CONSTRAINT slots_no_sunday CHECK (day_of_week BETWEEN 1 AND 6) NOT VALID;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'slots_no_overlap' AND conrelid = 'time_slots'::regclass) THEN
        -- Migration fails rather than silently discarding overlapping legacy slots.
        ALTER TABLE time_slots ADD CONSTRAINT slots_no_overlap EXCLUDE USING gist (
            day_of_week WITH =,
            int4range(EXTRACT(EPOCH FROM start_time)::int, EXTRACT(EPOCH FROM end_time)::int, '[)') WITH &&
        );
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS teaching_loads (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    course_id UUID NOT NULL REFERENCES courses(id) ON DELETE RESTRICT,
    group_id UUID NOT NULL REFERENCES student_groups(id) ON DELETE RESTRICT,
    instructor_id UUID NOT NULL REFERENCES instructors(id) ON DELETE RESTRICT,
    sessions_per_week INTEGER NOT NULL CHECK (sessions_per_week BETWEEN 1 AND 14),
    session_minutes INTEGER NOT NULL DEFAULT 60 CHECK (session_minutes > 0 AND session_minutes <= 1440),
    delivery_mode VARCHAR(20) NOT NULL DEFAULT 'lecture' CHECK (delivery_mode IN ('lecture','practice','lab')),
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE INDEX IF NOT EXISTS teaching_loads_instructor_idx ON teaching_loads(instructor_id);
-- Upgrade the uploaded schema without losing planned_minutes or timestamps.
ALTER TABLE teaching_loads ADD COLUMN IF NOT EXISTS session_minutes INTEGER;
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = 'teaching_loads'::regclass AND attname = 'planned_minutes' AND NOT attisdropped AND attgenerated = '') THEN
        IF EXISTS (SELECT 1 FROM teaching_loads WHERE session_minutes IS NULL AND (planned_minutes % sessions_per_week <> 0 OR planned_minutes / sessions_per_week NOT BETWEEN 1 AND 1440)) THEN
            RAISE EXCEPTION 'Cannot infer whole-minute session lengths from legacy planned_minutes; review teaching_loads before migrating';
        END IF;
        UPDATE teaching_loads SET session_minutes = planned_minutes / sessions_per_week WHERE session_minutes IS NULL;
        ALTER TABLE teaching_loads DROP COLUMN planned_minutes;
    END IF;
END $$;
UPDATE teaching_loads SET session_minutes = 60 WHERE session_minutes IS NULL;
ALTER TABLE teaching_loads ALTER COLUMN session_minutes SET DEFAULT 60;
ALTER TABLE teaching_loads ALTER COLUMN session_minutes SET NOT NULL;
ALTER TABLE teaching_loads ADD COLUMN IF NOT EXISTS delivery_mode VARCHAR(20) NOT NULL DEFAULT 'lecture';
ALTER TABLE teaching_loads ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE teaching_loads ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW();
ALTER TABLE teaching_loads ADD COLUMN IF NOT EXISTS planned_minutes INTEGER GENERATED ALWAYS AS (sessions_per_week * session_minutes) STORED;
ALTER TABLE teaching_loads DROP CONSTRAINT IF EXISTS teaching_loads_assignment_unique;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'teaching_loads_duration_mode_valid' AND conrelid = 'teaching_loads'::regclass) THEN
        ALTER TABLE teaching_loads ADD CONSTRAINT teaching_loads_duration_mode_valid CHECK (session_minutes BETWEEN 1 AND 1440 AND delivery_mode IN ('lecture','practice','lab'));
    END IF;
END $$;
CREATE TABLE IF NOT EXISTS instructor_availability (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    instructor_id UUID NOT NULL REFERENCES instructors(id) ON DELETE CASCADE,
    time_slot_id UUID NOT NULL REFERENCES time_slots(id) ON DELETE CASCADE,
    status VARCHAR(16) NOT NULL CHECK (status IN ('available','unavailable','preferred')),
    is_available BOOLEAN GENERATED ALWAYS AS (status <> 'unavailable') STORED,
    UNIQUE (instructor_id, time_slot_id)
);
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = 'instructor_availability'::regclass AND attname = 'is_available' AND NOT attisdropped AND attgenerated = '') THEN
        ALTER TABLE instructor_availability DROP CONSTRAINT IF EXISTS instructor_availability_status_consistency;
        ALTER TABLE instructor_availability DROP COLUMN is_available;
        ALTER TABLE instructor_availability ADD COLUMN is_available BOOLEAN GENERATED ALWAYS AS (status <> 'unavailable') STORED;
    END IF;
END $$;

-- Sprint 4–5: drafts, publications and personal timetable access

CREATE TABLE IF NOT EXISTS planning_settings (
 id integer PRIMARY KEY CHECK(id=1), preferences jsonb NOT NULL DEFAULT '{}'::jsonb
);
INSERT INTO planning_settings(id) VALUES(1) ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS course_room_rules (
 course_id uuid PRIMARY KEY REFERENCES courses(id) ON DELETE CASCADE,
 room_type text NOT NULL CHECK(room_type IN ('lecture','practical'))
);

CREATE TABLE IF NOT EXISTS student_group_links (
 user_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
 group_id uuid NOT NULL REFERENCES student_groups(id) ON DELETE RESTRICT
);
ALTER TABLE schedules ADD COLUMN IF NOT EXISTS is_locked boolean NOT NULL DEFAULT false;
CREATE TABLE IF NOT EXISTS timetable_versions (
 id bigserial PRIMARY KEY, kind text NOT NULL CHECK(kind IN ('draft','published')),
 created_at timestamptz NOT NULL DEFAULT now(), created_by uuid REFERENCES users(id) ON DELETE SET NULL,
 entries jsonb NOT NULL, preferences jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS timetable_versions_kind_id ON timetable_versions(kind,id DESC);

ALTER TABLE rooms ADD COLUMN IF NOT EXISTS features text[] NOT NULL DEFAULT '{}';
ALTER TABLE course_room_rules ADD COLUMN IF NOT EXISTS required_features text[] NOT NULL DEFAULT '{}';
ALTER TABLE planning_settings ADD COLUMN IF NOT EXISTS term_start date;
ALTER TABLE planning_settings ADD COLUMN IF NOT EXISTS term_end date;
ALTER TABLE timetable_versions ADD COLUMN IF NOT EXISTS valid_from date;
ALTER TABLE timetable_versions ADD COLUMN IF NOT EXISTS valid_until date;

COMMIT;

BEGIN;
CREATE TABLE IF NOT EXISTS schedule_change_requests (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    requester_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    publication_id bigint NOT NULL REFERENCES timetable_versions(id),
    schedule_id uuid NOT NULL,
    original jsonb NOT NULL,
    proposed jsonb NOT NULL,
    reason text NOT NULL,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
    created_at timestamptz NOT NULL DEFAULT now(),
    reviewed_by uuid REFERENCES users(id) ON DELETE SET NULL,
    reviewed_at timestamptz,
    decision_note text NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS schedule_change_pending_unique
    ON schedule_change_requests(schedule_id) WHERE status = 'pending';
CREATE TABLE IF NOT EXISTS timetable_notifications (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    request_id uuid NOT NULL REFERENCES schedule_change_requests(id) ON DELETE CASCADE,
    publication_id bigint NOT NULL REFERENCES timetable_versions(id),
    details jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    read_at timestamptz,
    UNIQUE (user_id, request_id)
);
CREATE INDEX IF NOT EXISTS timetable_notifications_owner_idx
    ON timetable_notifications(user_id, created_at DESC);
COMMIT;

-- Sprint 7 history for fresh installations (upgrades: migrations/006_sprint7.sql).
CREATE TABLE IF NOT EXISTS timetable_audit_events (
    id bigserial PRIMARY KEY,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid,
    actor_email text,
    action text NOT NULL,
    entity text NOT NULL,
    entity_id text NOT NULL,
    before jsonb,
    after jsonb,
    CHECK (before IS NOT NULL OR after IS NOT NULL)
);
-- Deliberately no foreign key to users or schedules: deleting a source record
-- must not erase the event or its actor snapshot.
CREATE INDEX IF NOT EXISTS timetable_audit_chronology
    ON timetable_audit_events(occurred_at DESC,id DESC);
CREATE INDEX IF NOT EXISTS timetable_audit_action
    ON timetable_audit_events(action,occurred_at DESC,id DESC);

CREATE OR REPLACE FUNCTION timetable_audit_append_only()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Timetable history is append-only' USING ERRCODE='55000';
END;
$$;
DROP TRIGGER IF EXISTS timetable_audit_immutable ON timetable_audit_events;
CREATE TRIGGER timetable_audit_immutable
    BEFORE UPDATE OR DELETE ON timetable_audit_events
    FOR EACH ROW EXECUTE FUNCTION timetable_audit_append_only();
DROP TRIGGER IF EXISTS timetable_audit_no_truncate ON timetable_audit_events;
CREATE TRIGGER timetable_audit_no_truncate
    BEFORE TRUNCATE ON timetable_audit_events
    FOR EACH STATEMENT EXECUTE FUNCTION timetable_audit_append_only();

CREATE OR REPLACE FUNCTION timetable_record_audit()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    before_data jsonb;
    after_data jsonb;
    event_action text;
    record_id text;
    actor_value text;
    actor_uuid uuid;
    labels jsonb;
    item jsonb;
    safe_fields text[];
    phase integer;
BEGIN
    IF TG_OP <> 'INSERT' THEN before_data := to_jsonb(OLD); END IF;
    IF TG_OP <> 'DELETE' THEN after_data := to_jsonb(NEW); END IF;
    IF before_data IS NOT DISTINCT FROM after_data THEN RETURN NULL; END IF;
    record_id := COALESCE(after_data->>'id',before_data->>'id',
                          after_data->>'course_id',before_data->>'course_id');

    IF TG_TABLE_NAME = 'schedules' THEN
        IF TG_OP = 'INSERT' THEN event_action := 'session.created';
        ELSIF TG_OP = 'DELETE' THEN event_action := 'session.deleted';
        ELSIF (before_data - 'is_locked') = (after_data - 'is_locked') THEN
            event_action := CASE WHEN (after_data->>'is_locked')::boolean
                                 THEN 'session.locked' ELSE 'session.unlocked' END;
        ELSE event_action := 'session.updated'; END IF;
        -- Retain readable course/group/room/time labels as they were at the
        -- moment of the operation, even if source records are later renamed.
        FOR phase IN 1..2 LOOP
            item := CASE WHEN phase=1 THEN before_data ELSE after_data END;
            IF item IS NOT NULL THEN
                EXECUTE format(
                    'SELECT jsonb_build_object(''course_code'',c.code,''course_name'',c.name,'
                    '''room_name'',r.name,''group_name'',g.name,''day_of_week'',t.day_of_week,'
                    '''start_time'',t.start_time,''end_time'',t.end_time) '
                    'FROM %I.courses c,%I.rooms r,%I.student_groups g,%I.time_slots t '
                    'WHERE c.id=$1 AND r.id=$2 AND g.id=$3 AND t.id=$4',
                    TG_TABLE_SCHEMA,TG_TABLE_SCHEMA,TG_TABLE_SCHEMA,TG_TABLE_SCHEMA)
                    INTO labels USING (item->>'course_id')::uuid,(item->>'room_id')::uuid,
                                      (item->>'group_id')::uuid,(item->>'time_slot_id')::uuid;
                item := item || COALESCE(labels,'{}'::jsonb);
                IF phase=1 THEN before_data := item; ELSE after_data := item; END IF;
            END IF;
        END LOOP;
    ELSIF TG_TABLE_NAME = 'timetable_versions' THEN
        -- Version entries already live in the immutable version record. Store
        -- only its identifier and count here, not another full timetable copy.
        IF TG_OP <> 'INSERT' THEN RETURN NULL; END IF;
        event_action := CASE WHEN after_data->>'kind'='published'
                             THEN 'version.published' ELSE 'version.saved' END;
        after_data := jsonb_build_object('id',after_data->'id','kind',after_data->'kind',
            'class_count',jsonb_array_length(COALESCE(after_data->'entries','[]'::jsonb)),
            'valid_from',after_data->'valid_from','valid_until',after_data->'valid_until');
    ELSIF TG_TABLE_NAME = 'schedule_change_requests' THEN
        IF TG_OP = 'INSERT' THEN event_action := 'request.submitted';
        ELSIF TG_OP = 'UPDATE' AND before_data->>'status' IS DISTINCT FROM after_data->>'status' THEN
            event_action := CASE after_data->>'status'
                            WHEN 'approved' THEN 'request.approved'
                            WHEN 'rejected' THEN 'request.rejected' END;
        END IF;
        -- Requests already retain owner/reviewer UUIDs; omit those account
        -- fields here. The actor is recorded once in the audit record itself.
        before_data := before_data - ARRAY['requester_id','reviewed_by'];
        after_data := after_data - ARRAY['requester_id','reviewed_by'];
        -- Original placement snapshots include an instructor email for personal
        -- timetable rendering; the audit log needs placement labels, not that
        -- additional account address.
        FOR phase IN 1..2 LOOP
            item := CASE WHEN phase=1 THEN before_data ELSE after_data END;
            IF item IS NOT NULL AND item ? 'original' THEN
                item := jsonb_set(item,'{original}',(item->'original') - 'instructor_email');
                IF phase=1 THEN before_data := item; ELSE after_data := item; END IF;
            END IF;
        END LOOP;
    ELSIF TG_TABLE_NAME = 'planning_settings' AND TG_OP='UPDATE' THEN
        event_action := 'settings.updated';
    ELSIF TG_TABLE_NAME IN ('time_slots','rooms','courses','teaching_loads','course_room_rules') THEN
        event_action := 'catalog.' || CASE TG_OP WHEN 'INSERT' THEN 'created'
                                               WHEN 'UPDATE' THEN 'updated' ELSE 'deleted' END;
        safe_fields := CASE TG_TABLE_NAME
            WHEN 'time_slots' THEN ARRAY['id','day_of_week','start_time','end_time','is_active']
            WHEN 'rooms' THEN ARRAY['id','name','building','capacity','room_type','features','is_active']
            WHEN 'courses' THEN ARRAY['id','code','name','is_active']
            WHEN 'teaching_loads' THEN ARRAY['id','course_id','group_id','instructor_id','sessions_per_week',
                                           'session_minutes','planned_minutes','delivery_mode','is_active']
            WHEN 'course_room_rules' THEN ARRAY['course_id','room_type','required_features']
        END;
        -- Only scheduling-relevant public fields are recorded. In particular,
        -- user accounts, passwords and instructor personal profiles are absent.
        IF before_data IS NOT NULL THEN
            SELECT jsonb_object_agg(key,value) INTO before_data
                FROM jsonb_each(before_data) WHERE key=ANY(safe_fields);
        END IF;
        IF after_data IS NOT NULL THEN
            SELECT jsonb_object_agg(key,value) INTO after_data
                FROM jsonb_each(after_data) WHERE key=ANY(safe_fields);
        END IF;
        IF before_data IS NOT DISTINCT FROM after_data THEN RETURN NULL; END IF;
    END IF;
    IF event_action IS NULL THEN RETURN NULL; END IF;

    actor_value := NULLIF(current_setting('timetable.actor_id',true),'');
    IF actor_value IS NOT NULL THEN actor_uuid := actor_value::uuid; END IF;
    EXECUTE format('INSERT INTO %I.timetable_audit_events '
                   '(actor_id,actor_email,action,entity,entity_id,before,after) '
                   'VALUES($1,$2,$3,$4,$5,$6,$7)',TG_TABLE_SCHEMA)
        USING actor_uuid,NULLIF(current_setting('timetable.actor_email',true),''),
              event_action,TG_TABLE_NAME,record_id,before_data,after_data;
    RETURN NULL;
END;
$$;

DO $$
DECLARE name text;
BEGIN
    FOREACH name IN ARRAY ARRAY['schedules','timetable_versions','schedule_change_requests','planning_settings',
                               'time_slots','rooms','courses','teaching_loads','course_room_rules'] LOOP
        IF to_regclass(format('%I.%I',current_schema(),name)) IS NOT NULL THEN
            EXECUTE format('DROP TRIGGER IF EXISTS timetable_audit_write ON %I.%I',current_schema(),name);
            EXECUTE format('CREATE TRIGGER timetable_audit_write AFTER INSERT OR UPDATE OR DELETE ON %I.%I '
                           'FOR EACH ROW EXECUTE FUNCTION timetable_record_audit()',current_schema(),name);
        END IF;
    END LOOP;
END;
$$;

-- Instructor names are independent of login email.
ALTER TABLE instructors ADD COLUMN IF NOT EXISTS full_name varchar(200);

-- Full source-document catalog, separate from personal timetables.
-- Explicitly approved local full-document import. No existing schedule is deleted.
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

-- Sprint 7 source teaching loads.
BEGIN;

ALTER TABLE teaching_loads ADD COLUMN IF NOT EXISTS source_section_id uuid
    REFERENCES university_sections(id) ON DELETE RESTRICT;

-- Older installations used a generated constraint name, which PostgreSQL can truncate.
DO $$
DECLARE constraint_name text;
BEGIN
    FOR constraint_name IN
        SELECT conname FROM pg_constraint
        WHERE conrelid = 'teaching_loads'::regclass AND contype = 'u'
          AND (SELECT array_agg(attname::text ORDER BY attname)
               FROM pg_attribute
               WHERE attrelid = conrelid AND attnum = ANY(conkey))
              = ARRAY['course_id','delivery_mode','group_id','instructor_id']
    LOOP
        EXECUTE format('ALTER TABLE teaching_loads DROP CONSTRAINT %I', constraint_name);
    END LOOP;
END $$;

DROP INDEX IF EXISTS teaching_loads_assignment_mode_unique;
CREATE UNIQUE INDEX IF NOT EXISTS teaching_loads_manual_assignment_unique
    ON teaching_loads(course_id, group_id, instructor_id, delivery_mode) WHERE source_section_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS teaching_loads_source_assignment_unique
    ON teaching_loads(source_section_id, group_id, instructor_id) WHERE source_section_id IS NOT NULL;

COMMIT;

-- Immutable import placements, physical rooms and publication alerts.
BEGIN;

ALTER TABLE university_meetings ADD COLUMN IF NOT EXISTS source_placement jsonb;

CREATE OR REPLACE FUNCTION university_capture_placement(
    section uuid, instructor uuid, room uuid, slot uuid, origin text
) RETURNS jsonb LANGUAGE sql STABLE AS $$
    SELECT jsonb_build_object(
        'course_code', c.code, 'course_name', c.name, 'section_code', s.code,
        'instructor_name', i.full_name, 'room_name', r.name, 'room_building', r.building,
        'day_of_week', t.day_of_week, 'start_time', t.start_time, 'end_time', t.end_time,
        'origin', origin
    )
    FROM university_sections s JOIN courses c ON c.id=s.course_id
    JOIN instructors i ON i.id=instructor JOIN rooms r ON r.id=room
    JOIN time_slots t ON t.id=slot WHERE s.id=section
$$;

UPDATE university_meetings
SET source_placement=university_capture_placement(section_id,instructor_id,room_id,time_slot_id,'upgrade')
WHERE source_placement IS NULL;

CREATE OR REPLACE FUNCTION university_freeze_new_meeting() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.source_placement IS NULL THEN
        NEW.source_placement := university_capture_placement(
            NEW.section_id,NEW.instructor_id,NEW.room_id,NEW.time_slot_id,'import');
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS university_meeting_snapshot ON university_meetings;
CREATE TRIGGER university_meeting_snapshot BEFORE INSERT ON university_meetings
FOR EACH ROW EXECUTE FUNCTION university_freeze_new_meeting();

CREATE TABLE IF NOT EXISTS room_components (
    composite_id uuid NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
    room_id uuid NOT NULL REFERENCES rooms(id) ON DELETE RESTRICT,
    PRIMARY KEY(composite_id,room_id),
    CHECK (composite_id<>room_id)
);
CREATE INDEX IF NOT EXISTS room_components_room_idx ON room_components(room_id);

CREATE OR REPLACE FUNCTION university_link_composite_rooms() RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO rooms(name,building,capacity,is_imported)
    SELECT DISTINCT trim(part), r.building, NULL::integer, true
    FROM rooms r CROSS JOIN LATERAL unnest(string_to_array(r.name,',')) AS piece(part)
    WHERE r.is_imported AND r.name LIKE '%,%' AND trim(part)<>''
    ON CONFLICT(name,building) DO NOTHING;
    INSERT INTO room_components(composite_id,room_id)
    SELECT r.id, physical.id
    FROM rooms r CROSS JOIN LATERAL unnest(string_to_array(r.name,',')) AS piece(part)
    JOIN rooms physical ON physical.name=trim(part)
    WHERE r.is_imported AND r.name LIKE '%,%' AND physical.building=r.building AND r.id<>physical.id
    ON CONFLICT DO NOTHING;
END $$;
SELECT university_link_composite_rooms();

ALTER TABLE timetable_notifications ALTER COLUMN request_id DROP NOT NULL;
ALTER TABLE timetable_notifications ADD COLUMN IF NOT EXISTS event_key text;
CREATE UNIQUE INDEX IF NOT EXISTS timetable_notification_event_unique
    ON timetable_notifications(user_id,publication_id,event_key);

COMMIT;

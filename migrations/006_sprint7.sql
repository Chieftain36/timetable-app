-- Sprint 7: explicit installation only; no historical events are fabricated.
-- Run on a backed-up database. The application does not apply this at startup.
-- This enum addition precedes the DDL transaction because PostgreSQL disallows
-- using a newly added enum value until its addition has committed.
ALTER TYPE user_role ADD VALUE IF NOT EXISTS 'coordinator';

BEGIN;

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

COMMIT;

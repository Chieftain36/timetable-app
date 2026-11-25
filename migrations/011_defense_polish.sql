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

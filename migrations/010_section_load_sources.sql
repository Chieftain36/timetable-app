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

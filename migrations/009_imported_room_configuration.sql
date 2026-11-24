BEGIN;

ALTER TABLE rooms ADD COLUMN IF NOT EXISTS is_imported boolean NOT NULL DEFAULT false;
UPDATE rooms r SET is_imported = true
WHERE NOT r.is_imported AND EXISTS (SELECT 1 FROM university_meetings m WHERE m.room_id = r.id);

ALTER TABLE rooms DROP CONSTRAINT IF EXISTS rooms_type_rules;
ALTER TABLE rooms ADD CONSTRAINT rooms_type_rules CHECK (
    room_type IS NULL OR (
        (is_imported OR building = left(name, 1))
        AND capacity IS NOT NULL
        AND (
            (room_type = 'practical' AND (is_imported OR name ~ '^[D-I][1-3](0[1-9]|1[0-2])$') AND capacity BETWEEN 5 AND 25)
            OR
            (room_type = 'lecture' AND (is_imported OR name ~ '^[A-D][12]$') AND capacity BETWEEN 1 AND 100)
        )
    )
);

COMMIT;

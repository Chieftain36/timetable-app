-- Explicit upgrade only. Does not change login email or fabricate names.
ALTER TABLE instructors ADD COLUMN IF NOT EXISTS full_name varchar(200);

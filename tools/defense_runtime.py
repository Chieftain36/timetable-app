"""Verify the explicitly selected defense database before serving on localhost."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path

import asyncpg
import uvicorn
from fastapi import HTTPException

import audit_history
import planning
import sprint6
import university_data
from database import require_schema
from tools.import_university_schedule import restore_source_snapshots


async def prepare(database_name, upgrade_rooms=False, upgrade_section_loads=False, upgrade_final=False, original_pdf=None):
    connection = await asyncpg.connect(os.environ["DATABASE_URL"], timeout=5)
    try:
        if await connection.fetchval("SELECT current_database()") != database_name:
            raise SystemExit("DATABASE_URL points to a different database than the selected defense database.")
        migrations = Path(__file__).resolve().parents[1] / "migrations"
        if upgrade_rooms:
            await connection.execute((migrations / "009_imported_room_configuration.sql").read_text(encoding="utf-8"))
        if upgrade_section_loads:
            await connection.execute((migrations / "010_section_load_sources.sql").read_text(encoding="utf-8"))
        if upgrade_final:
            await connection.execute((migrations / "011_defense_polish.sql").read_text(encoding="utf-8"))
        await planning.settings(connection)
        source = await university_data.latest(connection)
        await sprint6.require_ready(connection)
        await audit_history.require_ready(connection)
        await require_schema(connection, {"rooms": ("is_imported",)}, "Imported rooms",
                             "Back up the database and apply migrations/009_imported_room_configuration.sql.")
        await university_data.require_load_sources(connection)
        if original_pdf:
            digest=hashlib.sha256(Path(original_pdf).read_bytes()).hexdigest()
            if digest!=source['source_sha256']:
                raise SystemExit('The supplied PDF does not match the selected university import.')
            extraction=Path(os.getenv('SCHEDULE_JSON','test-results/schedule-import/normalized-v3.json'))
            if not extraction.is_file():
                raise SystemExit('Extract the matching original PDF first or set SCHEDULE_JSON to its reviewed extraction.')
            async with connection.transaction():
                await connection.execute('SELECT pg_advisory_xact_lock(20261005)')
                await restore_source_snapshots(connection,digest,json.loads(extraction.read_text(encoding='utf-8')),source['id'])
            print('Original PDF placements verified.')
        room_count, meeting_count = await connection.fetchrow(
            "SELECT count(DISTINCT room_id), count(*) FROM university_meetings WHERE import_id=$1", source["id"]
        )
        if not meeting_count:
            raise SystemExit("The selected database has an empty university import.")
        print(f"Defense database ready: {room_count} imported room labels and {meeting_count} section meetings.")
    finally:
        await connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--upgrade-rooms", action="store_true")
    parser.add_argument("--upgrade-section-loads", action="store_true")
    parser.add_argument("--upgrade-final", action="store_true")
    parser.add_argument("--original-pdf")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    for variable in ("DATABASE_URL", "JWT_SECRET_KEY"):
        if not os.environ.get(variable):
            raise SystemExit(f"Set {variable} before running the defense app.")
    try:
        asyncio.run(prepare(args.database, args.upgrade_rooms, args.upgrade_section_loads, args.upgrade_final, args.original_pdf))
    except HTTPException as error:
        raise SystemExit(error.detail) from None
    except (OSError, asyncpg.PostgresError, TimeoutError) as error:
        raise SystemExit(f"Could not prepare the selected database ({type(error).__name__}). Check connectivity and migrations.") from None
    if not args.check:
        uvicorn.run("main:app", host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()

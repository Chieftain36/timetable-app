"""Verify the explicitly selected defense database before serving on localhost."""
import argparse
import asyncio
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


async def prepare(database_name, upgrade_rooms=False):
    connection = await asyncpg.connect(os.environ["DATABASE_URL"], timeout=5)
    try:
        if await connection.fetchval("SELECT current_database()") != database_name:
            raise SystemExit("DATABASE_URL points to a different database than the selected defense database.")
        await planning.settings(connection)
        source = await university_data.latest(connection)
        await sprint6.require_ready(connection)
        await audit_history.require_ready(connection)
        if upgrade_rooms:
            path = Path(__file__).resolve().parents[1] / "migrations" / "009_imported_room_configuration.sql"
            await connection.execute(path.read_text(encoding="utf-8"))
        await require_schema(connection, {"rooms": ("is_imported",)}, "Imported rooms",
                             "Back up the database and apply migrations/009_imported_room_configuration.sql.")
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
    parser.add_argument("--port", type=int, default=8002)
    args = parser.parse_args()
    for variable in ("DATABASE_URL", "JWT_SECRET_KEY"):
        if not os.environ.get(variable):
            raise SystemExit(f"Set {variable} before running the defense app.")
    try:
        asyncio.run(prepare(args.database, args.upgrade_rooms))
    except HTTPException as error:
        raise SystemExit(error.detail) from None
    except (OSError, asyncpg.PostgresError, TimeoutError) as error:
        raise SystemExit(f"Could not prepare the selected database ({type(error).__name__}). Check connectivity and migrations.") from None
    if not args.check:
        uvicorn.run("main:app", host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()

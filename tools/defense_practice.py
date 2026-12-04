"""This PC's isolated, synthetic Sprint 1–5 rehearsal. Start 8003 first."""
import asyncio
import os
import secrets
import sys
from contextlib import asynccontextmanager
from datetime import time
from pathlib import Path
from urllib.parse import quote

import asyncpg
import uvicorn

ROOT = Path(__file__).resolve().parents[1]

from auth import hash_password
from tools.verify_demo import read_accounts


DATABASE = "timetable_defense_practice_20261128"


@asynccontextmanager
async def open_database(dsn):
    connection = await asyncpg.connect(dsn)
    try:
        yield connection
    finally:
        await connection.close()


async def prepare(runtime):
    password = quote((runtime / "demo-native-pg-password.txt").read_text().strip(), safe="")
    local = f"postgresql://timetable:{password}@127.0.0.1:55443/"
    async with open_database(local + "postgres") as connection:
        if not await connection.fetchval("SELECT 1 FROM pg_database WHERE datname=$1", DATABASE):
            await connection.execute(f"CREATE DATABASE {DATABASE}")
    async with open_database(local + DATABASE) as connection:
        if await connection.fetchval("SELECT current_database()") != DATABASE:
            raise RuntimeError("Expected the dedicated practice database.")
        if not await connection.fetchval("SELECT to_regclass('public.teaching_loads')"):
            await connection.execute((ROOT / "schema.sql").read_text(encoding="utf-8"))
        async with connection.transaction():
            if await connection.fetchval("SELECT 1 FROM courses WHERE code='DEMO301'"):
                return local + DATABASE
            if await connection.fetchval("SELECT 1 FROM users LIMIT 1"):
                raise RuntimeError("The practice database contains other data.")
            for role, login in read_accounts(runtime / "DEFENSE_ACCESS_RU.md").items():
                await connection.execute("INSERT INTO users(email,password_hash,role) VALUES($1,$2,$3)",
                                         login["email"], hash_password(login["password"]), role)
            instructor = await connection.fetchval("""INSERT INTO instructors(user_id,full_name,department)
                SELECT id,'Practice Instructor','Synthetic scheduling lab' FROM users WHERE role='instructor' RETURNING id""")
            group = await connection.fetchval("""INSERT INTO student_groups(name,student_count,academic_year)
                VALUES('DEMO-ENG',20,'2026-2027') RETURNING id""")
            await connection.execute("""INSERT INTO student_group_links(user_id,group_id)
                SELECT id,$1 FROM users WHERE role='student'""", group)
            await connection.execute("""INSERT INTO rooms(name,building,capacity,room_type,features) VALUES
                ('D101','D',25,'practical',ARRAY['computer-lab']),('D102','D',10,'practical',ARRAY['computer-lab']),
                ('A1','A',60,'lecture','{}')""")
            await connection.executemany("INSERT INTO time_slots(day_of_week,start_time,end_time) VALUES($1,$2,$3)",
                                         [(day, time(hour), time(hour+1)) for day in (1, 2, 3) for hour in (8, 9, 10, 11)])
            await connection.execute("""INSERT INTO instructor_availability(instructor_id,time_slot_id,status)
                SELECT $1,id,'unavailable' FROM time_slots WHERE start_time='08:00'""", instructor)
            lab = await connection.fetchval("INSERT INTO courses(code,name) VALUES('DEMO301','Practice Computing Lab') RETURNING id")
            lecture = await connection.fetchval("INSERT INTO courses(code,name) VALUES('DEMO302','Practice Data Structures') RETURNING id")
            await connection.execute("""INSERT INTO course_room_rules(course_id,room_type,required_features)
                VALUES($1,'practical',ARRAY['computer-lab'])""", lab)
            await connection.execute("""INSERT INTO teaching_loads(course_id,group_id,instructor_id,sessions_per_week,delivery_mode)
                VALUES($1,$3,$4,2,'lab'),($2,$3,$4,2,'lecture')""", lab, lecture, group, instructor)
    return local + DATABASE


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -m tools.defense_practice <local runtime directory>")
    os.environ["DATABASE_URL"] = asyncio.run(prepare(Path(sys.argv[1])))
    os.environ["JWT_SECRET_KEY"] = secrets.token_urlsafe(48)
    print("Synthetic practice workspace at http://localhost:8004. Two assignments, four weekly classes.", flush=True)
    uvicorn.run("main:app", host="127.0.0.1", port=8004)

"""Read-only reporting for Sprint 7. All counts use actual timetable sessions."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.encoders import jsonable_encoder
from starlette.concurrency import run_in_threadpool

import planning
from auth import require_roles
from database import DbConnection
from models import CurrentUser, UserRole
from timetable_exports import export_pdf, export_xlsx

router = APIRouter(prefix="/api/v1/insights", tags=["Timetable insights"])
Admin = planning.Admin
SummaryUser = Annotated[CurrentUser, Depends(require_roles([UserRole.ADMIN, UserRole.COORDINATOR]))]
ExportUser = Annotated[CurrentUser, Depends(require_roles([UserRole.ADMIN, UserRole.STUDENT, UserRole.INSTRUCTOR]))]


@dataclass
class Selection:
    source: str
    week_start: date | None
    group_id: UUID | None
    room_id: UUID | None
    instructor_id: UUID | None
    course_id: UUID | None
    q: str | None

    def kwargs(self):
        return vars(self)


def selection(
    source: Literal["draft", "published", "university"] = "draft",
    week_start: date | None = None,
    group_id: UUID | None = None,
    room_id: UUID | None = None,
    instructor_id: UUID | None = None,
    course_id: UUID | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
) -> Selection:
    return Selection(source, week_start, group_id, room_id, instructor_id, course_id, q)


Filters = Annotated[Selection, Depends(selection)]


def minutes(row):
    def value(t):
        return t.hour * 60 + t.minute + t.second / 60 if hasattr(t, "hour") else sum(float(p) * f for p, f in zip(str(t).split(":"), (60, 1, 1 / 60)))
    return round(value(row["end_time"]) - value(row["start_time"]), 2)


def overlaps(a, b):
    return str(a["start_time"]) < str(b["end_time"]) and str(b["start_time"]) < str(a["end_time"])


def metadata(filters, user=None):
    actual_source = "published" if user and user.role in (UserRole.STUDENT, UserRole.INSTRUCTOR) else filters.source
    return {"source": actual_source, "week_start": filters.week_start, "generated_at": datetime.now(timezone.utc)}


async def summary_rows(connection, user, filters):
    """Coordinator has an aggregate permission, never a general timetable permission."""
    if filters.source == 'university':
        from university_data import timetable
        return await timetable(connection, filters)
    if user.role != UserRole.COORDINATOR:
        return await planning.read_timetable(connection, user, **filters.kwargs())
    await planning.ensure_ready(connection)
    if filters.source == "draft":
        rows = jsonable_encoder(await planning.all_draft(connection))
        _, term = await planning.settings(connection)
        valid_from, valid_until = term.start, term.end
    else:
        publication = await planning.latest_publication(connection)
        rows = planning.decode(publication["entries"]) if publication else []
        valid_from = publication["valid_from"] if publication else None
        valid_until = publication["valid_until"] if publication else None
    if filters.week_start:
        monday = filters.week_start - timedelta(days=filters.week_start.weekday())
        rows = [r for r in rows if (not valid_from or monday + timedelta(days=r["day_of_week"] - 1) >= valid_from)
                and (not valid_until or monday + timedelta(days=r["day_of_week"] - 1) <= valid_until)]
    for field in ("group_id", "room_id", "instructor_id", "course_id"):
        value = getattr(filters, field)
        if value:
            rows = [r for r in rows if str(r[field]) == str(value)]
    if filters.q:
        rows = [r for r in rows if filters.q.casefold() in " ".join(str(r.get(k, "")) for k in
                ("course_code", "course_name", "group_name", "instructor_email", "room_name")).casefold()]
    return rows


@router.get("/statistics")
async def statistics(user: Admin, connection: DbConnection, filters: Filters):
    rows = await summary_rows(connection, user, filters)
    room_counts, course_counts = Counter(), Counter()
    rooms, courses = {}, {}
    for row in rows:
        room_counts[str(row["room_id"])] += 1
        course_counts[str(row["course_id"])] += 1
        rooms[str(row["room_id"])] = row["room_name"]
        courses[str(row["course_id"])] = (row["course_code"], row["course_name"])
    source_totals = {}
    if filters.source == "university":
        source_totals["sections"] = len({row["section_id"] for row in rows})
        source_totals["linked_sections"] = len({row["section_id"] for row in rows if row["mapped_group_ids"]})
    return {
        **metadata(filters),
        "totals": {"sessions": len(rows), "groups": (len({g for r in rows for g in r.get("mapped_group_ids",[])}) or None) if filters.source=="university" else len({r["group_id"] for r in rows}),
                   **source_totals,
                   "rooms": len(rooms), "instructors": len({r["instructor_id"] for r in rows}),
                   "scheduled_minutes": round(sum(minutes(r) for r in rows), 2)},
        "by_day": [{"day_of_week": day, "sessions": sum(r["day_of_week"] == day for r in rows),
                    "scheduled_minutes": round(sum(minutes(r) for r in rows if r["day_of_week"] == day), 2)} for day in range(1, 8)],
        "by_room": [{"room_id": key, "room_name": rooms[key], "sessions": count} for key, count in room_counts.most_common()],
        "by_course": [{"course_id": key, "course_code": courses[key][0], "course_name": courses[key][1], "sessions": count}
                      for key, count in course_counts.most_common()],
    }


@router.get("/workload")
async def workload(user: SummaryUser, connection: DbConnection, filters: Filters):
    rows = await summary_rows(connection, user, filters)
    teachers = await connection.fetch(
        "SELECT i.id,i.department,i.is_active,i.max_hours,i.max_weekly_minutes,u.email,NULLIF(to_jsonb(i)->>'full_name','') AS full_name "
        "FROM instructors i JOIN users u ON u.id=i.user_id ORDER BY u.email"
    )
    if filters.source == "university":
        active_source = {str(r["instructor_id"]) for r in rows}
        teachers = [t for t in teachers if str(t["id"]) in active_source]
    grouped = defaultdict(list)
    for row in rows:
        grouped[str(row["instructor_id"])].append(row)
    result = []
    for teacher in teachers:
        if filters.instructor_id and str(teacher["id"]) != str(filters.instructor_id):
            continue
        section_rows = grouped[str(teacher["id"])]
        # A shared source block can list several sections taught together.
        assigned = list({r['source_block']: r for r in section_rows}.values()) if filters.source == 'university' else section_rows
        scheduled = round(sum(minutes(r) for r in assigned), 2)
        limit = teacher["max_weekly_minutes"] or teacher["max_hours"] * 60
        result.append({"instructor_id": teacher["id"], "email": teacher["email"], "name": teacher["full_name"], "department": teacher["department"],
                       "is_active": teacher["is_active"], "session_count": len(assigned), "scheduled_minutes": scheduled,
                       "weekly_limit_minutes": limit, "remaining_minutes": round(limit - scheduled, 2),
                       "utilization_percent": round(scheduled / limit * 100, 1),
                       "course_count": len({r["course_id"] for r in section_rows}), "group_count": len({r["group_id"] for r in section_rows})})
    # Retain historical assignments even if a teacher no longer exists in the current directory.
    known = {str(t["id"]) for t in teachers}
    for key, assigned in grouped.items():
        if key in known:
            continue
        result.append({"instructor_id": key, "email": assigned[0]["instructor_email"], "name": assigned[0].get("instructor_name"), "department": "Historical assignment",
                       "is_active": False, "session_count": len(assigned), "scheduled_minutes": sum(minutes(r) for r in assigned),
                       "weekly_limit_minutes": None, "remaining_minutes": None, "utilization_percent": None,
                       "course_count": len({r["course_id"] for r in assigned}), "group_count": len({r["group_id"] for r in assigned})})
    return {**metadata(filters), "totals": {"instructors": len(result), "sessions": sum(r['session_count'] for r in result),
            "scheduled_minutes": round(sum(r['scheduled_minutes'] for r in result), 2)}, "instructors": result}


@router.get("/rooms/{room_id}/availability")
async def room_availability(room_id: UUID, user: Admin, connection: DbConnection,
                            source: Literal["draft", "published", "university"] = "draft", week_start: date | None = None):
    room = await connection.fetchrow("SELECT id,name,building,capacity,room_type,is_active FROM rooms WHERE id=$1", room_id)
    if not room:
        raise HTTPException(404, "Room not found")
    filters = Selection(source, week_start, None, None, None, None, None)
    components = await planning.room_component_map(connection)
    keys = planning.room_resources(room_id, components)
    rows = [row for row in await summary_rows(connection, user, filters)
            if keys & planning.room_resources(UUID(str(row['room_id'])), components)]
    physical = [dict(row) for row in await connection.fetch("SELECT id,name,is_active FROM rooms WHERE id=ANY($1::uuid[]) ORDER BY name",
                                                             list(components.get(room_id, ())))]
    bookable = room['is_active'] and room['capacity'] is not None and room['room_type'] is not None and all(row['is_active'] for row in physical)
    configured = await connection.fetch("SELECT id,day_of_week,start_time,end_time FROM time_slots WHERE is_active ORDER BY day_of_week,start_time")
    slots = []
    seen = set()
    for slot in configured:
        key = (slot["day_of_week"], str(slot["start_time"]), str(slot["end_time"]))
        seen.add(key)
        assigned = [r for r in rows if r["day_of_week"] == slot["day_of_week"] and overlaps(r, slot)]
        slots.append({**dict(slot), "configured": True, "status": "occupied" if assigned else "free" if bookable else "unavailable", "sessions": assigned})
    # Immutable publications may contain times which were subsequently retired.
    for row in rows:
        key = (row["day_of_week"], str(row["start_time"]), str(row["end_time"]))
        if key not in seen:
            slots.append({"id": row["time_slot_id"], "day_of_week": row["day_of_week"], "start_time": row["start_time"],
                          "end_time": row["end_time"], "configured": False, "status": "occupied", "sessions": [row]})
            seen.add(key)
    slots.sort(key=lambda s: (s["day_of_week"], str(s["start_time"]), str(s["end_time"])))
    return {**metadata(filters), "room": {**dict(room), 'bookable':bookable, 'components':physical}, "slots": slots, "sessions": rows,
            "totals": {"configured_slots": len(configured), "free_slots": sum(s["status"] == "free" for s in slots),
                       "occupied_slots": sum(s["status"] == "occupied" for s in slots),
                       "unavailable_slots": sum(s["status"] == "unavailable" for s in slots), "sessions": len(rows)}}


@router.get("/export")
async def export_timetable(user: ExportUser, connection: DbConnection, filters: Filters,
                           format: Literal["pdf", "xlsx"] = "pdf",
                           day_of_week: Annotated[int | None, Query(ge=1, le=7)] = None,
                           visible_days: Annotated[str | None, Query(pattern=r"^[1-7](,[1-7])*$", max_length=13)] = None):
    if filters.source == 'university' and user.role == UserRole.ADMIN:
        rows = await summary_rows(connection, user, filters)
    else:
        rows = await planning.read_timetable(connection, user, **filters.kwargs())
    if day_of_week is not None:
        rows = [r for r in rows if r["day_of_week"] == day_of_week]
    if visible_days:
        allowed = {int(day) for day in visible_days.split(",")}
        rows = [r for r in rows if r["day_of_week"] in allowed]
    rows.sort(key=lambda r: (r["day_of_week"], str(r["start_time"]), r["course_code"], r["group_name"]))
    info = metadata(filters, user)
    title = "University timetable"
    subtitle = f"{info['source'].capitalize()} timetable"
    if filters.week_start:
        monday = filters.week_start - timedelta(days=filters.week_start.weekday())
        subtitle += f" | Week of {monday.isoformat()}"
    subtitle += f" | {len(rows)} classes"
    if filters.q or any((filters.group_id, filters.room_id, filters.instructor_id, filters.course_id, day_of_week, visible_days)):
        subtitle += " | Filtered view"
    group_label = "Group"
    if filters.source == "university" and user.role == UserRole.ADMIN:
        group_label = "Section"
    elif any(row.get("section_code") for row in rows):
        group_label = "Group / section"
    content = await run_in_threadpool(export_pdf if format == "pdf" else export_xlsx, rows, title, subtitle, group_label)
    media = "application/pdf" if format == "pdf" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(content, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="timetable-{info["source"]}.{format}"',
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
    })

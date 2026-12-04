"""Read-only reporting for Sprint 7. All counts use actual timetable sessions."""
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
import re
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
    source_term: str | None = None
    course_prefix: str | None = None

    def timetable_kwargs(self):
        return {key: value for key, value in vars(self).items() if key not in {"source_term", "course_prefix"}}


def selection(
    source: Literal["draft", "published", "university"] = "draft",
    week_start: date | None = None,
    group_id: UUID | None = None,
    room_id: UUID | None = None,
    instructor_id: UUID | None = None,
    course_id: UUID | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    source_term: Annotated[str | None, Query(min_length=1, max_length=80)] = None,
    course_prefix: Annotated[str | None, Query(min_length=1, max_length=32)] = None,
) -> Selection:
    return Selection(source, week_start, group_id, room_id, instructor_id, course_id, q, source_term,
                     course_prefix.upper() if course_prefix else None)


Filters = Annotated[Selection, Depends(selection)]


def minutes(row):
    def value(t):
        return t.hour * 60 + t.minute + t.second / 60 if hasattr(t, "hour") else sum(float(p) * f for p, f in zip(str(t).split(":"), (60, 1, 1 / 60)))
    return round(value(row["end_time"]) - value(row["start_time"]), 2)


def overlaps(a, b):
    return str(a["start_time"]) < str(b["end_time"]) and str(b["start_time"]) < str(a["end_time"])


def metadata(filters, user=None):
    actual_source = "published" if user and user.role in (UserRole.STUDENT, UserRole.INSTRUCTOR) else filters.source
    details = {"source": actual_source, "week_start": filters.week_start, "generated_at": datetime.now(timezone.utc)}
    if actual_source == "university":
        details["source_term"] = filters.source_term
    return details


async def summary_rows(connection, user, filters):
    """Coordinator has an aggregate permission, never a general timetable permission."""
    if filters.source == 'university':
        from university_data import timetable
        return await timetable(connection, filters)
    if user.role != UserRole.COORDINATOR:
        return await planning.read_timetable(connection, user, **filters.timetable_kwargs())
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


@router.get("/source-terms")
async def imported_semesters(_: SummaryUser, connection: DbConnection):
    from university_data import source_terms
    return await source_terms(connection)


def course_prefix(code: str) -> str:
    match = re.match(r'[^\W\d_]+', code)
    return match[0].upper() if match else 'OTHER'


@router.get("/statistics")
async def statistics(user: Admin, connection: DbConnection, filters: Filters):
    universe = filters.source == 'university'
    if universe and filters.source_term and filters.source_term not in await imported_semesters(user, connection):
        raise HTTPException(422, 'Choose a semester from the imported timetable.')
    base = await summary_rows(connection, user, replace(filters, course_id=None, instructor_id=None, source_term=None))
    course_id = str(filters.course_id) if filters.course_id else None
    instructor_id = str(filters.instructor_id) if filters.instructor_id else None
    term_rows = [row for row in base if not universe or not filters.source_term or row['source_term'] == filters.source_term]
    prefix = filters.course_prefix
    match_prefix = lambda row: not prefix or course_prefix(row['course_code']) == prefix
    period = [row for row in term_rows if match_prefix(row)]
    courses_for_instructor = [row for row in period if not instructor_id or str(row['instructor_id']) == instructor_id]
    instructors_for_course = [row for row in period if not course_id or str(row['course_id']) == course_id]
    rows = [row for row in courses_for_instructor if not course_id or str(row['course_id']) == course_id]
    facets = {
        'course_prefix': sorted({course_prefix(row['course_code']) for row in term_rows
                                 if not instructor_id or str(row['instructor_id']) == instructor_id}),
        'course_id': sorted({str(row['course_id']) for row in courses_for_instructor}),
        'instructor_id': sorted({str(row['instructor_id']) for row in instructors_for_course}),
    }
    if universe and (prefix or course_id or instructor_id):
        facets['source_term'] = sorted({row['source_term'] for row in base
                                        if match_prefix(row) and (not course_id or str(row['course_id']) == course_id)
                                        and (not instructor_id or str(row['instructor_id']) == instructor_id)}, reverse=True)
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
        "facets": facets,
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


def workload_courses(rows, imported):
    courses = defaultdict(list)
    for row in rows:
        term = row.get('source_term') or '' if imported else ''
        courses[row['course_code'], row['course_name'], term].append(row)
    result = []
    for (code, name, term), meetings in sorted(courses.items()):
        assigned = list({row['source_block']: row for row in meetings}.values()) if imported else meetings
        result.append({'code': code, 'name': name, 'source_term': term or None, 'session_count': len(assigned),
                       'scheduled_minutes': round(sum(minutes(row) for row in assigned), 2)})
    return result


def workload_section_count(rows):
    return len({(row['course_code'], row['section_code']) for row in rows if row.get('section_code')})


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
                       "is_active": teacher["is_active"], "courses": workload_courses(section_rows, filters.source == 'university'),
                       "section_count": workload_section_count(section_rows),
                       "session_count": len(assigned), "scheduled_minutes": scheduled,
                       "weekly_limit_minutes": limit, "remaining_minutes": round(limit - scheduled, 2),
                       "utilization_percent": round(scheduled / limit * 100, 1),
                       "course_count": len({r["course_id"] for r in section_rows}), "group_count": len({r["group_id"] for r in section_rows})})
    # Retain historical assignments even if a teacher no longer exists in the current directory.
    known = {str(t["id"]) for t in teachers}
    for key, assigned in grouped.items():
        if key in known:
            continue
        result.append({"instructor_id": key, "email": assigned[0]["instructor_email"], "name": assigned[0].get("instructor_name"), "department": "Historical assignment",
                       "is_active": False, "courses": workload_courses(assigned, filters.source == 'university'),
                       "section_count": workload_section_count(assigned),
                       "session_count": len(assigned), "scheduled_minutes": sum(minutes(r) for r in assigned),
                       "weekly_limit_minutes": None, "remaining_minutes": None, "utilization_percent": None,
                       "course_count": len({r["course_id"] for r in assigned}), "group_count": len({r["group_id"] for r in assigned})})
    return {**metadata(filters), "totals": {"instructors": len(result), "sessions": sum(r['session_count'] for r in result),
            "scheduled_minutes": round(sum(r['scheduled_minutes'] for r in result), 2)}, "instructors": result}


def room_slots(configured, rows, bookable):
    slots = []
    seen = set()
    for slot in configured:
        key = (slot["day_of_week"], str(slot["start_time"]), str(slot["end_time"]))
        seen.add(key)
        assigned = [r for r in rows if r["day_of_week"] == slot["day_of_week"] and overlaps(r, slot)]
        slots.append({**dict(slot), "configured": True, "status": "occupied" if assigned else "free" if bookable else "unavailable", "sessions": assigned})
    # Archived intervals can contain several meetings, including shared sections.
    archived = {}
    for row in rows:
        key = (row["day_of_week"], str(row["start_time"]), str(row["end_time"]))
        if key not in seen:
            slot = archived.setdefault(key, {"id": row["time_slot_id"], "day_of_week": row["day_of_week"],
                                             "start_time": row["start_time"], "end_time": row["end_time"],
                                             "configured": False, "status": "occupied", "sessions": []})
            slot["sessions"].append(row)
    slots.extend(archived.values())
    slots.sort(key=lambda s: (s["day_of_week"], str(s["start_time"]), str(s["end_time"])))
    return slots


def room_is_bookable(room, physical):
    return room['is_active'] and room['capacity'] is not None and room['room_type'] is not None and all(row['is_active'] for row in physical)


@router.get("/rooms/availability")
async def rooms_by_status(user: Admin, connection: DbConnection, filters: Filters,
                          status: Literal['free', 'occupied']):
    rooms = {room['id']: room for room in await connection.fetch(
        "SELECT id,name,building,capacity,room_type,is_active FROM rooms ORDER BY name"
    )}
    components = await planning.room_component_map(connection)
    bookings = defaultdict(list)
    for row in await summary_rows(connection, user, filters):
        for resource in planning.room_resources(UUID(str(row['room_id'])), components):
            bookings[resource].append(row)
    configured = await connection.fetch("SELECT id,day_of_week,start_time,end_time FROM time_slots WHERE is_active ORDER BY day_of_week,start_time")
    result = {}
    for room_id, room in rooms.items():
        physical = [rooms[part] for part in components.get(room_id, ()) if part in rooms]
        can_show_free = filters.source == 'university' or room_is_bookable(room, physical)
        if status == 'free' and not can_show_free:
            continue
        candidates = {row['id']: row for resource in planning.room_resources(room_id, components)
                      for row in bookings[resource]}
        slots = room_slots(configured, list(candidates.values()), can_show_free)
        intervals = [{key: slot[key] for key in ('day_of_week', 'start_time', 'end_time')}
                     for slot in slots if slot['status'] == status]
        if intervals:
            result[room_id] = intervals
    return {"status": status, "rooms": result}


@router.get("/rooms/{room_id}/availability")
async def room_availability(room_id: UUID, user: Admin, connection: DbConnection,
                            source: Literal["draft", "published", "university"] = "draft", week_start: date | None = None,
                            source_term: Annotated[str | None, Query(min_length=1, max_length=80)] = None):
    room = await connection.fetchrow("SELECT id,name,building,capacity,room_type,is_active FROM rooms WHERE id=$1", room_id)
    if not room:
        raise HTTPException(404, "Room not found")
    filters = Selection(source, week_start, None, None, None, None, None, source_term)
    components = await planning.room_component_map(connection)
    keys = planning.room_resources(room_id, components)
    rows = [row for row in await summary_rows(connection, user, filters)
            if keys & planning.room_resources(UUID(str(row['room_id'])), components)]
    physical = [dict(row) for row in await connection.fetch("SELECT id,name,is_active FROM rooms WHERE id=ANY($1::uuid[]) ORDER BY name",
                                                             list(components.get(room_id, ())))]
    bookable = room_is_bookable(room, physical)
    configured = await connection.fetch("SELECT id,day_of_week,start_time,end_time FROM time_slots WHERE is_active ORDER BY day_of_week,start_time")
    slots = room_slots(configured, rows, source == 'university' or bookable)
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
        rows = await planning.read_timetable(connection, user, **filters.timetable_kwargs(),
                                             source_term=filters.source_term if user.role == UserRole.INSTRUCTOR else None)
    if filters.course_prefix:
        rows = [r for r in rows if course_prefix(r['course_code']) == filters.course_prefix]
    if day_of_week is not None:
        rows = [r for r in rows if r["day_of_week"] == day_of_week]
    if visible_days:
        allowed = {int(day) for day in visible_days.split(",")}
        rows = [r for r in rows if r["day_of_week"] in allowed]
    rows.sort(key=lambda r: (r["day_of_week"], str(r["start_time"]), r["course_code"], r["group_name"]))
    info = metadata(filters, user)
    title = "University timetable"
    subtitle = f"{info['source'].capitalize()} timetable"
    if user.role == UserRole.INSTRUCTOR and filters.source_term:
        subtitle = f"Personal timetable | Semester: {filters.source_term}"
    elif info["source"] == "university":
        subtitle += " | " + (f"Semester: {info['source_term']}" if info['source_term'] else "All semesters")
    elif filters.week_start:
        monday = filters.week_start - timedelta(days=filters.week_start.weekday())
        subtitle += f" | Week of {monday.isoformat()}"
    subtitle += f" | {len(rows)} classes"
    if filters.q or any((filters.group_id, filters.room_id, filters.instructor_id, filters.course_id,
                         filters.course_prefix, day_of_week, visible_days)):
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

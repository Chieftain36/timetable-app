"""Sprint 6 change requests, publication notifications and draft versions."""

import hashlib
import json
from collections import defaultdict
from typing import Annotated, Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field

import planning
from auth import require_roles
from database import DbConnection, missing_columns, require_schema
from models import CurrentUser, DatabaseText, ExplicitConfirmation, ScheduleDraft, UserRole
from scheduler import _duration, _slots_overlap

router = APIRouter(prefix="/api/v1/planning", tags=["Schedule changes"])
Instructor = Annotated[CurrentUser, Depends(require_roles([UserRole.INSTRUCTOR]))]
RequestReader = Annotated[CurrentUser, Depends(require_roles([UserRole.ADMIN, UserRole.INSTRUCTOR]))]
CHANGES_SCHEMA = {
    "schedule_change_requests": ("id", "schedule_id", "requester_id", "publication_id", "original", "proposed",
                                 "reason", "status", "decision_note", "reviewed_by", "reviewed_at", "created_at"),
    "timetable_notifications": ("id", "user_id", "request_id", "publication_id", "details", "created_at", "read_at", "event_key"),
}


class ChangeWrite(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    schedule_id: UUID
    time_slot_id: UUID
    room_id: UUID
    reason: DatabaseText = Field(min_length=1, max_length=600)


class DecisionWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approved", "rejected"]
    note: DatabaseText = Field(default="", max_length=600)


class RestoreWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: ExplicitConfirmation
    preview_token: Annotated[str | None, Field(pattern=r'^[0-9a-f]{64}$')] = None


async def ready(connection):
    return not await missing_columns(connection, CHANGES_SCHEMA)


async def require_ready(connection):
    await require_schema(connection, CHANGES_SCHEMA, "Schedule changes", "Apply migrations/005_schedule_changes.sql and 011_defense_polish.sql.")
    await planning.ensure_ready(connection)


def placement(row):
    return ScheduleDraft(**{field: row[field] for field in ScheduleDraft.model_fields})


def displayed_placement(row):
    return tuple(str(row.get(field)) for field in ('day_of_week', 'start_time', 'end_time', 'room_name'))


async def current_request_class(connection, schedule_id, original):
    current = await connection.fetchrow("""
        SELECT s.*, t.day_of_week, t.start_time, t.end_time, r.name AS room_name
        FROM schedules s JOIN time_slots t ON t.id=s.time_slot_id JOIN rooms r ON r.id=s.room_id
        WHERE s.id=$1
    """, schedule_id)
    if not current or placement(current) != placement(original) or displayed_placement(current) != displayed_placement(original):
        raise HTTPException(409, 'This class changed in the working draft. Ask the administrator to review it first.')
    return current


async def owned_class(connection, user, schedule_id):
    publication = await planning.latest_publication(connection)
    instructor = await connection.fetchval(
        "SELECT id FROM instructors WHERE user_id=$1 AND is_active", user.id
    )
    if publication and instructor:
        for row in planning.decode(publication["entries"]):
            if row["id"] == str(schedule_id) and row["instructor_id"] == str(instructor):
                return publication, row
    raise HTTPException(404, "Published class not found")


@router.get("/change-options/{schedule_id}")
async def change_options(schedule_id: UUID, user: Instructor, connection: DbConnection):
    await require_ready(connection)
    async with connection.transaction(isolation='repeatable_read', readonly=True):
        _, original = await owned_class(connection, user, schedule_id)
        current = await current_request_class(connection, schedule_id, original)
        pending = bool(await connection.fetchval("SELECT EXISTS(SELECT 1 FROM schedule_change_requests WHERE schedule_id=$1 AND status='pending')", schedule_id))
        slots, rooms = [], []
        if not current['is_locked'] and not pending:
            slots, rooms = await suitable_options(connection, current)
        return {'locked': current['is_locked'], 'pending_request': pending, 'slots': slots, 'rooms': rooms}


async def suitable_options(connection, current):
    tables = await planning.draft_resources(connection)
    source = placement(current)
    group = tables['student_groups'][source.group_id]
    teacher = tables['instructors'][source.instructor_id]
    course = tables['courses'][source.course_id]
    if not all(row['is_active'] for row in (group, teacher, course)):
        return [], []
    rule = await connection.fetchrow('SELECT * FROM course_room_rules WHERE course_id=$1', source.course_id)
    loads = await connection.fetch('SELECT * FROM teaching_loads WHERE course_id=$1', source.course_id)
    modes = {row['delivery_mode'] for row in loads if row['is_active'] and
             row['group_id']==source.group_id and row['instructor_id']==source.instructor_id}
    options = [room for room in tables['rooms'].values() if room['is_active']
               and room['capacity'] is not None and room['capacity'] >= group['student_count']
               and not planning.room_rule_issue(room, rule, modes)]
    options.sort(key=lambda room: (room['building'], room['name']))
    times = tables['time_slots']
    others = await connection.fetch('SELECT * FROM schedules WHERE id<>$1', current['id'])
    blocks = await connection.fetch("SELECT * FROM instructor_availability WHERE instructor_id=$1 AND status='unavailable'", source.instructor_id)
    duration = _duration(current)
    if (sum(_duration(times[row['time_slot_id']]) for row in others if row['instructor_id']==source.instructor_id)+duration >
        (teacher['max_weekly_minutes'] or teacher['max_hours']*60) or
        sum(_duration(times[row['time_slot_id']]) for row in others if row['course_id']==source.course_id and row['group_id']==source.group_id)+duration >
        course['max_hours']*60):
        return [], []
    valid_slots, seen_rooms = [], set()
    for slot in sorted(times.values(),key=lambda row: (row['day_of_week'],row['start_time'])):
        if not slot['is_active'] or slot['day_of_week']>6 or _duration(slot)!=duration:
            continue
        if any(_slots_overlap(slot,times[row['time_slot_id']]) for row in blocks):
            continue
        overlapping = [row for row in others if _slots_overlap(slot,times[row['time_slot_id']])]
        if any(row['group_id']==source.group_id or row['instructor_id']==source.instructor_id for row in overlapping):
            continue
        busy_rooms=set().union(*(tables['rooms'][row['room_id']].get('resource_ids',{row['room_id']}) for row in overlapping))
        room_ids = [r['id'] for r in options if not r.get('resource_ids',{r['id']}) & busy_rooms
                    and (slot['id'],r['id'])!=(source.time_slot_id,source.room_id)]
        if room_ids:
            valid_slots.append({**slot,'room_ids':room_ids})
            seen_rooms.update(room_ids)
    return valid_slots, [{key:r[key] for key in ('id','name','building','capacity')} for r in options if r['id'] in seen_rooms]


def serialize_request(row):
    data = dict(row)
    for field in ("original", "proposed"):
        data[field] = planning.decode(data[field])
    return data


@router.get("/change-requests")
async def list_requests(user: RequestReader, connection: DbConnection):
    await require_ready(connection)
    request_rows = "SELECT r.*,u.email AS requester_email FROM schedule_change_requests r LEFT JOIN users u ON u.id=r.requester_id"
    if user.role == UserRole.ADMIN:
        rows = await connection.fetch(request_rows + " ORDER BY r.created_at DESC")
    else:
        rows = await connection.fetch(
            request_rows + " WHERE r.requester_id=$1 ORDER BY r.created_at DESC", user.id
        )
    publication = await planning.latest_publication(connection)
    published = {str(row["id"]): row for row in planning.decode(publication["entries"])} if publication else {}
    draft = {str(row["id"]): row for row in await connection.fetch("SELECT * FROM schedules")}
    delivered = {row["request_id"]: row["publication_id"] for row in await connection.fetch(
        "SELECT request_id, min(publication_id) AS publication_id FROM timetable_notifications GROUP BY request_id"
    )}
    result = []
    for row in rows:
        item = serialize_request(row)
        item["workflow_status"] = item["status"]
        item["can_publish"] = False
        item["published_version"] = delivered.get(row["id"])
        if item["status"] == "approved":
            target = placement({**item["original"], **item["proposed"]})
            official = published.get(str(row["schedule_id"]))
            current = draft.get(str(row["schedule_id"]))
            if item["published_version"] or (official and placement(official) == target):
                item["workflow_status"] = "published"
                item["published_version"] = item["published_version"] or publication["id"]
            elif current and placement(current) == target:
                item["workflow_status"] = "ready_to_publish"
                item["can_publish"] = True
            else:
                item["workflow_status"] = "draft_changed"
        result.append(item)
    return result


@router.post("/change-requests", status_code=201)
async def submit_request(payload: ChangeWrite, user: Instructor, connection: DbConnection):
    from main import _validate_manual_schedule
    await require_ready(connection)
    publication, original = await owned_class(connection, user, payload.schedule_id)
    current = await current_request_class(connection, payload.schedule_id, original)
    if current["is_locked"]:
        raise HTTPException(409, "This class is locked. Ask an administrator to unlock it before requesting a change.")
    if await connection.fetchval("SELECT EXISTS(SELECT 1 FROM schedule_change_requests WHERE schedule_id=$1 AND status='pending')", payload.schedule_id):
        raise HTTPException(409, "You already have a pending request for this class. Wait for the administrator's decision before sending another request.")
    slot = await connection.fetchrow(
        "SELECT day_of_week,start_time,end_time FROM time_slots WHERE id=$1 AND is_active AND day_of_week<=6",
        payload.time_slot_id,
    )
    room = await connection.fetchval("SELECT name FROM rooms WHERE id=$1 AND is_active", payload.room_id)
    if not slot or not room:
        raise HTTPException(422, "Select an active time slot and room")
    if (payload.time_slot_id, payload.room_id) == (UUID(original["time_slot_id"]), UUID(original["room_id"])):
        raise HTTPException(422, "Change the time or room before submitting")
    proposed = {**dict(slot), "room_name": room, "room_id": payload.room_id, "time_slot_id": payload.time_slot_id}
    if _duration(slot)!=_duration(current):
        raise HTTPException(422, 'Choose a time slot with the same lesson duration.')
    await _validate_manual_schedule(connection, placement({**dict(current), **proposed}), payload.schedule_id)
    row = await connection.fetchrow(
        "INSERT INTO schedule_change_requests(requester_id,publication_id,schedule_id,original,proposed,reason) "
        "VALUES($1,$2,$3,$4::jsonb,$5::jsonb,$6) ON CONFLICT DO NOTHING RETURNING *",
        user.id, publication["id"], payload.schedule_id, json.dumps(original),
        json.dumps(jsonable_encoder(proposed)), payload.reason,
    )
    if not row:
        raise HTTPException(409, "You already have a pending request for this class. Wait for the administrator's decision before sending another request.")
    return serialize_request(row)


@router.put("/change-requests/{request_id}")
async def decide_request(request_id: UUID, payload: DecisionWrite, user: planning.Admin, connection: DbConnection):
    from main import _validate_manual_schedule

    await require_ready(connection)
    async with connection.transaction():
        request = await connection.fetchrow(
            "SELECT * FROM schedule_change_requests WHERE id=$1 FOR UPDATE", request_id
        )
        if not request:
            raise HTTPException(404, "Change request not found")
        if request["status"] != "pending":
            raise HTTPException(409, "This request has already been reviewed")
        if payload.decision == "approved":
            original, proposed = (planning.decode(request[field]) for field in ("original", "proposed"))
            current = await current_request_class(connection, request["schedule_id"], original)
            publication = await planning.latest_publication(connection)
            published = next(
                (row for row in planning.decode(publication["entries"]) if row["id"] == str(request["schedule_id"])),
                None,
            ) if publication else None
            if not published or placement(published) != placement(original) or displayed_placement(published)!=displayed_placement(original):
                raise HTTPException(409, "This class changed since the request. Ask for a new request.")
            if current["is_locked"]:
                raise HTTPException(409, "Unlock this class before approving its move")
            candidate = placement({**dict(current), **proposed})
            slot = await connection.fetchrow(
                "SELECT day_of_week,start_time,end_time FROM time_slots WHERE id=$1", candidate.time_slot_id
            )
            room = await connection.fetchval("SELECT name FROM rooms WHERE id=$1", candidate.room_id)
            if not slot or room != proposed["room_name"] or jsonable_encoder(dict(slot)) != {
                field: proposed[field] for field in ("day_of_week", "start_time", "end_time")
            }:
                raise HTTPException(409, "The proposed time or room changed. Ask for a new request.")
            if _duration(slot)!=_duration(current):
                raise HTTPException(409, "The lesson duration changed. Ask for a new request.")
            await _validate_manual_schedule(connection, candidate, request["schedule_id"])
            await connection.execute(
                "UPDATE schedules SET time_slot_id=$1, room_id=$2 WHERE id=$3",
                candidate.time_slot_id, candidate.room_id, request["schedule_id"],
            )
        row = await connection.fetchrow(
            "UPDATE schedule_change_requests SET status=$2, decision_note=$3, reviewed_by=$4, reviewed_at=now() "
            "WHERE id=$1 RETURNING *",
            request_id, payload.decision, payload.note.strip(), user.id,
        )
    return serialize_request(row)


def publication_changes(before, after):
    """Compare placement, not UUID churn. Ambiguous rebuilds report removals and additions."""
    old = {str(row['id']): row for row in before}
    new = {str(row['id']): row for row in after}
    for identifier in sorted(old.keys() & new.keys()):
        if planning.assignment_key(old[identifier]) == planning.assignment_key(new[identifier]):
            previous, current = old.pop(identifier), new.pop(identifier)
            if displayed_placement(previous) != displayed_placement(current):
                yield 'moved', previous, current
    grouped_old, grouped_new = defaultdict(list), defaultdict(list)
    for rows, grouped in ((old, grouped_old), (new, grouped_new)):
        for row in rows.values():
            grouped[tuple(map(str, planning.assignment_key(row)))].append(row)
    for key in sorted(grouped_old.keys() | grouped_new.keys()):
        remaining = defaultdict(list)
        for row in grouped_new[key]:
            remaining[displayed_placement(row)].append(row)
        removed = []
        for row in grouped_old[key]:
            matches = remaining[displayed_placement(row)]
            if matches:
                matches.pop()
            else:
                removed.append(row)
        added = [row for matches in remaining.values() for row in matches]
        if len(removed) == len(added) == 1:
            yield 'moved', removed[0], added[0]
        else:
            for row in removed:
                yield 'removed', row, None
            for row in added:
                yield 'added', None, row


async def notify_publication(connection, previous, version, rows):
    if not previous or not await ready(connection):
        return
    before = planning.decode(previous['entries'])
    after = jsonable_encoder(rows)
    requests = await connection.fetch("""
        SELECT id,schedule_id,original,proposed FROM schedule_change_requests
        WHERE status='approved' AND NOT EXISTS
            (SELECT 1 FROM timetable_notifications n WHERE n.request_id=schedule_change_requests.id)
        ORDER BY reviewed_at DESC,id
    """)
    by_schedule = defaultdict(list)
    for request in requests:
        by_schedule[str(request['schedule_id'])].append(request)
    fields = ('day_of_week', 'start_time', 'end_time', 'room_name')
    for kind, old, new in publication_changes(before, after):
        request_id = None
        if kind == 'moved':
            for request in by_schedule[str(old['id'])]:
                original, proposed = (planning.decode(request[field]) for field in ('original', 'proposed'))
                if (placement(old) == placement(original) and placement(new) == placement({**original, **proposed})
                    and displayed_placement(new) == displayed_placement(proposed)):
                    request_id = request['id']
                    break
        session = new or old
        event_key = kind+':'+str((old or {}).get('id',''))+':'+str((new or {}).get('id',''))
        details = {'kind':kind, 'course_code':session['course_code'],
                   'before':{key:old[key] for key in fields} if old else None,
                   'after':{key:new[key] for key in fields} if new else None}
        await connection.execute(
            """INSERT INTO timetable_notifications(user_id,request_id,publication_id,details,event_key)
               SELECT recipients.user_id,$1,$2,$3::jsonb,$4 FROM (
                   SELECT l.user_id FROM student_group_links l
                   JOIN users u ON u.id=l.user_id WHERE l.group_id=$5 AND u.role='student'
                   UNION SELECT i.user_id FROM instructors i
                   JOIN users u ON u.id=i.user_id WHERE i.id=$6 AND i.is_active AND u.role='instructor'
               ) recipients ON CONFLICT DO NOTHING""",
            request_id, version, json.dumps(details), event_key, UUID(session['group_id']), UUID(session['instructor_id']),
        )


@router.get("/notifications")
async def notifications(user: planning.User, connection: DbConnection):
    await require_ready(connection)
    rows = await connection.fetch(
        "SELECT id,publication_id,details,created_at,read_at FROM timetable_notifications "
        "WHERE user_id=$1 ORDER BY created_at DESC,id DESC", user.id
    )
    return [{**dict(row), "details": planning.decode(row["details"])} for row in rows]


@router.put("/notifications/{notification_id}/read")
async def read_notification(notification_id: UUID, user: planning.User, connection: DbConnection):
    await require_ready(connection)
    row = await connection.fetchrow(
        "UPDATE timetable_notifications SET read_at=COALESCE(read_at,now()) WHERE id=$1 AND user_id=$2 RETURNING read_at",
        notification_id, user.id,
    )
    if not row:
        raise HTTPException(404, "Notification not found")
    return dict(row)


@router.get("/versions")
async def versions(_: planning.Admin, connection: DbConnection):
    await require_ready(connection)
    return [dict(row) for row in await connection.fetch(
        "SELECT id,kind,created_at,jsonb_array_length(entries) AS class_count FROM timetable_versions ORDER BY id DESC"
    )]


@router.post("/versions", status_code=201)
async def save_version(user: planning.Admin, connection: DbConnection):
    await require_ready(connection)
    rows = await planning.all_draft(connection)
    if not rows:
        raise HTTPException(409, "The draft is empty")
    prefs, term = await planning.settings(connection)
    version = await connection.fetchval(
        "INSERT INTO timetable_versions(kind,created_by,entries,preferences,valid_from,valid_until) "
        "VALUES('draft',$1,$2::jsonb,$3::jsonb,$4,$5) RETURNING id",
        user.id, json.dumps(jsonable_encoder(rows)), prefs.model_dump_json(), term.start, term.end,
    )
    return {"id": version, "class_count": len(rows)}


async def version_entries(connection, version_id):
    await require_ready(connection)
    entries = await connection.fetchval("SELECT entries FROM timetable_versions WHERE id=$1", version_id)
    if entries is None:
        raise HTTPException(404, "Timetable version not found")
    return planning.decode(entries)


@router.get("/versions/{version_id}")
async def preview_version(version_id: int, _: planning.Admin, connection: DbConnection):
    return await version_entries(connection, version_id)


async def restore_preview(connection, version_id):
    saved = await version_entries(connection, version_id)
    resources = await planning.draft_resources(connection)
    rules = {row['course_id']: row for row in await connection.fetch('SELECT * FROM course_room_rules')}
    loads = await connection.fetch('SELECT * FROM teaching_loads')
    availability = await connection.fetch('SELECT * FROM instructor_availability')
    actual, warnings, errors = [], [], []
    for entry in saved:
        row = {'id':UUID(entry['id']), **placement(entry).model_dump(), 'is_locked': bool(entry.get('is_locked'))}
        try:
            course, room, instructor, group, slot = [resources[table][row[field]]
                for field, table in planning.RESOURCE_TABLES.items()]
        except KeyError:
            errors.append(f"{entry['course_code']} · {entry['group_name']}: a referenced record no longer exists.")
            continue
        live = {**row, 'course_code':course['code'], 'course_name':course['name'],
                'room_name':room['name'], 'group_name':group['name'], 'instructor_name':instructor.get('full_name'),
                **{field:slot[field] for field in ('day_of_week','start_time','end_time')}}
        actual.append(live)
        if displayed_placement(entry) != displayed_placement(live):
            warnings.append({'course_code':course['code'], 'group_name':group['name'], 'before':entry, 'after':live})
    if not saved:
        errors.append('The selected version is empty.')
    target = {str(row['id']): row for row in actual}
    locked = await connection.fetch("SELECT * FROM schedules WHERE is_locked")
    for row in locked:
        live = target.get(str(row['id']))
        if not live or placement(row) != placement(live):
            errors.append('Restore would move or remove a locked class.')
    by_id = {str(row['id']):row for row in actual}
    for issue in planning.check_draft(actual, resources, rules, loads, availability, require_nonempty=False):
        labels = [f"{by_id[key]['course_code']} · {by_id[key]['group_name']}" for key in issue['schedule_ids'] if key in by_id]
        errors.append((', '.join(labels)+': ' if labels else '')+issue['detail'])
    body = jsonable_encoder({'classes':actual,'warnings':warnings,'errors':list(dict.fromkeys(errors))})
    body['preview_token'] = hashlib.sha256(json.dumps(body,sort_keys=True).encode()).hexdigest()
    return body, {str(row['id']) for row in locked}


@router.get("/versions/{version_id}/restore-preview")
async def preview_restore(version_id: int, _: planning.Admin, connection: DbConnection):
    async with connection.transaction(isolation='repeatable_read', readonly=True):
        preview, _ = await restore_preview(connection, version_id)
    return preview


@router.post("/versions/{version_id}/restore")
async def restore_version(version_id: int, payload: RestoreWrite, _: planning.Admin, connection: DbConnection):
    try:
        async with connection.transaction():
            preview, locked_ids = await restore_preview(connection, version_id)
            if preview['errors']:
                raise HTTPException(409, '\n'.join(preview['errors']))
            if (preview['warnings'] or payload.preview_token) and payload.preview_token != preview['preview_token']:
                raise HTTPException(409, 'Review the current restore preview before confirming. The saved placement or catalog has changed.')
            rows = preview['classes']
            await connection.execute("DELETE FROM schedules WHERE NOT is_locked")
            await connection.executemany(
                "INSERT INTO schedules(id,course_id,room_id,instructor_id,group_id,time_slot_id,is_locked) "
                "VALUES($1,$2,$3,$4,$5,$6,$7)",
                [(UUID(row["id"]), *(UUID(row[field]) for field in ("course_id", "room_id", "instructor_id", "group_id", "time_slot_id")), bool(row.get("is_locked")))
                 for row in rows if row["id"] not in locked_ids],
            )
            await planning.validate_all(connection, await connection.fetch("SELECT * FROM schedules"))
            from audit_history import record_restore
            await record_restore(connection, version_id, len(rows))
    except asyncpg.IntegrityConstraintViolationError:
        raise HTTPException(409, "The version references unavailable data or contains a conflict") from None
    return {"version_id": version_id, "restored_count": len(rows)}

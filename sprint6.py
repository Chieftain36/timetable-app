"""Sprint 6 change requests, publication notifications and draft versions."""

import json
from typing import Annotated, Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

import planning
from auth import require_roles
from database import DbConnection, missing_columns, require_schema
from models import CurrentUser, ScheduleDraft, UserRole

router = APIRouter(prefix="/api/v1/planning", tags=["Schedule changes"])
Instructor = Annotated[CurrentUser, Depends(require_roles([UserRole.INSTRUCTOR]))]
CHANGES_SCHEMA = {
    "schedule_change_requests": ("id", "schedule_id", "requester_id", "publication_id", "original", "proposed",
                                 "reason", "status", "decision_note", "reviewed_by", "reviewed_at", "created_at"),
    "timetable_notifications": ("id", "user_id", "request_id", "publication_id", "details", "created_at", "read_at"),
}


class ChangeWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schedule_id: UUID
    time_slot_id: UUID
    room_id: UUID
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]


class DecisionWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approved", "rejected"]
    note: str = Field(default="", max_length=600)


class RestoreWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: Literal[True]


async def ready(connection):
    return not await missing_columns(connection, CHANGES_SCHEMA)


async def require_ready(connection):
    await require_schema(connection, CHANGES_SCHEMA, "Schedule changes", "Check migrations/005_schedule_changes.sql.")
    await planning.ensure_ready(connection)


def placement(row):
    return ScheduleDraft(**{field: row[field] for field in ScheduleDraft.model_fields})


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
    await owned_class(connection, user, schedule_id)
    locked = bool(await connection.fetchval("SELECT is_locked FROM schedules WHERE id=$1", schedule_id))
    pending = bool(await connection.fetchval("SELECT EXISTS(SELECT 1 FROM schedule_change_requests WHERE schedule_id=$1 AND status='pending')", schedule_id))
    return {
        "locked": locked,
        "pending_request": pending,
        "slots": [dict(row) for row in await connection.fetch(
            "SELECT id,day_of_week,start_time,end_time FROM time_slots "
            "WHERE is_active AND day_of_week <= 6 ORDER BY day_of_week,start_time"
        )],
        "rooms": [dict(row) for row in await connection.fetch(
            "SELECT id,name FROM rooms WHERE is_active ORDER BY name"
        )],
    }


def serialize_request(row):
    data = dict(row)
    for field in ("original", "proposed"):
        data[field] = planning.decode(data[field])
    return data


@router.get("/change-requests")
async def list_requests(user: planning.User, connection: DbConnection):
    await require_ready(connection)
    if user.role == UserRole.ADMIN:
        rows = await connection.fetch("SELECT * FROM schedule_change_requests ORDER BY created_at DESC")
    elif user.role == UserRole.INSTRUCTOR:
        rows = await connection.fetch(
            "SELECT * FROM schedule_change_requests WHERE requester_id=$1 ORDER BY created_at DESC", user.id
        )
    else:
        raise HTTPException(403, "Change requests are available to instructors and administrators")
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
    await require_ready(connection)
    publication, original = await owned_class(connection, user, payload.schedule_id)
    if await connection.fetchval("SELECT is_locked FROM schedules WHERE id=$1", payload.schedule_id):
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
            current = await connection.fetchrow("SELECT * FROM schedules WHERE id=$1", request["schedule_id"])
            publication = await planning.latest_publication(connection)
            published = next(
                (row for row in planning.decode(publication["entries"]) if row["id"] == str(request["schedule_id"])),
                None,
            ) if publication else None
            if not current or not published or placement(current) != placement(original) or placement(published) != placement(original):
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


async def notify_publication(connection, previous, version, rows):
    """Deliver each approved change once, when that placement is first published."""
    if not previous or not await ready(connection):
        return
    before = {row["id"]: row for row in planning.decode(previous["entries"])}
    after = {str(row["id"]): row for row in rows}
    requests = await connection.fetch(
        "SELECT id,schedule_id,original,proposed FROM schedule_change_requests "
        "WHERE status='approved' AND NOT EXISTS "
        "(SELECT 1 FROM timetable_notifications n WHERE n.request_id=schedule_change_requests.id)"
    )
    for request in requests:
        key = str(request["schedule_id"])
        old, new = before.get(key), after.get(key)
        if not old or not new:
            continue
        original, proposed = (planning.decode(request[field]) for field in ("original", "proposed"))
        if placement(old) != placement(original) or placement(old) == placement(new):
            continue
        if placement(new) != placement({**original, **proposed}):
            continue
        fields = ("day_of_week", "start_time", "end_time", "room_name")
        details = {
            "course_code": new["course_code"],
            "before": {field: old[field] for field in fields},
            "after": {field: new[field] for field in fields},
        }
        await connection.execute(
            """INSERT INTO timetable_notifications(user_id,request_id,publication_id,details)
               SELECT recipients.user_id,$1,$2,$3::jsonb FROM (
                   SELECT l.user_id FROM student_group_links l
                   JOIN users u ON u.id=l.user_id WHERE l.group_id=$4 AND u.role='student'
                   UNION SELECT i.user_id FROM instructors i
                   JOIN users u ON u.id=i.user_id WHERE i.id=$5 AND i.is_active AND u.role='instructor'
               ) recipients ON CONFLICT DO NOTHING""",
            request["id"], version, json.dumps(jsonable_encoder(details)),
            new["group_id"], new["instructor_id"],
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


@router.post("/versions/{version_id}/restore")
async def restore_version(version_id: int, payload: RestoreWrite, _: planning.Admin, connection: DbConnection):
    rows = await version_entries(connection, version_id)
    if not rows:
        raise HTTPException(409, "The selected version is empty")
    target = {row["id"]: row for row in rows}
    try:
        async with connection.transaction():
            locked = await connection.fetch("SELECT * FROM schedules WHERE is_locked")
            for current in locked:
                row = target.get(str(current["id"]))
                if not row or placement(row) != placement(current):
                    raise HTTPException(409, "Restore would move or remove a locked class")
            locked_ids = {str(row["id"]) for row in locked}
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

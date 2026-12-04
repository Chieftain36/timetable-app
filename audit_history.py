"""US35: read-only timetable audit history and transactional actor context.

The schema/trigger installation is explicit.  Starting the application does not
install a migration or backfill events for older actions.
"""
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, Path, Query

from auth import require_roles
from database import DbConnection, missing_columns, require_schema
from models import CurrentUser, UserRole
from planning import decode

router = APIRouter(prefix="/api/v1/insights", tags=["Timetable history"])
Admin = Annotated[CurrentUser, Depends(require_roles([UserRole.ADMIN]))]

ACTION_NAMES = (
    "session.created", "session.updated", "session.deleted", "session.locked",
    "session.unlocked", "version.saved", "version.published", "version.restored", "request.submitted",
    "request.approved", "request.rejected", "settings.updated",
    "catalog.created", "catalog.updated", "catalog.deleted",
)
ENTITY_NAMES = (
    "schedules", "timetable_versions", "schedule_change_requests", "planning_settings",
    "time_slots", "rooms", "courses", "teaching_loads", "course_room_rules",
)
HISTORY_SCHEMA = {
    "timetable_audit_events": ("id", "occurred_at", "actor_id", "actor_email", "action", "entity",
                               "entity_id", "before", "after"),
}


async def configure_actor(connection, user: CurrentUser) -> None:
    """Attach a verified account to the current mutation transaction only.

    Call this after get_current_user has verified the account.  Values are not
    read from arbitrary request headers and expire at the transaction boundary.
    """
    if not connection.is_in_transaction():
        return
    await connection.execute(
        "SELECT set_config('timetable.actor_id', $1, true), "
        "set_config('timetable.actor_email', $2, true)",
        str(user.id), str(user.email),
    )


async def require_ready(connection):
    await require_schema(connection, HISTORY_SCHEMA, "Change history", "Check migrations/006_sprint7.sql.")


async def record_restore(connection, version_id: int, class_count: int) -> None:
    """Record an explicit successful restore in the same transaction as its rows.

    Older installations may still run Sprint 6 before installing the new schema.
    A missing history table must not change their existing restore workflow.
    """
    if await missing_columns(connection, HISTORY_SCHEMA):
        return
    await connection.execute(
        "INSERT INTO timetable_audit_events(actor_id,actor_email,action,entity,entity_id,after) "
        "VALUES(NULLIF(current_setting('timetable.actor_id',true),'')::uuid,"
        "NULLIF(current_setting('timetable.actor_email',true),''),'version.restored',"
        "'timetable_versions',$1,jsonb_build_object('version_id',$2::bigint,'class_count',$3::int))",
        str(version_id), version_id, class_count,
    )


def event_data(row):
    result = dict(row)
    for field in ("before", "after"):
        result[field] = decode(result[field]) if result[field] is not None else None
    return result


@router.get("/history")
async def history(
    _: Admin, connection: DbConnection,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=1000000)] = 0,
    action: str | None = None,
    entity: str | None = None,
    actor_only: bool = False,
    comparison_only: bool = False,
):
    await require_ready(connection)
    if action is not None and action not in ACTION_NAMES:
        raise HTTPException(422, "Choose a valid history action")
    if entity is not None and entity not in ENTITY_NAMES:
        raise HTTPException(422, "Choose a valid history entity")
    comparable = "before IS NOT NULL AND after IS NOT NULL AND before IS DISTINCT FROM after"
    actions = await connection.fetch(
        f"SELECT action,bool_or({comparable}) AS has_comparison FROM timetable_audit_events "
        "WHERE ($1::text IS NULL OR entity=$1) AND (NOT $2 OR actor_email IS NOT NULL) GROUP BY action",
        entity, actor_only,
    )
    # A window count and one statement keep the pagination result coherent with
    # concurrent schedule changes.  An empty page still needs the filtered total.
    condition = ("WHERE ($1::text IS NULL OR action=$1) AND ($2::text IS NULL OR entity=$2) "
                 "AND (NOT $3 OR actor_email IS NOT NULL) "
                 f"AND (NOT $4 OR ({comparable}))")
    rows = await connection.fetch(
        "SELECT id,occurred_at,actor_id,actor_email,"
        "(SELECT u.email FROM users u WHERE u.id=timetable_audit_events.actor_id) AS actor_current_email,"
        "action,entity,entity_id,before,after,"
        "count(*) OVER() AS total FROM timetable_audit_events " + condition +
        " ORDER BY occurred_at DESC,id DESC LIMIT $5 OFFSET $6",
        action, entity, actor_only, comparison_only, limit, offset,
    )
    total = rows[0]["total"] if rows else await connection.fetchval(
        "SELECT count(*) FROM timetable_audit_events " + condition, action, entity, actor_only, comparison_only
    )
    items = []
    for row in rows:
        item = event_data(row)
        item.pop("total", None)
        items.append(item)
    return {"items": items, "total": total, "limit": limit, "offset": offset,
            "actions": [item['action'] for item in actions if not comparison_only or item['has_comparison']],
            "has_comparison": any(item['has_comparison'] for item in actions if not action or item['action'] == action),
            "has_more": offset + len(items) < total}


@router.get("/history/{event_id}")
async def history_detail(
    event_id: Annotated[int, Path(ge=1, le=9223372036854775807)],
    _: Admin, connection: DbConnection,
):
    await require_ready(connection)
    row = await connection.fetchrow(
        "SELECT id,occurred_at,actor_id,actor_email,"
        "(SELECT u.email FROM users u WHERE u.id=timetable_audit_events.actor_id) AS actor_current_email,"
        "action,entity,entity_id,before,after "
        "FROM timetable_audit_events WHERE id=$1", event_id,
    )
    if row is None:
        raise HTTPException(404, "History event not found")
    return event_data(row)

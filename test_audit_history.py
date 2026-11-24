"""US35 acceptance checks against the existing disposable PostgreSQL fixture."""
from pathlib import Path
from uuid import uuid4

import asyncpg
import pytest

from audit_history import configure_actor
from models import CurrentUser
from test_planning import anyio_backend, live_planning


async def install(d):
    # Installation is restricted to the fixture's new private schema.  This test
    # never upgrades the user's existing database schema or rewrites history.
    assert d["schema"].startswith("planning_test_")
    migration = Path("migrations/006_sprint7.sql").read_text(encoding="utf-8")
    await d["c"].execute(migration)
    await d["c"].execute(migration)


def schedule_body(d, slot=0):
    return {"course_id": d["courses"][0]["id"], "group_id": d["groups"][0]["id"],
            "instructor_id": d["teachers"][0]["id"], "room_id": d["rooms"][0]["id"],
            "time_slot_id": d["slots"][slot]["id"]}


@pytest.mark.anyio
async def test_audit_actor_snapshots_order_pagination_and_permissions(live_planning):
    d = live_planning
    await install(d)
    api = d["api"]
    initial = await api("/insights/history")
    baseline = initial["total"]
    schedule = await api("/schedules", "POST", schedule_body(d), expected=201)
    events = await api("/insights/history?action=session.created&limit=1")
    assert events["items"][0]["entity_id"] == schedule["id"]
    event = events["items"][0]
    assert event["actor_id"] == str(d["ids"]["admin"])
    assert event["actor_email"] == "admin@example.com"
    assert event["occurred_at"]
    assert event["before"] is None
    assert event["after"]["course_code"] == "TEST0"
    assert event["after"]["room_name"] == "D101"
    assert event["after"]["start_time"] == "08:00:00"
    assert "password" not in str(event).lower()
    assert "instructor_email" not in event["after"]
    detail = await api(f"/insights/history/{event['id']}")
    assert detail == event
    for role in ["teacher", "other", "student", "unlinked"]:
        await api("/insights/history", role=role, expected=403)
        await api(f"/insights/history/{event['id']}", role=role, expected=403)

    await api("/schedules/" + schedule["id"], "PATCH", {"time_slot_id": d["slots"][1]["id"]})
    moved = (await api("/insights/history?action=session.updated"))["items"][0]
    assert moved["before"]["start_time"] == "08:00:00"
    assert moved["after"]["start_time"] == "09:00:00"
    await api("/planning/locks/" + schedule["id"], "PUT", {"locked": True})
    await api("/planning/locks/" + schedule["id"], "PUT", {"locked": False})
    await api("/schedules/" + schedule["id"], "DELETE")
    history = await api("/insights/history?entity=schedules")
    assert [row["action"] for row in history["items"][:5]] == [
        "session.deleted", "session.unlocked", "session.locked", "session.updated", "session.created"
    ]
    assert history["items"][0]["before"]["course_code"] == "TEST0"
    assert history["items"][0]["after"] is None
    page = await api("/insights/history?entity=schedules&limit=2&offset=2")
    assert len(page["items"]) == 2 and page["has_more"] is True
    assert page["items"] == history["items"][2:4]
    empty = await api("/insights/history?offset=1000000")
    assert empty["items"] == [] and empty["total"] >= baseline + 5 and not empty["has_more"]
    await api("/insights/history?action=unknown", expected=422)
    await api("/insights/history?entity=users", expected=422)
    await api("/insights/history?limit=101", expected=422)
    await api("/insights/history/9223372036854775807", expected=404)


@pytest.mark.anyio
async def test_audit_rollbacks_noop_append_only_and_actor_does_not_leak(live_planning):
    d = live_planning
    await install(d)
    api, c = d["api"], d["c"]
    row = await api("/schedules", "POST", schedule_body(d), expected=201)
    initial = await api("/insights/history")
    # A failed write produces no successful-change event.
    await api("/schedules", "POST", schedule_body(d), expected=409)
    await api("/schedules/batch", "DELETE", {"schedule_ids": [row["id"], str(uuid4())]}, expected=404)
    assert (await api("/insights/history"))["total"] == initial["total"]
    await api("/schedules/" + row["id"], "PATCH", {"time_slot_id": d["slots"][0]["id"]})
    assert (await api("/insights/history"))["total"] == initial["total"]

    for sql in ["UPDATE timetable_audit_events SET action='changed'", "DELETE FROM timetable_audit_events", "TRUNCATE timetable_audit_events"]:
        with pytest.raises(asyncpg.ObjectNotInPrerequisiteStateError, match="append-only"):
            await c.execute(sql)
    async with c.transaction():
        await configure_actor(c, CurrentUser(id=d["ids"]["teacher"], email="teacher@example.com", role="instructor"))
        await c.execute("UPDATE schedules SET is_locked=true WHERE id=$1", row["id"])
    assert await c.fetchval("SELECT NULLIF(current_setting('timetable.actor_id',true),'')") is None
    # A direct maintenance write without a verified actor is explicitly unattributed.
    await c.execute("UPDATE schedules SET is_locked=false WHERE id=$1", row["id"])
    last = (await api("/insights/history"))["items"][0]
    assert last["actor_id"] is None and last["actor_email"] is None


@pytest.mark.anyio
async def test_audit_versions_request_decisions_and_restore_summary(live_planning):
    d = live_planning
    await install(d)
    api = d["api"]
    schedule = await api("/schedules", "POST", schedule_body(d), expected=201)
    await api("/planning/publish", "POST", {"confirm": True})
    snapshot = await api("/planning/versions", "POST", {}, expected=201)
    saved = (await api("/insights/history?action=version.saved"))["items"][0]
    assert saved["after"]["class_count"] == 1 and "entries" not in saved["after"]
    publication = (await api("/insights/history?action=version.published"))["items"][0]
    assert publication["after"]["kind"] == "published"
    request = await api("/planning/change-requests", "POST", {
        "schedule_id": schedule["id"], "time_slot_id": d["slots"][1]["id"],
        "room_id": schedule["room_id"], "reason": "Synthetic audit test",
    }, role="teacher", expected=201)
    submitted = (await api("/insights/history?action=request.submitted"))["items"][0]
    assert submitted["actor_email"] == "teacher@example.com"
    assert submitted["after"]["reason"] == "Synthetic audit test"
    assert "requester_id" not in submitted["after"]
    assert "instructor_email" not in submitted["after"]["original"]
    await api("/planning/change-requests/" + request["id"], "PUT", {"decision": "approved"})
    approved = (await api("/insights/history?action=request.approved"))["items"][0]
    assert approved["before"]["status"] == "pending" and approved["after"]["status"] == "approved"
    await api(f"/planning/versions/{snapshot['id']}/restore", "POST", {"confirm": True})
    restored = (await api("/insights/history?action=version.restored"))["items"][0]
    assert restored["after"]["version_id"] == snapshot["id"]
    assert restored["after"]["class_count"] == 1


@pytest.mark.anyio
async def test_audit_unavailable_schema_has_clear_error(live_planning):
    d = live_planning
    # The fixture may include the additive Sprint 7 schema already.
    await d["c"].execute("DROP TABLE IF EXISTS timetable_audit_events CASCADE")
    assert "006_sprint7.sql" in (await d["api"]("/insights/history", expected=503))["detail"]


@pytest.mark.anyio
async def test_audit_catalog_slot_updates_and_failed_write_rollback(live_planning):
    d = live_planning
    await install(d)
    api = d["api"]
    # A slot may change before a class uses it. Once it is in use, existing
    # scheduling validation prevents a silent timetable move through the slot.
    slot = await api("/time-slots", "POST", {
        "day_of_week": 3, "start_time": "09:00", "end_time": "10:00"
    }, expected=201)
    created = (await api("/insights/history?action=catalog.created&entity=time_slots"))["items"][0]
    assert created["entity_id"] == slot["id"] and created["before"] is None
    assert created["after"]["start_time"] == "09:00:00"
    await api("/time-slots/" + slot["id"], "PATCH", {"start_time": "09:15", "end_time": "10:15"})
    updated = (await api("/insights/history?action=catalog.updated&entity=time_slots"))["items"][0]
    assert updated["before"]["start_time"] == "09:00:00"
    assert updated["after"]["start_time"] == "09:15:00"
    assert updated["actor_email"] == "admin@example.com"
    before = (await api("/insights/history"))["total"]
    await api("/time-slots/" + slot["id"], "PATCH", {
        "day_of_week": 1, "start_time": "09:15", "end_time": "10:15"
    }, expected=409)
    assert (await api("/insights/history"))["total"] == before
    await api("/time-slots/" + slot["id"], "DELETE", expected=204)
    deleted = (await api("/insights/history?action=catalog.deleted&entity=time_slots"))["items"][0]
    assert deleted["before"]["start_time"] == "09:15:00" and deleted["after"] is None
    # course_room_rules uses course_id rather than id; the history entity must
    # remain identifiable and cannot fail the domain operation.
    rule_id = d["courses"][0]["id"]
    await api("/planning/course-rules/" + rule_id, "PUT", {"room_type": "practical", "required_features": []})
    rule = (await api("/insights/history?action=catalog.updated&entity=course_room_rules"))["items"][0]
    assert rule["entity_id"] == rule_id
    assert rule["before"]["required_features"] == ["computer-lab"]
    assert rule["after"]["required_features"] == []

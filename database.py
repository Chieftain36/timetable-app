"""Shared request connection and transaction boundary for authentication and routes."""
from collections.abc import AsyncIterator
from typing import Annotated

import asyncpg
from fastapi import Depends, HTTPException, Request, status


async def get_connection(request: Request) -> AsyncIterator[asyncpg.Connection]:
    pool: asyncpg.Pool | None = getattr(request.app.state, "pool", None)
    if pool is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database is not ready",
        )
    async with pool.acquire() as connection:
        # Serialize domain writes across workers, including generation and deactivation.
        # READ COMMITTED reads after the lock see the preceding writer's committed state.
        read_only_post = request.method == "POST" and request.url.path == "/api/v1/planning/assistant"
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and not read_only_post and not request.url.path.endswith("/auth/login"):
            async with connection.transaction():
                await connection.execute("SELECT pg_advisory_xact_lock(20261005)")
                yield connection
        else:
            yield connection


DbConnection = Annotated[asyncpg.Connection, Depends(get_connection, scope="function")]


async def missing_columns(connection, requirements):
    """Check the active schema without falling through to other schemas."""
    tables, columns = zip(*((table, column) for table, fields in requirements.items() for column in fields))
    rows = await connection.fetch("""
        SELECT table_name || '.' || column_name AS field
        FROM unnest($1::text[], $2::text[]) AS required(table_name, column_name)
        WHERE NOT EXISTS (
            SELECT 1 FROM pg_attribute
            WHERE attrelid = to_regclass(format('%I.%I', current_schema(), table_name))
              AND attname = column_name AND attnum > 0 AND NOT attisdropped
        )
        ORDER BY field
    """, tables, columns)
    return [row["field"] for row in rows]


async def require_schema(connection, requirements, feature, upgrade):
    missing = await missing_columns(connection, requirements)
    if missing:
        raise HTTPException(503, f"{feature} schema is incomplete. {upgrade} Missing: {', '.join(missing)}.")

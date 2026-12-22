"""
E2E tests for concurrent tool calls against one server process.

MCP clients may send several tool calls at once (for example to tools marked
readOnlyHint). Each call must get its own result, and --init-sql must not fail
because another call ran it first. See issue #127.
"""

import asyncio
import json

import duckdb
import pytest

from tests.e2e.conftest import get_mcp_client, get_result_text

ROUNDS = 30
CALLS_PER_ROUND = 4
ROWS = 500


@pytest.fixture
def local_db(tmp_path):
    """Create a small local DuckDB file."""
    db_path = tmp_path / "demo.duckdb"
    conn = duckdb.connect(str(db_path))
    conn.execute("CREATE TABLE t AS SELECT 1 AS x")
    conn.close()
    return str(db_path)


@pytest.fixture
def locked_init_sql(tmp_path):
    """Init SQL that hardens and then locks the configuration."""
    sql_file = tmp_path / "init.sql"
    sql_file.write_text("SET enable_external_access = false;\nSET lock_configuration = true;\n")
    return str(sql_file)


def _check(result, n: int) -> str | None:
    """Return None if the result is exactly the rows for `n`, else a description."""
    text = get_result_text(result)
    if result.is_error:
        return f"call {n} failed: {text[:200]}"
    data = json.loads(text)
    expected_rows = [[n]] * ROWS
    if data.get("columns") != ["x"] or data.get("rows") != expected_rows:
        return f"call {n} returned wrong result: {text[:200]}"
    return None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "connection_mode", ["--ephemeral-connections", "--no-ephemeral-connections"]
)
@pytest.mark.parametrize("with_init_sql", [False, True], ids=["no-init-sql", "locked-init-sql"])
async def test_concurrent_queries_return_their_own_results(
    local_db, locked_init_sql, connection_mode, with_init_sql
):
    """Concurrent execute_query calls on a read-only file each get their own rows."""
    args = ["--db-path", local_db, connection_mode]
    if with_init_sql:
        args += ["--init-sql", locked_init_sql]
    client = get_mcp_client(*args)

    problems = []
    async with client:
        for _ in range(ROUNDS):
            numbers = range(1, CALLS_PER_ROUND + 1)
            results = await asyncio.gather(
                *(
                    client.call_tool_mcp(
                        "execute_query", {"sql": f"SELECT {n} AS x FROM range({ROWS})"}
                    )
                    for n in numbers
                )
            )
            problems.extend(p for n, r in zip(numbers, results) if (p := _check(r, n)))

    assert not problems, (
        f"{len(problems)} of {ROUNDS * CALLS_PER_ROUND} calls wrong:\n" + "\n".join(problems[:5])
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "connection_mode", ["--ephemeral-connections", "--no-ephemeral-connections"]
)
async def test_concurrent_first_catalog_calls_with_locked_init_sql(
    local_db, locked_init_sql, connection_mode
):
    """Concurrent first calls after startup do not trip over the init SQL."""
    client = get_mcp_client("--db-path", local_db, "--init-sql", locked_init_sql, connection_mode)

    async with client:
        results = await asyncio.gather(*(client.call_tool_mcp("list_tables", {}) for _ in range(4)))
        for result in results:
            assert result.is_error is False, get_result_text(result)
            assert "t" in [table["name"] for table in json.loads(get_result_text(result))["tables"]]

        # The locked configuration still holds after the concurrent calls.
        result = await client.call_tool_mcp(
            "execute_query", {"sql": "SET enable_external_access = true"}
        )
        assert result.is_error is True

"""
List columns tool - List all columns of a table or view.
"""

from typing import Any

from ..database import quote_sql_string, sql_name_matches

DESCRIPTION = (
    "List all columns of a table or view with their types and comments. "
    "If database/schema are not specified, uses the current database/schema."
)


def list_columns(
    table: str,
    db_client: Any,
    database: str | None = None,
    schema: str | None = None,
) -> dict[str, Any]:
    """
    List all columns of a table or view.

    Args:
        table: Table or view name
        db_client: DatabaseClient instance (injected by server)
        database: Database name (defaults to current database)
        schema: Schema name (defaults to current schema)

    Returns:
        JSON-serializable dict with column list or error
    """
    try:
        # Get current database if not specified
        if database is None:
            _, _, db_rows = db_client.execute_raw("SELECT current_database()")
            database = db_rows[0][0]

        # Get current schema if not specified
        if schema is None:
            _, _, schema_rows = db_client.execute_raw("SELECT current_schema()")
            schema = schema_rows[0][0]

        # Resolve the object first so a missing table/view is not reported as an
        # existing table with zero columns.
        _, _, object_rows = db_client.execute_raw(f"""
            SELECT object_type, database_name, schema_name, name
            FROM (
                SELECT 'table' AS object_type, database_name, schema_name, table_name AS name
                FROM duckdb_tables()

                UNION ALL

                SELECT 'view' AS object_type, database_name, schema_name, view_name AS name
                FROM duckdb_views()
            )
            WHERE {sql_name_matches("database_name", database)}
              AND {sql_name_matches("schema_name", schema)}
              AND {sql_name_matches("name", table)}
            ORDER BY
                database_name = {quote_sql_string(database)} DESC,
                schema_name = {quote_sql_string(schema)} DESC,
                name = {quote_sql_string(table)} DESC
            LIMIT 1
        """)
        if not object_rows:
            return {
                "success": False,
                "database": database,
                "schema": schema,
                "table": table,
                "error": f"Table or view not found: {database}.{schema}.{table}",
                "errorType": "NotFoundError",
            }
        # Carry on with the names as the catalog spells them.
        object_type, database, schema, table = object_rows[0]

        # Query columns using DuckDB system function
        sql = f"""
            SELECT
                column_name as name,
                data_type as type,
                is_nullable = 'YES' as nullable,
                comment
            FROM duckdb_columns()
            WHERE database_name = {quote_sql_string(database)}
              AND schema_name = {quote_sql_string(schema)}
              AND table_name = {quote_sql_string(table)}
            ORDER BY column_index
        """

        _, _, rows = db_client.execute_raw(sql)

        # Transform results
        columns = [
            {
                "name": row[0],
                "type": row[1],
                "nullable": bool(row[2]),
                "comment": row[3] if row[3] else None,
            }
            for row in rows
        ]

        return {
            "success": True,
            "database": database,
            "schema": schema,
            "table": table,
            "objectType": object_type,
            "columns": columns,
            "columnCount": len(columns),
        }

    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "errorType": type(e).__name__,
        }

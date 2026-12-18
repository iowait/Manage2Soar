"""Helpers for tests that migrate the database back to an older state.

Migrating back to a migration only unapplies that migration's descendants.
A column added on a sibling branch (typically by an upstream sync, joined by a
merge migration) therefore stays in the table, while the historical model of
the older state doesn't know it. If that column is NOT NULL without a database
default, inserting through the historical model fails.
"""

from contextlib import contextmanager

from django.db import connection

# Temporary defaults by PostgreSQL data type.
_DEFAULTS = {
    "character varying": "''",
    "text": "''",
    "boolean": "false",
    "integer": "0",
    "bigint": "0",
    "smallint": "0",
    "numeric": "0",
    "double precision": "0",
    "jsonb": "'{}'::jsonb",
}


@contextmanager
def tolerate_newer_columns(*historical_models):
    """Give NOT NULL columns unknown to ``historical_models`` a temporary default.

    Only columns without a database default are touched, and every default
    set here is dropped again on exit.
    """
    changed = []
    with connection.cursor() as cursor:
        for model in historical_models:
            table = model._meta.db_table
            known = {field.column for field in model._meta.concrete_fields}
            cursor.execute(
                """
                SELECT column_name, data_type
                FROM information_schema.columns
                WHERE table_schema = current_schema()
                  AND table_name = %s
                  AND is_nullable = 'NO'
                  AND column_default IS NULL
                """,
                [table],
            )
            for column, data_type in cursor.fetchall():
                if column in known or data_type not in _DEFAULTS:
                    continue
                quoted_table = connection.ops.quote_name(table)
                quoted_column = connection.ops.quote_name(column)
                cursor.execute(
                    f"ALTER TABLE {quoted_table} ALTER COLUMN {quoted_column} "
                    f"SET DEFAULT {_DEFAULTS[data_type]}"
                )
                changed.append((quoted_table, quoted_column))
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            for quoted_table, quoted_column in changed:
                cursor.execute(
                    f"ALTER TABLE {quoted_table} ALTER COLUMN {quoted_column} "
                    "DROP DEFAULT"
                )

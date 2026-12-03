"""Helpers for tests that exercise frozen migration functions.

Migration 0062 dropped the office boolean columns from ``members_member``.
Some tests call an older migration's function with that migration's
historical app registry against the current schema; inserting a historical
``Member`` then needs those columns back for the duration of the test.
"""

from contextlib import contextmanager

from django.core.exceptions import FieldDoesNotExist
from django.db import connection

OFFICE_FLAG_FIELDS = (
    "director",
    "treasurer",
    "secretary",
    "webmaster",
    "member_manager",
    "rostermeister",
    "safety_officer",
    "stats_monger",
    # Duty checkboxes, dropped by migration 0068.
    "instructor",
    "towpilot",
    "duty_officer",
    "assistant_duty_officer",
)


def add_legacy_office_columns(historical_member_model):
    """Add the historical model's missing office columns; return those added.

    Inside a test transaction the rollback removes them again; otherwise pass
    the result to :func:`remove_legacy_office_columns`.
    """
    table = historical_member_model._meta.db_table
    with connection.cursor() as cursor:
        existing = {
            column.name
            for column in connection.introspection.get_table_description(cursor, table)
        }
    added = []
    with connection.schema_editor() as editor:
        for name in OFFICE_FLAG_FIELDS:
            try:
                field = historical_member_model._meta.get_field(name)
            except FieldDoesNotExist:
                continue
            if field.column not in existing:
                editor.add_field(historical_member_model, field)
                added.append(field)
    return added


def remove_legacy_office_columns(historical_member_model, added):
    if not added:
        return
    with connection.schema_editor() as editor:
        for field in added:
            editor.remove_field(historical_member_model, field)


@contextmanager
def legacy_office_columns(historical_member_model):
    """Temporarily add the historical model's office columns to the table."""
    added = add_legacy_office_columns(historical_member_model)
    try:
        yield
    finally:
        # Inside a test transaction the rollback removes the columns.
        if not connection.in_atomic_block:
            remove_legacy_office_columns(historical_member_model, added)

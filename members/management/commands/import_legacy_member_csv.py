"""Import a member CSV that uses the legacy role and office columns.

Older member CSVs had one yes/no column per duty role and office
(``instructor``, ``towpilot``, ``duty_officer``, ``assistant_duty_officer``,
``director``, ``member_manager``, ``rostermeister``, ``webmaster``,
``secretary``, ``treasurer``, ``stats_monger``, ``safety_officer``). The
current CSV has a ``roles`` and an ``offices`` column instead.

This command imports such a file with the legacy meaning kept: a yes adds
the role or office, a no removes it, and a blank cell leaves it unchanged.
Every other column is imported exactly as the admin import would.
"""

import csv

import tablib
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from import_export import widgets

from members.models import Member
from members.resources import MemberResource

LEGACY_ROLE_COLUMNS = (
    "instructor",
    "towpilot",
    "duty_officer",
    "assistant_duty_officer",
)
LEGACY_OFFICE_COLUMNS = (
    "director",
    "member_manager",
    "rostermeister",
    "webmaster",
    "secretary",
    "treasurer",
    "stats_monger",
    "safety_officer",
)
LEGACY_COLUMNS = LEGACY_ROLE_COLUMNS + LEGACY_OFFICE_COLUMNS


class _DryRun(Exception):
    """Raised to roll back a dry run."""


def legacy_changes(row):
    """Return ``({role: bool}, {office: bool})`` for a legacy row's cells."""
    boolean = widgets.BooleanWidget()
    roles, offices = {}, {}
    for column in LEGACY_COLUMNS:
        raw = row.get(column)
        if raw is None or not str(raw).strip():
            continue
        value = boolean.clean(str(raw).strip())
        if value is None:
            continue
        (roles if column in LEGACY_ROLE_COLUMNS else offices)[column] = bool(value)
    return roles, offices


class Command(BaseCommand):
    help = (
        "Import a member CSV that uses the legacy one-column-per-role and "
        "per-office layout."
    )

    def add_arguments(self, parser):
        parser.add_argument("path", help="Path to the legacy member CSV file.")
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Check the file and report, without saving anything.",
        )

    def handle(self, *args, path, dry_run=False, **options):
        try:
            with open(path, newline="", encoding="utf-8-sig") as handle:
                reader = csv.DictReader(handle)
                headers = reader.fieldnames or []
                rows = list(reader)
        except OSError as exc:
            raise CommandError(f"Cannot read {path}: {exc}") from exc

        legacy = [column for column in headers if column in LEGACY_COLUMNS]
        if not legacy:
            raise CommandError(
                "No legacy role or office columns found; import this file "
                "from the member admin instead."
            )
        if "roles" in headers or "offices" in headers:
            raise CommandError(
                "The file has both legacy columns and roles/offices columns."
            )

        kept = [column for column in headers if column not in LEGACY_COLUMNS]
        dataset = tablib.Dataset(headers=kept)
        for row in rows:
            dataset.append([row.get(column, "") for column in kept])

        try:
            with transaction.atomic():
                summary = self._import(dataset, rows)
                if dry_run:
                    raise _DryRun
        except _DryRun:
            pass

        prefix = "[DRY RUN] " if dry_run else ""
        self.stdout.write(
            self.style.SUCCESS(
                f"{prefix}Imported {summary['rows']} rows; "
                f"{summary['role_changes']} role and "
                f"{summary['office_changes']} office changes."
            )
        )

    def _import(self, dataset, rows):
        result = MemberResource().import_data(
            dataset, dry_run=False, raise_errors=False, use_transactions=False
        )
        if result.has_errors() or result.has_validation_errors():
            messages = [
                f"row {number}: {error.error}"
                for number, errors in result.row_errors()
                for error in errors
            ] + [
                f"row {invalid.number}: {invalid.error}"
                for invalid in result.invalid_rows
            ]
            raise CommandError("Import failed:\n" + "\n".join(messages))

        summary = {"rows": 0, "role_changes": 0, "office_changes": 0}
        for row, row_result in zip(rows, result.rows):
            summary["rows"] += 1
            if row_result.object_id is None:
                continue
            roles, offices = legacy_changes(row)
            if not roles and not offices:
                continue
            member = Member.objects.get(pk=row_result.object_id)
            for office, held in offices.items():
                if member.in_office(office) != held:
                    member.set_office(office, held)
                    summary["office_changes"] += 1
            for role_key, held in roles.items():
                if (role_key in member.held_role_keys()) != held:
                    member.set_role(role_key, held)
                    summary["role_changes"] += 1
        return summary

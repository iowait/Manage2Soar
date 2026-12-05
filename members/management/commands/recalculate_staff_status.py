"""Report, and optionally apply, admin (staff) access from the group table.

Admin access belongs to superusers and to members of groups whose settings
have "Admin access" ticked. This command lists who would gain or lose it so
the list can be checked first; ``--apply`` then writes the changes.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from members.staff_access import staff_access_changes, sync_staff_status


class Command(BaseCommand):
    help = (
        "Report members whose admin (staff) access does not match the "
        "'Admin access' setting of their groups; --apply fixes it."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Write the changes (default: report only).",
        )

    def _describe(self, member):
        groups = (
            ", ".join(sorted(member.groups.values_list("name", flat=True)))
            or "no groups"
        )
        name = member.get_full_name() or member.username
        return f"  {name} ({member.username}) - groups: {groups}"

    def handle(self, *args, **options):
        gaining, losing = staff_access_changes()
        gaining = list(gaining.order_by("last_name", "first_name", "username"))
        losing = list(losing.order_by("last_name", "first_name", "username"))

        self.stdout.write(f"Gaining admin access: {len(gaining)}")
        for member in gaining:
            self.stdout.write(self._describe(member))
        self.stdout.write(f"Losing admin access: {len(losing)}")
        for member in losing:
            self.stdout.write(self._describe(member))

        if not options["apply"]:
            self.stdout.write(
                "Report only; run again with --apply to make these changes."
            )
            return
        with transaction.atomic():
            gained, lost = sync_staff_status()
        self.stdout.write(
            self.style.SUCCESS(f"Applied: {len(gained)} gained, {len(lost)} lost.")
        )

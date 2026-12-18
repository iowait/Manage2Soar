"""siteconfig 0065 keeps any old announcement text before dropping it."""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from utils.migration_testing import tolerate_newer_columns

BEFORE = [
    ("siteconfig", "0064_remove_enable_dynamic_duty_roles"),
    ("duty_roster", "0020_roster_positions_use_roles"),
]
AFTER = [("siteconfig", "0065_remove_duty_roster_announcement")]


def _migrate(targets):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)
    return executor.loader.project_state(targets).apps


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("existing_message", ["", "<p>Keep me</p>"])
def test_old_announcement_moves_to_message_only_when_none_exists(existing_message):
    leaves = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        apps = _migrate(BEFORE)
        SiteConfiguration = apps.get_model("siteconfig", "SiteConfiguration")
        DutyRosterMessage = apps.get_model("duty_roster", "DutyRosterMessage")
        SiteConfiguration.objects.all().delete()
        DutyRosterMessage.objects.all().delete()
        with tolerate_newer_columns(SiteConfiguration):
            SiteConfiguration.objects.create(
                club_name="Test Club",
                domain_name="example.org",
                club_abbreviation="TC",
                duty_roster_announcement="Field closed Saturday.\nBring <water>.",
            )
        if existing_message:
            DutyRosterMessage.objects.create(pk=1, content=existing_message)

        apps = _migrate(AFTER)
        message = apps.get_model("duty_roster", "DutyRosterMessage").objects.get()
        if existing_message:
            assert message.content == existing_message
        else:
            assert "Field closed Saturday." in message.content
            assert "&lt;water&gt;" in message.content
            assert message.is_active
    finally:
        _migrate(leaves)

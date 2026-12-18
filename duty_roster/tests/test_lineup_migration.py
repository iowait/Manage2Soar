"""duty_roster 0021 copies the Schedule switches into roster positions."""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from utils.migration_testing import tolerate_newer_columns

BEFORE = [
    ("duty_roster", "0020_roster_positions_use_roles"),
    ("siteconfig", "0065_remove_duty_roster_announcement"),
]
AFTER = [("siteconfig", "0066_remove_schedule_switches")]


def _migrate(targets):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)
    return executor.loader.project_state(targets).apps


@pytest.mark.django_db(transaction=True)
def test_switches_become_scheduled_positions_with_todays_rules():
    leaves = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        apps = _migrate(BEFORE)
        SiteConfiguration = apps.get_model("siteconfig", "SiteConfiguration")
        DutyRoleDefinition = apps.get_model("duty_roster", "DutyRoleDefinition")
        SiteConfiguration.objects.all().delete()
        with tolerate_newer_columns(SiteConfiguration):
            config = SiteConfiguration.objects.create(
                club_name="Old Club",
                domain_name="old.example.org",
                club_abbreviation="OC",
                schedule_tow_pilots=True,
                schedule_duty_officers=True,
                towpilot_title="Tug Pilot",
            )
        assert not DutyRoleDefinition.objects.filter(site_configuration=config).exists()

        apps = _migrate(AFTER)
        DutyRoleDefinition = apps.get_model("duty_roster", "DutyRoleDefinition")
        positions = {
            p.key: p
            for p in DutyRoleDefinition.objects.filter(site_configuration_id=config.pk)
        }
        assert set(positions) == {
            "instructor",
            "towpilot",
            "duty_officer",
            "assistant_duty_officer",
            "commercial_pilot",
        }
        assert {k for k, p in positions.items() if p.is_scheduled} == {
            "towpilot",
            "duty_officer",
        }
        assert all(p.shown_as_hole and p.is_active for p in positions.values())
        assert {k for k, p in positions.items() if p.required_for_operations} == {
            "towpilot",
            "duty_officer",
        }
        assert positions["towpilot"].display_name == "Tug Pilot"
        assert positions["towpilot"].role_id is not None
    finally:
        _migrate(leaves)

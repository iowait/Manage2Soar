import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from duty_roster.models import DutyRoleDefinition
from duty_roster.utils.role_resolution import RoleResolutionService
from members.models import (
    ClubQualificationType,
    Member,
    MemberQualification,
    Role,
    RoleAssignment,
    RoleRatingRequirement,
)
from siteconfig.models import SiteConfiguration


@pytest.fixture
def site_config():
    return SiteConfiguration.objects.create(
        club_name="Test Club",
        domain_name="example.org",
        club_abbreviation="TC",
    )


@pytest.fixture
def full_member():
    return Member.objects.create_user(
        username="member1",
        email="member1@example.com",
        password="password",
        membership_status="Full Member",
        instructor=True,
        towpilot=True,
        duty_officer=True,
        assistant_duty_officer=True,
        glider_rating="commercial",
    )


@pytest.mark.django_db
def test_get_enabled_roles_returns_empty_when_all_legacy_schedule_flags_disabled(
    site_config,
):
    site_config.schedule_instructors = False
    site_config.schedule_tow_pilots = False
    site_config.schedule_duty_officers = False
    site_config.schedule_assistant_duty_officers = False
    site_config.schedule_commercial_pilots = False
    site_config.save()

    service = RoleResolutionService(site_configuration=site_config)

    assert service.get_enabled_roles() == []


@pytest.mark.django_db
def test_dynamic_role_labels_use_site_terminology_for_legacy_mapping(site_config):
    site_config.enable_dynamic_duty_roles = True
    site_config.towpilot_title = "Tug Driver"
    site_config.save()

    DutyRoleDefinition.objects.create(
        site_configuration=site_config,
        key="am_tow",
        display_name="AM Tow",
        is_active=True,
        sort_order=1,
        legacy_role_key="towpilot",
        shift_code="am",
    )

    service = RoleResolutionService(site_configuration=site_config)

    assert service.get_role_label("am_tow") == "Tug Driver"


@pytest.mark.django_db
def test_get_role_label_ignores_inactive_dynamic_role(site_config):
    site_config.enable_dynamic_duty_roles = True
    site_config.save()

    DutyRoleDefinition.objects.create(
        site_configuration=site_config,
        key="inactive_role",
        display_name="Inactive Dynamic Label",
        is_active=False,
        sort_order=99,
    )

    service = RoleResolutionService(site_configuration=site_config)

    assert service.get_role_label("inactive_role") == "Inactive Role"


def _position(site_config, key, role=None, **extra):
    site_config.enable_dynamic_duty_roles = True
    site_config.save()
    return DutyRoleDefinition.objects.create(
        site_configuration=site_config,
        key=key,
        display_name=key.replace("_", " ").title(),
        is_active=True,
        sort_order=1,
        role=role,
        **extra,
    )


@pytest.mark.django_db
def test_position_is_filled_from_its_roles_eligible_holders(site_config, full_member):
    check_pilot = Role.objects.create(key="check_pilot", name="Check Pilot")
    briefing = ClubQualificationType.objects.create(
        code="CHECK-PM", name="Check pilot (PM)"
    )
    RoleRatingRequirement.objects.create(role=check_pilot, rating=briefing)
    _position(site_config, "pm_check_pilot", role=check_pilot, shift_code="pm")
    service = RoleResolutionService(site_configuration=site_config)

    # Not on the role's list yet.
    assert service.is_member_eligible(full_member, "pm_check_pilot") is False

    RoleAssignment.objects.create(member=full_member, role=check_pilot)
    # On the list, but the required qualification is missing.
    assert service.is_member_eligible(full_member, "pm_check_pilot") is False

    MemberQualification.objects.create(member=full_member, qualification=briefing)
    assert service.is_member_eligible(full_member, "pm_check_pilot") is True


@pytest.mark.django_db
def test_position_linked_to_builtin_role(site_config, full_member):
    _position(site_config, "am_instructor", role=Role.objects.get(key="instructor"))
    service = RoleResolutionService(site_configuration=site_config)

    assert service.is_member_eligible(full_member, "am_instructor") is True

    full_member.instructor = False
    full_member.save(update_fields=["instructor"])

    assert service.is_member_eligible(full_member, "am_instructor") is False


@pytest.mark.django_db
def test_position_with_inactive_role_has_nobody(site_config, full_member):
    role = Role.objects.create(key="retired_role", name="Retired", is_active=False)
    RoleAssignment.objects.create(member=full_member, role=role)
    _position(site_config, "retired_position", role=role)
    service = RoleResolutionService(site_configuration=site_config)

    assert service.get_eligible_member_ids("retired_position") == set()


@pytest.mark.django_db
def test_unlinked_position_falls_back_to_legacy_key(site_config, full_member):
    _position(site_config, "am_tow", legacy_role_key="towpilot")
    service = RoleResolutionService(site_configuration=site_config)

    assert service.is_member_eligible(full_member, "am_tow") is True


@pytest.mark.django_db(transaction=True)
def test_migration_links_positions_and_turns_rules_into_roles():
    executor = MigrationExecutor(connection)
    leaf_targets = executor.loader.graph.leaf_nodes()
    before = [
        ("duty_roster", "0019_duty_swap_visibility_permission"),
        ("members", "0071_role_requests"),
        ("instructors", "0012_move_qualifications_to_members"),
    ]
    try:
        executor.migrate(before)
        apps = executor.loader.project_state(before).apps
        Config = apps.get_model("siteconfig", "SiteConfiguration")
        Position = apps.get_model("duty_roster", "DutyRoleDefinition")
        Requirement = apps.get_model("duty_roster", "DutyQualificationRequirement")
        DutyQual = apps.get_model("duty_roster", "MemberDutyQualification")
        OldMember = apps.get_model("members", "Member")
        OldRole = apps.get_model("members", "Role")
        OldAssignment = apps.get_model("members", "RoleAssignment")

        config = Config.objects.create(
            club_name="C", domain_name="c.example", club_abbreviation="C"
        )
        qualified = OldMember.objects.create(username="qualified")
        unqualified = OldMember.objects.create(username="unqualified")
        # Earlier transactional tests may have flushed the seeded roles.
        towpilot, _ = OldRole.objects.get_or_create(
            key="towpilot", defaults={"name": "Tow Pilot"}
        )
        for member in (qualified, unqualified):
            OldAssignment.objects.create(member_id=member.pk, role_id=towpilot.pk)
        DutyQual.objects.create(member_id=qualified.pk, qualification_code="night")

        plain = Position.objects.create(
            site_configuration=config, key="am_tow", display_name="AM Tow"
        )
        Requirement.objects.create(
            role_definition=plain,
            requirement_type="legacy_role_flag",
            requirement_value="towpilot",
        )
        special = Position.objects.create(
            site_configuration=config, key="night_tow", display_name="Night Tow"
        )
        Requirement.objects.create(
            role_definition=special,
            requirement_type="legacy_role_flag",
            requirement_value="towpilot",
        )
        Requirement.objects.create(
            role_definition=special,
            requirement_type="member_duty_qualification",
            requirement_value="night",
        )

        MigrationExecutor(connection).migrate(leaf_targets)

        plain = DutyRoleDefinition.objects.get(key="am_tow")
        assert plain.role.key == "towpilot"
        special = DutyRoleDefinition.objects.get(key="night_tow")
        assert special.role.key == "night_tow"
        assert special.role.name == "Night Tow"
        assert not special.role.show_badge
        assert list(
            special.role.rating_requirements.values_list("rating__code", flat=True)
        ) == ["night"]
        assert list(
            special.role.holdings.values_list("member__username", flat=True)
        ) == ["qualified"]
    finally:
        MigrationExecutor(connection).migrate(leaf_targets)

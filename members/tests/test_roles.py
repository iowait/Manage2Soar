"""The role system: holders, eligibility, permissions and migration."""

from datetime import timedelta

import pytest
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from members.models import (
    ClubQualificationType,
    Member,
    MemberQualification,
    Role,
    RoleAssignment,
    RoleAssignmentEvent,
    RoleRatingRequirement,
)
from members.roles import (
    assign_role,
    has_role,
    missing_ratings,
    remove_role,
    role_q,
)
from members.tests.legacy_schema import legacy_office_columns
from siteconfig.models import MailingList


@pytest.fixture
def pilot(db):
    return Member.objects.create_user(
        username="pilot",
        email="pilot@example.com",
        password="pw",
        membership_status="Full Member",
    )


@pytest.fixture
def cfig(db):
    return ClubQualificationType.objects.create(code="CFI-G", name="CFI Glider")


def builtin(key):
    return Role.objects.get(key=key)


@pytest.mark.django_db
def test_builtin_roles_exist_without_requirements_or_self_assign():
    keys = set(Role.objects.values_list("key", flat=True))
    assert {
        "instructor",
        "towpilot",
        "duty_officer",
        "assistant_duty_officer",
        "commercial_pilot",
    } <= keys
    assert not Role.objects.filter(join_policy=Role.JOIN_OPEN).exists()
    assert not RoleRatingRequirement.objects.exists()


@pytest.mark.django_db
def test_assign_and_remove_role_with_history(pilot):
    towpilot = builtin("towpilot")
    assert assign_role(pilot, towpilot, actor=pilot) is True
    assert assign_role(pilot, towpilot) is False
    assert pilot.has_role("towpilot") is True
    assert Member.objects.filter(role_q("towpilot"), pk=pilot.pk).exists()

    assert remove_role(pilot, towpilot) is True
    assert Member.objects.get(pk=pilot.pk).has_role("towpilot") is False
    actions = list(
        RoleAssignmentEvent.objects.filter(member=pilot).values_list(
            "action", flat=True
        )
    )
    assert actions == ["assigned", "removed"]


@pytest.mark.django_db
def test_lapsed_required_rating_makes_holder_not_eligible(pilot, cfig):
    instructor = builtin("instructor")
    RoleRatingRequirement.objects.create(role=instructor, rating=cfig)
    assign_role(pilot, instructor)

    pilot = Member.objects.get(pk=pilot.pk)
    assert pilot.has_role("instructor") is False
    assert [r.code for r in missing_ratings(pilot, "instructor")] == ["CFI-G"]
    assert RoleAssignment.objects.filter(member=pilot, role=instructor).exists()

    rating = MemberQualification.objects.create(
        member=pilot,
        qualification=cfig,
        expiration_date=timezone.localdate() + timedelta(days=1),
    )
    pilot = Member.objects.get(pk=pilot.pk)
    assert pilot.has_role("instructor") is True
    assert Member.objects.filter(role_q("instructor"), pk=pilot.pk).exists()
    tomorrow_plus = timezone.localdate() + timedelta(days=2)
    assert not has_role(pilot, "instructor", on_date=tomorrow_plus)

    rating.expiration_date = timezone.localdate() - timedelta(days=1)
    rating.save()
    pilot = Member.objects.get(pk=pilot.pk)
    assert pilot.has_role("instructor") is False
    assert not Member.objects.filter(role_q("instructor"), pk=pilot.pk).exists()


@pytest.mark.django_db
def test_role_permissions_apply_only_while_eligible(pilot, cfig):
    instructor = builtin("instructor")
    assign_role(pilot, instructor)
    pilot = Member.objects.get(pk=pilot.pk)
    assert pilot.has_perm("instructors.can_record_instruction")

    RoleRatingRequirement.objects.create(role=instructor, rating=cfig)
    pilot = Member.objects.get(pk=pilot.pk)
    assert not pilot.has_perm("instructors.can_record_instruction")


@pytest.mark.django_db
def test_role_cannot_carry_unapproved_permissions(db):
    role = Role.objects.create(key="fuel_desk", name="Fuel desk")
    with pytest.raises(ValidationError), transaction.atomic():
        role.permissions.add(Permission.objects.get(codename="delete_member"))


@pytest.mark.django_db
def test_assigning_instructor_grants_neither_admin_access_nor_instructor_admins(pilot):
    # Admin access comes only from groups with "Admin access" ticked.
    assign_role(pilot, builtin("instructor"))
    pilot.refresh_from_db()
    assert not pilot.is_staff
    assert not pilot.groups.filter(name="Instructor Admins").exists()


@pytest.mark.django_db
def test_commercial_ride_requires_commercial_pilot_role(pilot):
    from duty_roster.utils.roles import member_is_commercial_pilot

    pilot.glider_rating = "commercial"
    pilot.save()
    assert member_is_commercial_pilot(Member.objects.get(pk=pilot.pk)) is False
    assign_role(pilot, builtin("commercial_pilot"))
    assert member_is_commercial_pilot(Member.objects.get(pk=pilot.pk)) is True


@pytest.mark.django_db
def test_role_mailing_lists(pilot):
    assign_role(pilot, builtin("duty_officer"))
    for criteria in (["duty_officer"], ["memberrole:duty_officer"]):
        mailing_list = MailingList(name="do-list", criteria=criteria)
        mailing_list.full_clean()
        assert mailing_list.get_subscriber_emails() == ["pilot@example.com"]

    role = builtin("towpilot")
    role.has_mailing_list = True
    role.mailing_list_name = "towpilots"
    role.save()
    assert MailingList.objects.get(managed_by="memberrole:towpilot").name == (
        "towpilots"
    )


@pytest.mark.django_db(transaction=True)
def test_checkboxes_become_role_lists_and_instructor_admins_empties():
    executor = MigrationExecutor(connection)
    leaf_targets = executor.loader.graph.leaf_nodes()
    before = [
        ("members", "0066_roles"),
        ("instructors", "0010_seed_system_and_duty_ratings"),
    ]
    try:
        executor.migrate(before)
        apps = executor.loader.project_state(before).apps
        OldMember = apps.get_model("members", "Member")
        OldGroup = apps.get_model("auth", "Group")
        OldAssignment = apps.get_model("members", "MemberRoleAssignment")
        with legacy_office_columns(OldMember):
            member = OldMember.objects.create(
                username="old-instructor", instructor=True, towpilot=True
            )
        admins, _ = OldGroup.objects.get_or_create(name="Instructor Admins")
        OldAssignment.objects.create(
            member_id=member.pk,
            group_id=admins.pk,
            source="legacy",
            source_key="instructor",
        )
        member.groups.add(admins)

        MigrationExecutor(connection).migrate(leaf_targets)

        migrated = Member.objects.get(pk=member.pk)
        assert set(
            RoleAssignment.objects.filter(member=migrated).values_list(
                "role__key", flat=True
            )
        ) == {"instructor", "towpilot"}
        assert migrated.has_role("instructor") and migrated.has_role("towpilot")
        assert not migrated.has_role("commercial_pilot")
        group = Group.objects.get(name="Instructor Admins")
        assert not group.user_set.exists()
        assert not group.permissions.exclude(
            content_type__app_label="knowledgetest"
        ).exists()
    finally:
        MigrationExecutor(connection).migrate(leaf_targets)

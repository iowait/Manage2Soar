"""Admin (staff) access follows the "Admin access" setting of groups."""

from io import StringIO

import pytest
from django.contrib.auth.models import Group
from django.core.management import call_command

from members.models import Member, RoleMetadata
from members.office_roles import ensure_office_group
from members.role_definitions import DEFAULT_ADMIN_ACCESS_ROLE_KEYS


def _member(username, **extra):
    return Member.objects.create_user(username=username, password="pw", **extra)


def _settings(group_name, *, admin_access, key=None):
    group, _ = Group.objects.get_or_create(name=group_name)
    settings, _ = RoleMetadata.objects.update_or_create(
        group=group,
        defaults={
            "key": key or group_name.lower().replace(" ", "_"),
            "display_name": group_name,
            "kind": RoleMetadata.KIND_OFFICE,
            "admin_access": admin_access,
        },
    )
    return group, settings


@pytest.mark.django_db
def test_builtin_groups_start_with_the_default_admin_access():
    for flag, expected in (("webmaster", True), ("director", False)):
        group = ensure_office_group(flag)
        assert group.role_metadata.admin_access is expected
    assert "instructor_admins" in DEFAULT_ADMIN_ACCESS_ROLE_KEYS


@pytest.mark.django_db
def test_joining_and_leaving_an_admin_access_group_sets_staff():
    group, _ = _settings("Gate Keepers", admin_access=True)
    member = _member("gk")
    assert not member.is_staff

    member.groups.add(group)
    member.refresh_from_db()
    assert member.is_staff

    member.groups.remove(group)
    member.refresh_from_db()
    assert not member.is_staff


@pytest.mark.django_db
def test_adding_from_the_group_side_also_sets_staff():
    group, _ = _settings("Gate Keepers", admin_access=True)
    member = _member("gk")
    group.user_set.add(member)
    member.refresh_from_db()
    assert member.is_staff
    group.user_set.clear()
    member.refresh_from_db()
    assert not member.is_staff


@pytest.mark.django_db
def test_ticking_and_unticking_admin_access_updates_existing_members():
    group, settings = _settings("Board", admin_access=False)
    member = _member("board")
    member.groups.add(group)
    member.refresh_from_db()
    assert not member.is_staff

    settings.admin_access = True
    settings.save()
    member.refresh_from_db()
    assert member.is_staff

    settings.admin_access = False
    settings.save()
    member.refresh_from_db()
    assert not member.is_staff


@pytest.mark.django_db
def test_superuser_keeps_admin_access_without_groups():
    admin = Member.objects.create_superuser(username="root", password="pw")
    group, _ = _settings("Gate Keepers", admin_access=True)
    admin.groups.add(group)
    admin.groups.remove(group)
    admin.refresh_from_db()
    assert admin.is_staff


@pytest.mark.django_db
def test_recalculate_command_reports_then_applies():
    group, _ = _settings("Gate Keepers", admin_access=True)
    stale = _member("stale", is_staff=True)
    missing = _member("missing")
    # Put "missing" in the group without signals running, as old data would be.
    Member.groups.through.objects.create(member_id=missing.pk, group_id=group.pk)

    out = StringIO()
    call_command("recalculate_staff_status", stdout=out)
    report = out.getvalue()
    assert "Gaining admin access: 1" in report and "(missing)" in report
    assert "Losing admin access: 1" in report and "(stale)" in report
    assert Member.objects.get(pk=stale.pk).is_staff  # report only

    call_command("recalculate_staff_status", "--apply", stdout=StringIO())
    assert not Member.objects.get(pk=stale.pk).is_staff
    assert Member.objects.get(pk=missing.pk).is_staff

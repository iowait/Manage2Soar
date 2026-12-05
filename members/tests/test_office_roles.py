"""Offices are office Group membership, read with in_office()."""

import pytest
from django.contrib.auth.models import Group

from members.models import Member, MemberRoleAssignment, RoleMetadata
from members.office_roles import ensure_office_group, office_q
from members.templatetags.member_extras import render_duties


@pytest.fixture
def member(db):
    return Member.objects.create_user(
        username="office-holder", membership_status="Full Member"
    )


@pytest.mark.django_db
def test_setting_flag_joins_office_group_and_clearing_leaves_it(member):
    member.set_office("director", True)
    member.save()

    directors = Group.objects.get(role_metadata__key="directors")
    assert member.groups.filter(pk=directors.pk).exists()
    assert Member.objects.get(pk=member.pk).in_office("director") is True
    assert MemberRoleAssignment.objects.filter(
        member=member, group=directors, source="manual"
    ).exists()

    member.set_office("director", False)
    member.save()

    assert not member.groups.filter(pk=directors.pk).exists()
    assert Member.objects.get(pk=member.pk).in_office("director") is False


@pytest.mark.django_db
def test_adding_member_to_office_group_sets_flag(member):
    treasurer = Group.objects.get(role_metadata__key="treasurer")
    member.groups.add(treasurer)

    assert member.in_office("treasurer") is True
    assert Member.objects.filter(office_q("treasurer"), pk=member.pk).exists()


@pytest.mark.django_db
def test_staff_office_group_grants_admin_access(member):
    assert member.is_staff is False
    member.groups.add(Group.objects.get(role_metadata__key="webmasters"))

    member.refresh_from_db()
    assert member.is_staff is True


@pytest.mark.django_db
def test_set_office_applies_membership_immediately(member):
    member.set_office("rostermeister", True)

    assert Member.objects.get(pk=member.pk).in_office("rostermeister") is True


@pytest.mark.django_db
def test_any_group_with_badge_shows_on_member(member):
    campers = Group.objects.create(name="Campers")
    RoleMetadata.objects.create(
        group=campers,
        key="campers",
        display_name="Campers",
        show_badge=True,
        badge_label="Camper",
        badge_icon="bi-tree",
        badge_class="bg-success",
    )
    member.groups.add(campers)

    rendered = str(render_duties(member))

    assert "Camper" in rendered
    assert "bi-tree" in rendered


@pytest.mark.django_db
def test_office_badge_hidden_when_group_badge_is_off(member):
    member.set_office("rostermeister", True)
    member.save()

    assert "Rostermeister" not in str(render_duties(member))


@pytest.mark.django_db
def test_missing_office_group_is_recreated_with_default_settings():
    Group.objects.filter(role_metadata__key="stats_mongers").delete()

    group = ensure_office_group("stats_monger")

    assert group.name == "Stats Mongers"
    assert group.role_metadata.kind == RoleMetadata.KIND_OFFICE
    assert group.role_metadata.is_builtin is True


@pytest.mark.django_db
def test_reverse_group_add_grants_staff(member):
    Group.objects.get(role_metadata__key="treasurer").user_set.add(member)

    member.refresh_from_db()
    assert member.is_staff is True


@pytest.mark.django_db
def test_import_blank_offices_cell_leaves_offices_unchanged(member):
    import tablib

    from members.resources import MemberResource

    member.set_office("director", True)
    dataset = tablib.Dataset(headers=["id", "username", "offices"])
    dataset.append([member.pk, member.username, ""])

    result = MemberResource().import_data(dataset, dry_run=False)

    assert not result.has_errors()
    assert Member.objects.get(pk=member.pk).in_office("director") is True


@pytest.mark.django_db
def test_import_offices_and_roles_columns_set_exact_lists(member):
    import tablib

    from members.resources import MemberResource

    member.set_office("director", True)
    member.set_role("towpilot", True)
    dataset = tablib.Dataset(headers=["id", "username", "roles", "offices"])
    dataset.append([member.pk, member.username, "instructor", "treasurer"])

    result = MemberResource().import_data(dataset, dry_run=False)

    assert not result.has_errors()
    stored = Member.objects.get(pk=member.pk)
    assert stored.in_office("treasurer") and not stored.in_office("director")
    assert stored.held_role_keys() == {"instructor"}


@pytest.mark.django_db
def test_import_none_clears_and_unknown_keys_are_errors(member):
    import tablib

    from members.resources import MemberResource

    member.set_office("director", True)
    dataset = tablib.Dataset(headers=["id", "username", "offices"])
    dataset.append([member.pk, member.username, "none"])
    assert not MemberResource().import_data(dataset, dry_run=False).has_errors()
    assert Member.objects.get(pk=member.pk).in_office("director") is False

    bad = tablib.Dataset(headers=["id", "username", "roles"])
    bad.append([member.pk, member.username, "wizard"])
    result = MemberResource().import_data(bad, dry_run=False)
    assert result.has_errors() or result.has_validation_errors()


@pytest.mark.django_db
def test_export_lists_roles_and_offices(member):
    from members.resources import MemberResource

    member.set_office("treasurer", True)
    member.set_office("director", True)
    member.set_role("towpilot", True)
    member.set_role("instructor", True)

    exported = MemberResource().export(Member.objects.filter(pk=member.pk)).dict[0]

    assert exported["roles"] == "instructor;towpilot"
    assert exported["offices"] == "director;treasurer"


def test_safe_import_resource_has_no_roles_or_offices_fields():
    from members.resources import SafeMemberImportResource

    assert not {"roles", "offices"} & set(SafeMemberImportResource().fields)

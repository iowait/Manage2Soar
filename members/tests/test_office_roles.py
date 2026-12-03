"""Office flags are read/write views of office Group membership."""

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
    member.director = True
    member.save()

    directors = Group.objects.get(role_metadata__key="directors")
    assert member.groups.filter(pk=directors.pk).exists()
    assert Member.objects.get(pk=member.pk).director is True
    assert MemberRoleAssignment.objects.filter(
        member=member, group=directors, source="manual"
    ).exists()

    member.director = False
    member.save()

    assert not member.groups.filter(pk=directors.pk).exists()
    assert Member.objects.get(pk=member.pk).director is False


@pytest.mark.django_db
def test_adding_member_to_office_group_sets_flag(member):
    treasurer = Group.objects.get(role_metadata__key="treasurer")
    member.groups.add(treasurer)

    assert member.treasurer is True
    assert Member.objects.filter(office_q("treasurer"), pk=member.pk).exists()


@pytest.mark.django_db
def test_staff_office_group_grants_admin_access(member):
    assert member.is_staff is False
    member.groups.add(Group.objects.get(role_metadata__key="webmasters"))

    member.refresh_from_db()
    assert member.is_staff is True


@pytest.mark.django_db
def test_update_fields_with_office_flag_applies_membership(member):
    member.rostermeister = True
    member.save(update_fields=["rostermeister"])

    assert Member.objects.get(pk=member.pk).rostermeister is True


@pytest.mark.django_db
def test_unsaved_member_accepts_office_kwargs_without_queries():
    preview = Member(username="preview", secretary=True)

    assert preview.secretary is True
    assert preview.director is False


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
    member.rostermeister = True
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
def test_failed_office_write_rolls_back_member_save(member, monkeypatch):
    import members.office_roles as office_roles

    def boom(*args, **kwargs):
        raise RuntimeError("office write failed")

    monkeypatch.setattr(office_roles, "apply_office_flags", boom)
    member.first_name = "Changed"
    member.webmaster = True
    with pytest.raises(RuntimeError):
        member.save()

    stored = Member.objects.get(pk=member.pk)
    assert stored.first_name != "Changed"
    assert stored.is_staff is False


@pytest.mark.django_db
def test_reverse_group_add_grants_staff(member):
    Group.objects.get(role_metadata__key="treasurer").user_set.add(member)

    member.refresh_from_db()
    assert member.is_staff is True


@pytest.mark.django_db
def test_import_blank_office_cell_leaves_office_unchanged(member):
    import tablib

    from members.resources import MemberResource

    member.director = True
    member.save()
    dataset = tablib.Dataset(headers=["id", "username", "director"])
    dataset.append([member.pk, member.username, ""])

    result = MemberResource().import_data(dataset, dry_run=False)

    assert not result.has_errors()
    assert Member.objects.get(pk=member.pk).director is True


def test_safe_import_resource_has_no_office_fields():
    from members.resources import SafeMemberImportResource
    from members.role_definitions import OFFICE_FLAGS

    assert not set(OFFICE_FLAGS) & set(SafeMemberImportResource().fields)

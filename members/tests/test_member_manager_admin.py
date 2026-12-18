"""Issue 1211: member administration authority is scoped to club responsibilities.

Adapted from the parent project to this fork, where offices are groups and duty
roles are role holdings: member managers may change membership status, but not
account fields, offices, groups or duty roles; protected accounts and identity
fields stay out of their reach.
"""

import pytest
from django.contrib import admin
from django.contrib.auth.models import Group, Permission
from django.test import RequestFactory
from django.urls import reverse
from tablib import Dataset

from members.admin import MemberAdmin
from members.models import Member, MemberRoleAssignmentEvent, Role, RoleMetadata
from members.resources import SafeMemberImportResource
from members.utils.membership import clear_active_membership_statuses_cache
from siteconfig.models import MembershipStatus, MembershipStatusRoleMapping

pytestmark = pytest.mark.django_db


@pytest.fixture
def manager():
    for name, active in (("Full Member", True), ("Inactive", False)):
        MembershipStatus.objects.get_or_create(
            name=name, defaults={"is_active": active}
        )
    clear_active_membership_statuses_cache()
    user = Member.objects.create_user(
        username="manager1211",
        membership_status="Full Member",
        offices=["member_manager"],
    )
    user.user_permissions.add(
        Permission.objects.get(
            content_type__app_label="members", codename="change_member"
        )
    )
    return user


@pytest.fixture
def target(manager):
    return Member.objects.create_user(
        username="ordinary1211", membership_status="Full Member"
    )


def make_webmaster(member):
    member.set_initial_roles(offices=["webmaster"])
    member.clear_office_cache()


def is_webmaster(member):
    return member.groups.filter(name="Webmasters").exists()


def edit(manager, target, **fields):
    request = RequestFactory().post("/admin/")
    request.user = manager
    model_admin = MemberAdmin(Member, admin.site)
    form_class = model_admin.get_form(request, target, change=True)
    data = {
        "username": target.username,
        "membership_status": target.membership_status,
        "date_joined_0": target.date_joined.strftime("%Y-%m-%d"),
        "date_joined_1": target.date_joined.strftime("%H:%M:%S"),
        "glider_rating": target.glider_rating,
        "contact_visibility_email": "inherit",
        "contact_visibility_phone": "inherit",
        "contact_visibility_address": "inherit",
        **fields,
    }
    form = form_class(data=data, instance=target)
    assert form.is_valid(), form.errors
    model_admin.save_model(request, form.save(commit=False), form, True)
    model_admin.save_related(request, form, [], True)


def test_manager_cannot_change_offices_or_roles_from_the_form(manager, target):
    directors = Group.objects.get(name="Directors")
    instructor = Role.objects.get(key="instructor")
    edit(manager, target, groups=[str(directors.pk)], duty_roles=[str(instructor.pk)])
    target.refresh_from_db()
    assert not target.groups.exists()
    assert not target.role_holdings.exists()


def test_forged_platform_fields(manager, target):
    webmasters = Group.objects.get(name="Webmasters")
    edit(
        manager,
        target,
        is_staff="on",
        is_superuser="on",
        groups=[str(webmasters.pk)],
        user_permissions=["1"],
        first_name="Updated",
    )
    target.refresh_from_db()
    assert target.first_name == "Updated"
    assert not (is_webmaster(target) or target.is_staff or target.is_superuser)
    assert not target.groups.exists() and not target.user_permissions.exists()


def test_protected_identity_and_reactivation(manager, target):
    make_webmaster(target)
    target.membership_status = "Inactive"
    target.save()
    edit(
        manager,
        target,
        username="other",
        email="other@example.org",
        membership_status="Full Member",
        is_active="on",
    )
    dataset = Dataset(headers=["id", "username", "email"])
    dataset.append((str(target.pk), target.username, "changed@example.org"))
    result = SafeMemberImportResource().import_data(dataset, user=manager)
    assert result.has_validation_errors()
    target.refresh_from_db()
    assert not target.is_active and is_webmaster(target)
    assert target.username == "ordinary1211" and not target.email


def test_list_group_member_stays_editable(client, manager, target):
    # List groups hold no permissions in this fork, so belonging to one does
    # not protect an account from its member managers.
    mowing = Group.objects.create(name="Mowing Group 1211")
    target.groups.add(mowing)
    client.force_login(manager)
    assert change_status(client, target, "Inactive").status_code == 302
    target.refresh_from_db()
    assert target.membership_status == "Inactive" and not target.is_active


def change_status(client, target, status):
    return client.post(
        reverse("admin:members_member_changelist"),
        {
            "_save": "Save",
            "form-TOTAL_FORMS": "1",
            "form-INITIAL_FORMS": "1",
            "form-0-id": str(target.pk),
            "form-0-membership_status": status,
        },
    )


def test_status_transitions_and_self_protection(client, manager, target):
    client.force_login(manager)
    for status, active in (("Inactive", False), ("Full Member", True)):
        response = change_status(client, target, status)
        assert response.status_code == 302
        target.refresh_from_db()
        assert target.is_active is active and target.membership_status == status
    change_status(client, manager, "Inactive")
    manager.refresh_from_db()
    assert manager.is_active


def test_block_status_mapping_and_suspension(client, manager, target):
    client.force_login(manager)
    status = MembershipStatus.objects.create(name="Restricted status", is_active=True)
    group = Group.objects.get(name="Webmasters")
    MembershipStatusRoleMapping.objects.create(membership_status=status, role=group)
    assert change_status(client, target, status.name).status_code == 200
    target.refresh_from_db()
    assert target.membership_status == "Full Member"
    target.is_active = False
    target.save()
    change_status(client, target, "Inactive")
    target.refresh_from_db()
    assert target.membership_status == "Full Member" and not target.is_active


def test_bulk_rejects_entire_selection(client, manager, target):
    client.force_login(manager)
    url = reverse("admin:members_member_changelist")
    for selected, active in (([manager.pk, target.pk], True), ([target.pk], False)):
        response = client.post(
            url, {"action": "mark_inactive", "_selected_action": selected}
        )
        assert response.status_code == 302
        target.refresh_from_db()
        assert target.is_active is active


def test_no_restoring_account_snapshots(manager, target):
    from django.core.exceptions import PermissionDenied

    request = RequestFactory().post("/admin/")
    request.user = manager
    model_admin = MemberAdmin(Member, admin.site)
    with pytest.raises(PermissionDenied):
        model_admin.revision_view(request, str(target.pk), "1")
    with pytest.raises(PermissionDenied):
        model_admin.recover_view(request, "1")


def test_status_role_audit_and_independent_grant(
    client, manager, target, django_capture_on_commit_callbacks
):
    from members.models import MemberRoleAssignment
    from members.services.role_assignments import set_manual_role

    group = Group.objects.get(name="Secretary")
    status = MembershipStatus.objects.create(name="Club Secretary", is_active=True)
    MembershipStatusRoleMapping.objects.create(membership_status=status, role=group)
    admin_user = Member.objects.create_user(username="admin1211", is_superuser=True)
    set_manual_role(target, group, enabled=True, actor=admin_user)
    client.force_login(manager)
    for name in (status.name, "Full Member"):
        with django_capture_on_commit_callbacks(execute=True):
            assert change_status(client, target, name).status_code == 302
    events = MemberRoleAssignmentEvent.objects.filter(
        member=target, source="status", group=group
    )
    assert list(events.values_list("actor_id", flat=True)) == [manager.pk, manager.pk]
    assert target.groups.filter(pk=group.pk).exists()
    assert list(
        MemberRoleAssignment.objects.filter(member=target, group=group).values_list(
            "source", flat=True
        )
    ) == ["manual"]


def test_manager_cannot_change_own_account(manager):
    stats = Group.objects.get(name="Stats Mongers")
    instructor = Role.objects.get(key="instructor")
    edit(
        manager,
        manager,
        membership_status="Inactive",
        groups=[str(stats.pk)],
        duty_roles=[str(instructor.pk)],
    )
    manager.refresh_from_db()
    manager.clear_office_cache()
    assert manager.in_office("member_manager")
    assert not manager.in_office("stats_monger")
    assert not manager.role_holdings.exists()
    assert manager.membership_status == "Full Member" and manager.is_active


def test_group_authority_and_generic_editor(manager, target):
    member_managers = Group.objects.get(name="Member Managers")
    manager.groups.remove(member_managers)
    edit(manager, target, membership_status="Inactive")
    target.refresh_from_db()
    assert target.is_active and target.membership_status == "Full Member"
    manager.groups.add(member_managers)
    edit(manager, target, membership_status="Inactive")
    target.refresh_from_db()
    assert not target.is_active and target.membership_status == "Inactive"


def test_disabled_staff_cannot_be_reactivated(manager, target):
    target.is_staff = True
    target.membership_status = "Inactive"
    target.save()
    edit(manager, target, membership_status="Full Member")
    target.refresh_from_db()
    assert not target.is_active and target.membership_status == "Inactive"


def test_bulk_superuser_deactivation_disables_login(client, manager, target):
    manager.is_superuser = True
    manager.save()
    target.is_superuser = True
    target.save()
    client.force_login(manager)
    response = client.post(
        reverse("admin:members_member_changelist"),
        {"action": "mark_inactive", "_selected_action": [target.pk]},
    )
    assert response.status_code == 302
    target.refresh_from_db()
    assert not target.is_active and target.membership_status == "Inactive"


def test_profile_csv_preserves_protected_alias(manager, target):
    make_webmaster(target)
    target.legacy_username = "historical"
    target.SSA_member_number = "121132"
    target.save()
    dataset = Dataset(headers=["id", "username", "first_name"])
    dataset.append((str(target.pk), target.username, "Updated"))
    result = SafeMemberImportResource().import_data(dataset, user=manager)
    assert not result.has_errors() and not result.has_validation_errors()
    target.refresh_from_db()
    assert target.first_name == "Updated"
    assert target.legacy_username == "historical"
    assert target.SSA_member_number == "121132"

    dataset = Dataset(headers=["id", "legacy_username"])
    dataset.append((str(target.pk), ""))
    result = SafeMemberImportResource().import_data(dataset, user=manager)
    assert result.has_validation_errors()
    target.refresh_from_db()
    assert target.legacy_username == "historical"


def test_superuser_changelist_status_grant_is_not_manual(client, manager, target):
    from members.models import MemberRoleAssignment

    manager.is_superuser = True
    manager.save()
    client.force_login(manager)
    group = Group.objects.create(name="Status only 1213")
    RoleMetadata.objects.create(
        group=group, key="status_only_1213", display_name=group.name
    )
    status = MembershipStatus.objects.create(name="Status only 1213", is_active=True)
    MembershipStatusRoleMapping.objects.create(membership_status=status, role=group)
    assert change_status(client, target, status.name).status_code == 302
    assignments = MemberRoleAssignment.objects.filter(member=target, group=group)
    assert assignments.get().source == "status"
    assert change_status(client, target, "Full Member").status_code == 302
    assert not assignments.exists()


@pytest.mark.parametrize("protected", [False, True])
@pytest.mark.parametrize(
    ("username", "email"),
    [
        ("LegacyPilot", "legacy@example.org"),
        ("legacy.pilot", "  LegacyPilot@example.org  "),
    ],
)
def test_profile_only_import_preserves_historical_identity(
    manager, target, protected, username, email
):
    # Simulate records predating normalization on Member.save().
    Member.objects.filter(pk=target.pk).update(username=username, email=email)
    if protected:
        make_webmaster(target)
    dataset = Dataset(headers=["id", "first_name"])
    dataset.append((str(target.pk), "Updated"))
    result = SafeMemberImportResource().import_data(dataset, user=manager)
    assert not result.has_errors() and not result.has_validation_errors()
    target.refresh_from_db()
    assert target.first_name == "Updated"
    assert target.username == username
    assert target.email == email

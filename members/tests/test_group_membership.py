"""Joining, leaving, requests, managers and group mailing lists."""

import pytest
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse

from members.models import GroupJoinRequest, Member, MemberRoleAssignment, RoleMetadata
from members.services import group_membership as service
from notifications.models import Notification
from siteconfig.models import MailingList


def make_group(name, key, **settings):
    group = Group.objects.create(name=name)
    RoleMetadata.objects.create(group=group, key=key, display_name=name, **settings)
    group.refresh_from_db()
    return group


@pytest.fixture
def member(db):
    return Member.objects.create_user(
        username="pilot", password="pw", membership_status="Full Member"
    )


@pytest.fixture
def other(db):
    return Member.objects.create_user(
        username="other", password="pw", membership_status="Full Member"
    )


@pytest.fixture
def mowing(db):
    return make_group("Mowing Group", "mowing", join_policy="open")


@pytest.fixture
def campers(db):
    return make_group("Campers", "campers", join_policy="request")


@pytest.mark.django_db
def test_member_joins_and_leaves_open_group(member, mowing):
    service.join_group(member, mowing)
    assert member.groups.filter(pk=mowing.pk).exists()
    assert MemberRoleAssignment.objects.filter(
        member=member, group=mowing, source="manual", source_key="self"
    ).exists()

    assert service.leave_group(member, mowing) is False
    assert not member.groups.filter(pk=mowing.pk).exists()


@pytest.mark.django_db
def test_admin_only_group_cannot_be_joined_directly(member):
    hangar = make_group("Hangar Tenants", "hangar")
    with pytest.raises(PermissionDenied):
        service.join_group(member, hangar)
    with pytest.raises(PermissionDenied):
        service.request_change(member, hangar, "join")


@pytest.mark.django_db
def test_inactive_member_cannot_join(mowing):
    inactive = Member.objects.create_user(username="gone", membership_status="Inactive")
    with pytest.raises(PermissionDenied):
        service.join_group(inactive, mowing)


@pytest.mark.django_db
def test_request_is_approved_by_named_manager(member, other, campers):
    campers.role_metadata.managers.add(other)
    join_request = service.request_change(member, campers, "join", "Tent site 4")

    assert Notification.objects.filter(user=other).exists()
    with pytest.raises(ValidationError):
        service.request_change(member, campers, "join")

    service.decide_request(other, join_request, approve=True)

    join_request.refresh_from_db()
    assert join_request.status == GroupJoinRequest.STATUS_APPROVED
    assert join_request.decided_by == other
    assert member.groups.filter(pk=campers.pk).exists()
    assert MemberRoleAssignment.objects.filter(
        member=member, group=campers, source_key="request"
    ).exists()


@pytest.mark.django_db
def test_leave_request_and_decline(member, other, campers):
    manager_group = make_group("Camp Coordinators", "camp_coordinators")
    other.groups.add(manager_group)
    campers.role_metadata.manager_group = manager_group
    campers.role_metadata.save()
    service.manager_add_member(other, campers, member)

    leave = service.request_change(member, campers, "leave")
    service.decide_request(other, leave, approve=False)
    assert member.groups.filter(pk=campers.pk).exists()

    leave = service.request_change(member, campers, "leave")
    service.decide_request(other, leave, approve=True)
    assert not member.groups.filter(pk=campers.pk).exists()


@pytest.mark.django_db
def test_non_manager_cannot_decide_and_member_can_cancel(member, other, campers):
    join_request = service.request_change(member, campers, "join")
    with pytest.raises(PermissionDenied):
        service.decide_request(other, join_request, approve=True)
    with pytest.raises(PermissionDenied):
        service.cancel_request(other, join_request)

    service.cancel_request(member, join_request)
    join_request.refresh_from_db()
    assert join_request.status == GroupJoinRequest.STATUS_CANCELLED


@pytest.mark.django_db
def test_self_service_groups_cannot_grant_permissions_or_admin_access(mowing):
    permission = Permission.objects.first()
    with pytest.raises(ValidationError), transaction.atomic():
        mowing.permissions.add(permission)

    settings = RoleMetadata.objects.get(group=mowing)
    settings.admin_access = True
    with pytest.raises(ValidationError), transaction.atomic():
        settings.save()

    granting = Group.objects.create(name="Granting")
    granting.permissions.add(permission)
    with pytest.raises(ValidationError), transaction.atomic():
        RoleMetadata.objects.create(
            group=granting, key="granting", display_name="Granting", join_policy="open"
        )


@pytest.mark.django_db
def test_named_manager_cannot_hand_out_permissions_they_lack(member, other):
    permission = Permission.objects.get(codename="can_manage_billing")
    finance = make_group("Finance Helpers", "finance_helpers")
    finance.permissions.add(permission)
    finance.role_metadata.managers.add(other)

    with pytest.raises(PermissionDenied):
        service.manager_add_member(other, finance, member)
    # Managers may still remove members.
    member.groups.add(finance)
    service.manager_remove_member(other, finance, member)
    assert not member.groups.filter(pk=finance.pk).exists()


@pytest.mark.django_db
def test_role_manager_permission_manages_every_group(member, other):
    permission = Permission.objects.get(codename="can_manage_member_roles")
    other.user_permissions.add(permission)
    other = Member.objects.get(pk=other.pk)
    directors = Group.objects.get(role_metadata__key="directors")

    service.manager_add_member(other, directors, member)

    assert Member.objects.get(pk=member.pk).in_office("director") is True


@pytest.mark.django_db
def test_status_owned_membership_survives_leaving(member, mowing):
    MemberRoleAssignment.objects.create(
        member=member, group=mowing, source="status", source_key="full"
    )
    member.groups.add(mowing)
    assert service.leave_group(member, mowing) is True
    assert member.groups.filter(pk=mowing.pk).exists()


@pytest.mark.django_db
def test_group_mailing_list_follows_settings(member, mowing):
    settings = mowing.role_metadata
    settings.has_mailing_list = True
    settings.mailing_list_name = "mowers"
    settings.save()

    mailing_list = MailingList.objects.get(managed_by="group:mowing")
    assert mailing_list.name == "mowers"
    assert mailing_list.criteria == ["group:mowing"]
    member.email = "pilot@example.com"
    member.save()
    service.join_group(member, mowing)
    assert mailing_list.get_subscriber_emails() == ["pilot@example.com"]

    settings.has_mailing_list = False
    settings.save()
    mailing_list.refresh_from_db()
    assert mailing_list.is_active is False

    settings.delete()
    assert not MailingList.objects.filter(managed_by="group:mowing").exists()


@pytest.mark.django_db
def test_group_mailing_list_name_must_be_free(mowing):
    MailingList.objects.create(name="mowing", criteria=["active_member"])
    settings = mowing.role_metadata
    settings.has_mailing_list = True
    with pytest.raises(ValidationError, match="already exists"):
        settings.save()


@pytest.mark.django_db
def test_group_pages_show_members_and_allow_joining(client, member, other, mowing):
    other.groups.add(mowing)
    client.force_login(member)

    listing = client.get(reverse("members:group_list"))
    assert listing.status_code == 200
    assert b"Mowing Group" in listing.content
    assert b"Directors" in listing.content
    # Each row reads as tappable: a chevron and a written member count.
    assert b"bi-chevron-right" in listing.content
    assert b"1 member" in listing.content
    # Guard against a runaway template: each group is one short row.
    assert listing.content.count(b"group-list-chevron") == len(listing.context["rows"])
    assert len(listing.content) < 200_000

    detail = client.get(reverse("members:group_detail", args=[mowing.pk]))
    assert detail.status_code == 200
    assert b"Join group" in detail.content

    response = client.post(reverse("members:group_join", args=[mowing.pk]))
    assert response.status_code == 302
    assert member.groups.filter(pk=mowing.pk).exists()


@pytest.mark.django_db
def test_manager_approves_through_page(client, member, other, campers):
    campers.role_metadata.managers.add(other)
    join_request = service.request_change(member, campers, "join")
    client.force_login(other)

    detail = client.get(reverse("members:group_detail", args=[campers.pk]))
    assert b"Waiting requests" in detail.content

    client.post(
        reverse("members:group_request_decide", args=[campers.pk, join_request.pk]),
        {"decision": "approve"},
    )
    assert member.groups.filter(pk=campers.pk).exists()


@pytest.mark.django_db
def test_non_manager_post_is_refused(client, member, other, campers):
    client.force_login(member)
    client.post(
        reverse("members:group_member_add", args=[campers.pk]),
        {"member_id": other.pk},
    )
    assert not other.groups.filter(pk=campers.pk).exists()


@pytest.mark.django_db(transaction=True)
def test_member_tags_become_list_groups_and_selectors_are_rewritten():
    executor = MigrationExecutor(connection)
    leaf_targets = executor.loader.graph.leaf_nodes()
    before = [
        ("members", "0063_group_join_settings_and_requests"),
        ("siteconfig", "0062_mailinglist_managed_by"),
    ]
    try:
        executor.migrate(before)
        apps = executor.loader.project_state(before).apps
        OldMember = apps.get_model("members", "Member")
        OldTag = apps.get_model("members", "MemberTag")
        OldTagAssignment = apps.get_model("members", "MemberTagAssignment")
        OldList = apps.get_model("siteconfig", "MailingList")
        OldRoleMetadata = apps.get_model("members", "RoleMetadata")
        OldGroup = apps.get_model("auth", "Group")

        member = OldMember.objects.create(username="tagged", email="tagged@example.com")
        tag = OldTag.objects.create(key="volunteers", display_label="Volunteers")
        OldTagAssignment.objects.create(tag=tag, member=member)
        clash_group = OldGroup.objects.create(name="Clash")
        OldRoleMetadata.objects.create(
            group=clash_group, key="clash", display_name="Clash"
        )
        OldTag.objects.create(key="clash", display_label="Clash")
        OldList.objects.create(
            name="volunteers-list",
            criteria=["tag:volunteers", "role:directors", "tag:clash"],
        )

        MigrationExecutor(connection).migrate(leaf_targets)

        group = Group.objects.get(role_metadata__key="volunteers")
        assert group.name == "Volunteers"
        assert group.role_metadata.kind == "list"
        assert Member.objects.get(pk=member.pk).groups.filter(pk=group.pk).exists()
        clash = RoleMetadata.objects.exclude(group=clash_group.pk).get(
            display_name="Clash"
        )
        assert clash.key == "clash-list"
        mailing_list = MailingList.objects.get(name="volunteers-list")
        assert mailing_list.criteria == [
            "group:volunteers",
            "group:directors",
            "group:clash-list",
        ]
    finally:
        MigrationExecutor(connection).migrate(leaf_targets)


@pytest.mark.django_db
def test_role_manager_edits_group_settings_but_not_permissions(client, other, mowing):
    permission = Permission.objects.get(codename="can_manage_member_roles")
    other.user_permissions.add(permission)
    other.is_staff = True
    other.save()
    client.force_login(other)

    page = client.get(reverse("admin:auth_group_change", args=[mowing.pk]))
    assert page.status_code == 200
    form = page.context["adminform"].form
    assert "permissions" not in form.fields
    inline_form = page.context["inline_admin_formsets"][0].formset.forms[0]
    assert "admin_access" not in inline_form.fields
    assert "join_policy" in inline_form.fields


@pytest.mark.django_db
def test_regular_member_has_no_group_admin(client, member):
    member.is_staff = True
    member.save()
    client.force_login(member)
    response = client.get(reverse("admin:auth_group_changelist"))
    assert response.status_code == 403

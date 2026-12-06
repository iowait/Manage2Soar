"""Members writing their own public notes, behind a Site Configuration switch."""

import pytest
from django.urls import reverse

from members.models import Member
from members.utils.membership import clear_active_membership_statuses_cache
from siteconfig.models import (
    MembershipStatus,
    SiteConfiguration,
    get_member_profile_field_policy,
)


@pytest.fixture
def config(db):
    MembershipStatus.objects.create(name="Notes Member", is_active=True)
    clear_active_membership_statuses_cache()
    return SiteConfiguration.objects.create(
        club_name="Test Club",
        domain_name="testclub.com",
        club_abbreviation="TC",
        member_profile_public_notes_direct=True,
    )


def _member(username, **extra):
    return Member.objects.create_user(
        username=username,
        password="password",
        membership_status="Notes Member",
        **extra,
    )


@pytest.mark.django_db
def test_switch_is_off_by_default():
    config = SiteConfiguration.objects.create(
        club_name="Test Club", domain_name="testclub.com", club_abbreviation="TC"
    )
    assert config.member_profile_public_notes_direct is False
    assert get_member_profile_field_policy("public_notes", config) == "disabled"


def test_policy_follows_switch_and_master_switch(config):
    assert get_member_profile_field_policy("public_notes", config) == "direct"
    config.member_profile_self_service_enabled = False
    assert get_member_profile_field_policy("public_notes", config) == "disabled"
    config.member_profile_self_service_enabled = True
    config.member_profile_public_notes_direct = False
    assert get_member_profile_field_policy("public_notes", config) == "disabled"


def test_qualifications_column_policy_still_works(config):
    assert get_member_profile_field_policy("qualifications", config) == "disabled"
    config.member_profile_qualifications_direct = True
    assert get_member_profile_field_policy("qualifications", config) == "direct"


def test_own_profile_shows_edit_button_when_allowed(client, config):
    member = _member("notes_owner")
    client.force_login(member)

    response = client.get(reverse("members:member_view", args=[member.pk]))

    assert response.status_code == 200
    assert b"Edit Public Notes" in response.content


def test_no_edit_button_when_switch_off(client, config):
    config.member_profile_public_notes_direct = False
    config.save()
    member = _member("notes_off")
    client.force_login(member)

    response = client.get(reverse("members:member_view", args=[member.pk]))

    assert b"Edit Public Notes" not in response.content


def test_no_edit_button_on_someone_elses_profile(client, config):
    viewer = _member("notes_viewer")
    other = _member("notes_other", public_notes="<p>Hello</p>")
    client.force_login(viewer)

    response = client.get(reverse("members:member_view", args=[other.pk]))

    assert b"Hello" in response.content
    assert b"Edit Public Notes" not in response.content


def test_member_saves_own_notes(client, config):
    member = _member("notes_writer")
    client.force_login(member)

    page = client.get(reverse("members:edit_public_notes"))
    assert page.status_code == 200

    response = client.post(
        reverse("members:edit_public_notes"),
        {"public_notes": "<p>Flying since <strong>1998</strong>.</p>"},
    )

    assert response.status_code == 302
    assert response.url == reverse("members:member_view", args=[member.pk])
    member.refresh_from_db()
    assert member.public_notes == "<p>Flying since <strong>1998</strong>.</p>"


def test_unsafe_html_is_removed(client, config):
    member = _member("notes_xss")
    client.force_login(member)

    client.post(
        reverse("members:edit_public_notes"),
        {
            "public_notes": (
                '<p onclick="steal()">Hi <a href="javascript:alert(1)">x</a> '
                '<a href="https://example.com" onmouseover="x()">site</a></p>'
                "<script>alert(1)</script><img src=x onerror=alert(1)>"
                '<iframe src="https://evil.example"></iframe>'
            )
        },
    )

    member.refresh_from_db()
    notes = member.public_notes
    for unsafe in (
        "onclick",
        "javascript:",
        "onmouseover",
        "<script",
        "<img",
        "<iframe",
    ):
        assert unsafe not in notes
    assert '<a href="https://example.com">site</a>' in notes


def test_empty_notes_clear_the_field(client, config):
    member = _member("notes_clear", public_notes="<p>Old</p>")
    client.force_login(member)

    client.post(reverse("members:edit_public_notes"), {"public_notes": ""})

    member.refresh_from_db()
    assert member.public_notes is None


def test_edit_page_forbidden_when_switch_off(client, config):
    config.member_profile_public_notes_direct = False
    config.save()
    member = _member("notes_forbidden", public_notes="<p>Keep</p>")
    client.force_login(member)

    assert client.get(reverse("members:edit_public_notes")).status_code == 403
    response = client.post(
        reverse("members:edit_public_notes"), {"public_notes": "<p>Changed</p>"}
    )

    assert response.status_code == 403
    member.refresh_from_db()
    assert member.public_notes == "<p>Keep</p>"


def test_edit_page_requires_login(client, config):
    response = client.get(reverse("members:edit_public_notes"))
    assert response.status_code in (302, 403)

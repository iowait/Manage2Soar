"""
Tests for the ``roster_home`` view (Issue #1120).

``roster_home`` is the public app index ("Fill a Roster Hole").  It lists
open duty-role slots in the current + next calendar month that the requesting
member is qualified to fill.

Key behaviors under test:
* Anonymous users get a 200 response with an inviting empty state.
* Authenticated qualified members see holes for each role they hold.
* Authenticated members without the qualification do NOT see that hole.
* The flag-off (Instructor position not scheduled) case still lists the hole
  for a qualified member (Issue #1120 core fix).
* Each opportunity's ``volunteer_url`` points at ``volunteer_fill_role``.
"""

from datetime import date, timedelta

import pytest
from django.urls import reverse

from duty_roster.models import DutyAssignment
from duty_roster.utils.positions import set_scheduled
from siteconfig.models import SiteConfiguration

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_config(scheduled_positions=None, **kwargs):
    # Which built-in roster positions are scheduled; tests override entries.
    scheduled = dict.fromkeys(
        (
            "instructor",
            "towpilot",
            "duty_officer",
            "assistant_duty_officer",
            "commercial_pilot",
        ),
        False,
    )
    scheduled.update(scheduled_positions or {})
    defaults = dict(
        club_name="Test Club",
        domain_name="test.org",
        club_abbreviation="TC",
    )
    defaults.update(kwargs)
    config = SiteConfiguration.objects.first()
    if config:
        for k, v in defaults.items():
            setattr(config, k, v)
        config.save()
    else:
        config = SiteConfiguration.objects.create(**defaults)
    set_scheduled(config, **scheduled)
    return config


def _make_user(django_user_model, username="member", **kwargs):
    defaults = dict(
        email=f"{username}@example.com",
        password="password",
        membership_status="Full Member",
    )
    defaults.update(kwargs)
    return django_user_model.objects.create_user(username=username, **defaults)


def _future_assignment():
    future = date.today() + timedelta(days=7)
    assignment, _ = DutyAssignment.objects.get_or_create(date=future)
    return assignment


def _home_url():
    return reverse("duty_roster:roster_home")


# ---------------------------------------------------------------------------
# Anonymous behavior
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_roster_home_anonymous_200(client):
    """Anonymous visitor gets 200 and the inviting empty state."""
    _make_config()
    assignment = _future_assignment()
    # Ensure there is an open hole (no instructor assigned)
    assignment.assign("instructor", None)
    assignment.assign("towpilot", None)
    assignment.save(update_fields=["instructor", "tow_pilot"])

    response = client.get(_home_url())
    assert response.status_code == 200
    # Anonymous context: no opportunities listed.
    assert response.context["volunteer_opportunities"] == []
    assert response.context["is_authenticated"] is False


@pytest.mark.django_db
def test_roster_home_anonymous_shows_sign_in(client):
    """Anonymous visitor sees the sign-in call-to-action."""
    _make_config()
    _future_assignment()

    response = client.get(_home_url())
    assert response.status_code == 200
    assert b"Sign in" in response.content
    # And no volunteer table rows.
    assert (
        b"Volunteer" not in response.content
        or b"Sign in to volunteer" in response.content
    )


# ---------------------------------------------------------------------------
# Authenticated member behavior
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_roster_home_lists_qualified_instructor(client, django_user_model):
    """Qualified instructor sees the open instructor slot."""
    _make_config(scheduled_positions={"instructor": True})
    user = _make_user(django_user_model, roles=["instructor"])
    assignment = _future_assignment()

    client.force_login(user)
    response = client.get(_home_url())

    assert response.status_code == 200
    opportunities = response.context["volunteer_opportunities"]
    assert len(opportunities) >= 1
    # Find the instructor opportunity.
    instr_opp = next(
        (o for o in opportunities if o["role_label"] in ("Instructor",)),
        None,
    )
    # Fallback: role_label may be the config title.
    if instr_opp is None:
        instr_opp = next(
            (
                o
                for o in opportunities
                if "instructor" in str(o.get("role_label", "")).lower()
            ),
            None,
        )
    assert instr_opp is not None
    # The volunteer_url points at volunteer_fill_role.
    assert "/volunteer-fill/" in instr_opp["volunteer_url"]
    assert f"/{assignment.id}/instructor/" in instr_opp["volunteer_url"]


@pytest.mark.django_db
def test_roster_home_lists_qualified_tow_pilot(client, django_user_model):
    """Qualified tow pilot sees the open tow-pilot slot."""
    _make_config(scheduled_positions={"towpilot": True})
    user = _make_user(django_user_model, roles=["towpilot"])
    assignment = _future_assignment()

    client.force_login(user)
    response = client.get(_home_url())

    assert response.status_code == 200
    opportunities = response.context["volunteer_opportunities"]
    assert len(opportunities) >= 1
    tow_opp = next(
        (o for o in opportunities if "tow" in str(o.get("role_label", "")).lower()),
        None,
    )
    assert tow_opp is not None
    assert f"/{assignment.id}/tow_pilot/" in tow_opp["volunteer_url"]


@pytest.mark.django_db
def test_roster_home_hides_unqualified_role(client, django_user_model):
    """Member without instructor qualification does not see the instructor hole."""
    _make_config(scheduled_positions={"instructor": True})
    user = _make_user(django_user_model)
    _future_assignment()

    client.force_login(user)
    response = client.get(_home_url())

    assert response.status_code == 200
    opportunities = response.context["volunteer_opportunities"]
    # No instructor or tow_pilot hole should be listed for this user.
    for opp in opportunities:
        label = str(opp.get("role_label", "")).lower()
        assert "instructor" not in label
        assert "tow" not in label


@pytest.mark.django_db
def test_roster_home_lists_holes_when_flag_off(client, django_user_model):
    """
    Issue #1120 core fix: a qualified instructor still sees the open instructor
    hole on roster_home when Instructor position's Scheduled setting is OFF.
    """
    _make_config(scheduled_positions={"instructor": False})
    user = _make_user(django_user_model, roles=["instructor"])
    assignment = _future_assignment()

    client.force_login(user)
    response = client.get(_home_url())

    assert response.status_code == 200
    opportunities = response.context["volunteer_opportunities"]
    # The instructor hole should still be listed (flag is off, but the member
    # is qualified and the slot is empty).
    instr_opp = next(
        (
            o
            for o in opportunities
            if "instructor" in str(o.get("role_label", "")).lower()
        ),
        None,
    )
    assert instr_opp is not None
    assert f"/{assignment.id}/instructor/" in instr_opp["volunteer_url"]


@pytest.mark.django_db
def test_roster_home_hides_filled_role(client, django_user_model):
    """A filled slot does not appear as an opportunity."""
    _make_config(scheduled_positions={"instructor": True})
    filler = _make_user(django_user_model, username="filler", roles=["instructor"])
    assignment = _future_assignment()
    assignment.assign("instructor", filler)
    assignment.save(update_fields=["instructor"])

    # Volunteer is a different qualified instructor
    volunteer = _make_user(
        django_user_model, username="volunteer", roles=["instructor"]
    )
    client.force_login(volunteer)
    response = client.get(_home_url())

    assert response.status_code == 200
    opportunities = response.context["volunteer_opportunities"]
    for opp in opportunities:
        if "instructor" in str(opp.get("role_label", "")).lower():
            # The volunteer cannot fill a slot that is already filled.
            pytest.fail("Filled instructor slot should not be listed")


@pytest.mark.django_db
def test_roster_home_passes_local_date_not_utc(client, django_user_model):
    """
    Regression (PR #1121 review): ``roster_home`` must pass the *local* date
    (``date.today()``) to the opportunity builder, not a UTC-derived date that
    can be a day ahead for users ahead of UTC (e.g. New York in the evening).
    A UTC-advanced date would filter out today's still-fillable slots.
    """
    from unittest.mock import patch

    _make_config(scheduled_positions={"instructor": True})
    user = _make_user(django_user_model, roles=["instructor"])
    _future_assignment()

    client.force_login(user)
    with patch("duty_roster.views_swap._build_volunteer_opportunities") as mock_build:
        mock_build.return_value = []
        client.get(_home_url())

    # The builder must receive the local (date.today()) date, not a UTC
    # day-advanced value.
    assert mock_build.called
    passed_date = mock_build.call_args[0][1]
    assert passed_date == date.today()


# ---------------------------------------------------------------------------
# Issue #1129: commercial-pilot hole gated on BOTH commercial_rides_enabled
# AND Commercial Pilot position's Scheduled setting on the "Fill a Roster Hole" page.
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_roster_home_hides_commercial_when_flags_off(client, django_user_model):
    """A commercial-qualified member does NOT see the commercial-pilot hole on
    roster_home when either flag is OFF (default: both OFF, e.g. ssc).
    Issue #1129."""
    _make_config(
        commercial_rides_enabled=False, scheduled_positions={"commercial_pilot": False}
    )
    user = _make_user(
        django_user_model,
        username="cp",
        glider_rating="commercial",
        roles=["commercial_pilot"],
    )
    _future_assignment()

    client.force_login(user)
    response = client.get(_home_url())

    assert response.status_code == 200
    opportunities = response.context["volunteer_opportunities"]
    for opp in opportunities:
        assert "commercial" not in str(opp.get("role_label", "")).lower()


@pytest.mark.django_db
def test_roster_home_hides_commercial_when_one_flag_off(client, django_user_model):
    """The commercial-pilot hole is still hidden if only ONE of the two flags
    is ON. Issue #1129."""
    _make_config(
        commercial_rides_enabled=True, scheduled_positions={"commercial_pilot": False}
    )
    user = _make_user(
        django_user_model,
        username="cp",
        glider_rating="commercial",
        roles=["commercial_pilot"],
    )
    _future_assignment()

    client.force_login(user)
    response = client.get(_home_url())

    assert response.status_code == 200
    opportunities = response.context["volunteer_opportunities"]
    for opp in opportunities:
        assert "commercial" not in str(opp.get("role_label", "")).lower()


@pytest.mark.django_db
def test_roster_home_lists_commercial_when_both_flags_on(client, django_user_model):
    """A commercial-qualified member sees the commercial-pilot hole on
    roster_home when BOTH flags are ON and the slot is empty. Issue #1129."""
    _make_config(
        commercial_rides_enabled=True, scheduled_positions={"commercial_pilot": True}
    )
    user = _make_user(
        django_user_model,
        username="cp",
        glider_rating="commercial",
        roles=["commercial_pilot"],
    )
    assignment = _future_assignment()

    client.force_login(user)
    response = client.get(_home_url())

    assert response.status_code == 200
    opportunities = response.context["volunteer_opportunities"]
    commercial_opp = next(
        (
            o
            for o in opportunities
            if "commercial" in str(o.get("role_label", "")).lower()
        ),
        None,
    )
    assert commercial_opp is not None
    assert f"/{assignment.id}/commercial_pilot/" in commercial_opp["volunteer_url"]

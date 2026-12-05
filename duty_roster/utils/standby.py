"""Standby: members available if needed for a full position on a duty day.

Standing by takes no place in the crew. A member can stand by for a position
that is shown as a hole, once every place is taken, if they are qualified
for it and do not already hold it. Standby members hear first about swap
requests for the position, and are emailed when a place opens.
"""

import logging
from datetime import date

from django.template.loader import render_to_string

logger = logging.getLogger("duty_roster.standby")

# URL slug -> roster position key, for the positions members can volunteer
# for (the same slugs as the volunteer page).
STANDBY_SLUG_TO_KEY = {
    "instructor": "instructor",
    "tow_pilot": "towpilot",
    "duty_officer": "duty_officer",
    "assistant_duty_officer": "assistant_duty_officer",
    "commercial_pilot": "commercial_pilot",
}


def is_qualified(member, key):
    """Whether ``member`` can fill position ``key``."""
    from duty_roster.utils.roles import member_is_commercial_pilot
    from members.roles import has_role

    if key == "commercial_pilot":
        return member_is_commercial_pilot(member)
    return has_role(member, key)


def standby_members(assignment, key):
    """Members standing by for ``key`` on ``assignment``, earliest first."""
    from duty_roster.models import DutyStandby

    return [
        standby.member
        for standby in DutyStandby.objects.filter(
            assignment=assignment, role_key=key
        ).select_related("member")
    ]


def can_stand_by(assignment, key, member, config=None):
    """Whether ``member`` may stand by for ``key`` on ``assignment``."""
    from duty_roster.utils.positions import has_open_place, hole_builtin_roles

    if assignment is None or assignment.date < date.today():
        return False
    if not hole_builtin_roles(config).get(key):
        return False
    if has_open_place(assignment, key, config):
        return False  # a place is free: volunteer instead
    if assignment.holds(member, key):
        return False
    return is_qualified(member, key)


def join_standby(assignment, key, member):
    from duty_roster.models import DutyStandby

    DutyStandby.objects.get_or_create(
        assignment=assignment, role_key=key, member=member
    )


def leave_standby(assignment, key, member):
    from duty_roster.models import DutyStandby

    DutyStandby.objects.filter(
        assignment=assignment, role_key=key, member=member
    ).delete()


def standby_offers(assignment, user, config=None, can_see_names=False):
    """What the day view offers ``user`` about standby, per position.

    ``[{"slug", "key", "title", "on_standby", "can_join", "members"}]`` for
    positions where the user is on standby, may join it, or (with
    ``can_see_names``, for the day's duty officer and roster editors) where
    anyone is standing by.
    """
    from duty_roster.utils.positions import position_titles

    if assignment is None or not getattr(user, "is_authenticated", False):
        return []
    titles = position_titles(config)
    offers = []
    for slug, key in STANDBY_SLUG_TO_KEY.items():
        members = standby_members(assignment, key)
        on_standby = user in members
        can_join = not on_standby and can_stand_by(assignment, key, user, config)
        if on_standby or can_join or (can_see_names and members):
            offers.append(
                {
                    "slug": slug,
                    "key": key,
                    "title": titles.get(key) or key.replace("_", " ").title(),
                    "on_standby": on_standby,
                    "can_join": can_join,
                    "members": members if can_see_names else [],
                }
            )
    return offers


def notify_place_opened(assignment, key):
    """Email the members standing by that a place in ``key`` has opened."""
    from duty_roster.utils.email import get_email_config
    from duty_roster.utils.positions import has_open_place, position_titles
    from utils.email import send_mail

    if assignment.date < date.today() or not has_open_place(assignment, key):
        return 0
    members = [m for m in standby_members(assignment, key) if m.email]
    if not members:
        return 0
    email_config = get_email_config()
    title = position_titles(email_config["config"]).get(key) or key
    context = {
        "club_name": email_config["club_name"],
        "position_title": title,
        "ops_date": assignment.date.strftime("%A, %B %d, %Y"),
        "roster_url": email_config["roster_url"],
    }
    text = render_to_string("duty_roster/emails/standby_place_open.txt", context)
    html = render_to_string("duty_roster/emails/standby_place_open.html", context)
    sent = 0
    for member in members:
        try:
            send_mail(
                subject=(
                    f"[{email_config['club_name']}] A {title} place opened on "
                    f"{assignment.date.strftime('%b %d')}"
                ),
                message=text,
                from_email=email_config["from_email"],
                recipient_list=[member.email],
                html_message=html,
            )
            sent += 1
        except Exception:
            logger.exception("Failed to email standby member %s", member.pk)
    return sent

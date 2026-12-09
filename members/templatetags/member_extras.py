# ya know, sometimes, I don't want to construct a person's name from all these fields.
# This is a small template filter that will display a member's name in a more human-readable format.
# I wish people would be simple with a first name and a last name. Why do they have to be all difficult
# with name suffixes, and middle initials, and nicknames? 😂


import re

from django import template
from django.utils.html import format_html_join
from django.utils.safestring import mark_safe

from members.roles import has_flag
from members.utils.kiosk import is_kiosk_session as check_kiosk_session
from members.utils.roles import get_member_role_metadata
from siteconfig.models import get_member_profile_field_policy

register = template.Library()


@register.filter(name="has_role")
def has_role_filter(user, role_key):
    """``{% if user|has_role:"towpilot" %}``: holds the role and is eligible."""
    from members.roles import has_role

    return has_role(user, role_key)


@register.filter(name="in_office")
def in_office_filter(user, office):
    """``{% if user|in_office:"treasurer" %}``: belongs to that office group."""
    from members.office_roles import in_office

    return in_office(user, office)


@register.filter
def full_display_name(member):
    """Returns the member's full display name with nickname, middle initial, suffix, etc."""
    if not member:
        return ""

    parts = []
    if member.first_name:
        parts.append(member.first_name)

    if member.middle_initial:
        parts.append(member.middle_initial)

    if member.nickname:
        parts.append(f"“{member.nickname}”")

    if member.last_name:
        parts.append(member.last_name)

    if member.name_suffix:
        parts.append(member.name_suffix)

    return " ".join(parts)


@register.filter
def format_us_phone(value):
    """Format a 10-digit US phone number into +1-AAA-BBB-CCCC"""
    digits = phone_digits(value)
    if len(digits) == 10:
        return f"+1 {digits[0:3]}-{digits[3:6]}-{digits[6:]}"
    return value  # Fallback: return original


@register.filter
def phone_digits(value):
    """Strip everything but digits from a phone value, for comparisons."""
    return re.sub(r"\D", "", str(value or ""))


@register.filter
def phones_equivalent(phone_a, phone_b):
    """True when two phone values are the same number (directory dedup).

    Compares digit-only forms, but only for values that contain no letters:
    vanity formats such as ``800-FLOWERS`` and ``800-GOFEDEX`` share the
    digit prefix ``800`` yet are distinct numbers, so a value containing any
    letter is never treated as equivalent to another number.
    """
    if not phone_a or not phone_b:
        return False
    str_a = str(phone_a)
    str_b = str(phone_b)
    if any(char.isalpha() for char in str_a) or any(char.isalpha() for char in str_b):
        return False
    digits_a = phone_digits(str_a)
    return bool(digits_a) and digits_a == phone_digits(str_b)


@register.filter
def preferred_phone(obj):
    """Return the phone number to display when only one may be shown.

    Mobile is the club's preferred contact number (issue #1174); fall back
    to the home/landline number. Works on any object exposing the same
    attribute names (Member, MembershipApplication, ...).
    """
    return getattr(obj, "mobile_phone", None) or getattr(obj, "phone", None) or ""


def _badge_groups(member):
    """Return the member's Groups whose role metadata shows a badge."""
    prefetched = getattr(member, "_prefetched_objects_cache", {}).get("groups")
    if prefetched is not None:
        groups = [
            group
            for group in prefetched
            if getattr(group, "role_metadata", None) is not None
            and group.role_metadata.show_badge
        ]
    elif not getattr(member, "pk", None):
        groups = []
    else:
        groups = list(
            member.groups.filter(role_metadata__show_badge=True).select_related(
                "role_metadata"
            )
        )
    return sorted(groups, key=lambda g: (g.role_metadata.sort_order, g.name))


def _group_badge_label(group, config):
    metadata = group.role_metadata
    if metadata.badge_label:
        return metadata.badge_label
    # The club can rename these offices in site configuration.
    title_attr = {
        "secretary": "secretary_title",
        "treasurer": "treasurer_title",
    }.get(metadata.key)
    if title_attr and config is not None:
        title = getattr(config, title_attr, "")
        if title:
            return title
    return metadata.display_name or group.name


# Built-in duty roles the club can retitle in site configuration.
_ROLE_TITLE_SETTINGS = {
    "instructor": "instructor_title",
    "towpilot": "towpilot_title",
    "duty_officer": "duty_officer_title",
    "assistant_duty_officer": "assistant_duty_officer_title",
}


def _badge_roles(config=None):
    """Active roles that show a badge, as plain dicts, in display order.

    Cached briefly; saving or deleting a role clears it.
    """
    from django.core.cache import cache

    from members.models import ROLE_BADGES_CACHE_KEY, Role

    rows = cache.get(ROLE_BADGES_CACHE_KEY)
    if rows is None:
        rows = [
            {
                "key": role.key,
                "name": role.name,
                "badge_label": role.badge_label,
                "icon": role.badge_icon or "bi-person-workspace",
                "badge_class": role.badge_class or "bg-secondary",
                "description": role.description,
            }
            for role in Role.objects.filter(is_active=True, show_badge=True)
        ]
        cache.set(ROLE_BADGES_CACHE_KEY, rows, 300)
    labelled = []
    for row in rows:
        label = row["badge_label"]
        if not label:
            setting = _ROLE_TITLE_SETTINGS.get(row["key"])
            label = (getattr(config, setting, "") if setting and config else "") or row[
                "name"
            ]
        labelled.append({**row, "label": label})
    return labelled


def member_duty_badges(member, config=None):
    """The member's public role and office badges, in display order.

    Returns ``(badge_class, label, icon, title)`` tuples: duty roles the
    member holds and is eligible for, other public flags, then offices and
    badge groups. ``render_duties`` draws these on the profile, and the
    vCard export lists the same labels.
    """
    from members.role_definitions import OFFICE_FLAGS
    from members.utils.roles import _get_cached_site_configuration

    if config is None:
        config = _get_cached_site_configuration()
    duties = []
    # Duty roles: badges as set on each role, for roles the member holds
    # and is eligible for.
    eligible = member.eligible_role_keys() if getattr(member, "pk", None) else set()
    for role in _badge_roles(config):
        if role["key"] in eligible:
            duties.append(
                (role["badge_class"], role["label"], role["icon"], role["label"])
            )
    # Other flag badges that are neither offices nor roles.
    for role in get_member_role_metadata(config):
        if (
            not role["show_in_duties"]
            or role["field"] in OFFICE_FLAGS
            or role["field"] in _ROLE_TITLE_SETTINGS
        ):
            continue
        if has_flag(member, role["field"]):
            duties.append(
                (
                    role["badge_class"],
                    role["label"],
                    role["icon"],
                    role["label"],
                )
            )

    for group in _badge_groups(member):
        metadata = group.role_metadata
        label = _group_badge_label(group, config)
        duties.append(
            (
                metadata.badge_class or "bg-secondary",
                label,
                metadata.badge_icon or "bi-people",
                label,
            )
        )
    return duties


@register.filter
def render_duties(member):
    duties = member_duty_badges(member)
    if duties:
        return format_html_join(
            "",
            '<span class="badge {} me-1" title="{}"><i class="bi {}"></i> {}</span>',
            duties,
        )

    return mark_safe('<span class="text-muted fst-italic">None assigned</span>')


@register.filter
def pluck_ids(members):
    """Extract member IDs from a collection of members"""
    # Check if it's a single Django model instance
    if hasattr(members, "_meta"):  # _meta is specific to Django model instances
        return [str(members.pk)]
    # Check if it's an iterable collection but not a string
    elif hasattr(members, "__iter__") and not isinstance(members, str):
        try:
            return [str(member.pk) for member in members]
        except TypeError:
            return []
    return []


@register.filter
def member_roles(member):
    """Extract role information from a single member for search/filtering"""
    roles = []
    if member.has_role("instructor"):
        roles.append("instructor")
    if member.has_role("towpilot"):
        roles.append("towpilot")
    if member.has_role("duty_officer"):
        roles.append("duty_officer")
    if member.has_role("assistant_duty_officer"):
        roles.append("assistant_duty_officer")
    if member.in_office("director"):
        roles.append("director")
    if member.in_office("member_manager"):
        roles.append("member_manager")
    if member.in_office("webmaster"):
        roles.append("webmaster")
    if member.in_office("treasurer"):
        roles.append("treasurer")
    if member.in_office("secretary"):
        roles.append("secretary")
    return " ".join(roles)


@register.simple_tag
def duty_badge_legend():
    """The Participation Badge Legend: every badge the club's roles and groups show.

    Built from the roles and groups as configured, so a new role or group
    with a badge appears here without code changes. Sections follow the
    profile's Participation heading: duties (roles), offices and lists
    (groups).
    """
    from django.contrib.auth.models import Group
    from django.utils.html import format_html

    from members.utils.roles import _get_cached_site_configuration

    config = _get_cached_site_configuration()

    def item(badge_class, icon, label, description):
        # One row of a two-column grid: badge | description, so every
        # description in a section starts at the same place.
        return format_html(
            "<dt><span class='badge {}'><i class='bi {}' aria-hidden='true'></i> "
            "{}</span></dt><dd>{}</dd>",
            badge_class,
            icon,
            label,
            description,
        )

    from members.models import ClubQualificationType
    from members.roles import role_rating_requirements

    requirements = role_rating_requirements()
    names = dict(
        ClubQualificationType.objects.filter(
            pk__in=set().union(*requirements.values()) if requirements else []
        ).values_list("pk", "name")
    )

    def role_description(role):
        text = _short(role["description"])
        needs = sorted(
            names[pk] for pk in requirements.get(role["key"], ()) if pk in names
        )
        if needs:
            needed = "Needs " + ", ".join(needs) + "."
            text = f"{text} {needed}" if text else needed
        return text or "Duty role."

    duties = [
        item(role["badge_class"], role["icon"], role["label"], role_description(role))
        for role in _badge_roles(config)
    ]
    offices, lists = [], []
    groups = (
        Group.objects.filter(role_metadata__show_badge=True)
        .select_related("role_metadata")
        .order_by("role_metadata__sort_order", "name")
    )
    for group in groups:
        metadata = group.role_metadata
        is_office = metadata.kind == "office"
        entry = item(
            metadata.badge_class or "bg-secondary",
            metadata.badge_icon or "bi-people",
            _group_badge_label(group, config),
            _short(metadata.description)
            or ("Club office." if is_office else "Club list."),
        )
        (offices if is_office else lists).append(entry)

    sections = [
        (title, subtitle, entries)
        for title, subtitle, entries in (
            ("Duties", "Duty roles members hold", duties),
            ("Offices", "Elected or appointed positions", offices),
            ("Lists", "Groups members join", lists),
        )
        if entries
    ]
    if not sections:
        body = mark_safe(
            "<p class='text-muted fst-italic mb-0'>No badges are set up yet.</p>"
        )
    else:
        body = format_html_join(
            "",
            "<section class='col-12 col-lg-4'>"
            "<h3 class='h6 fw-semibold mb-0'>{}</h3>"
            "<p class='small text-muted mb-2'>{}</p>"
            "<dl class='badge-legend'>{}</dl></section>",
            (
                (title, subtitle, mark_safe("".join(entries)))
                for title, subtitle, entries in sections
            ),
        )
        body = format_html("<div class='row g-4'>{}</div>", body)

    return format_html(
        "<div class='accordion mb-4' id='badgeLegendAccordion'>"
        "<div class='accordion-item'>"
        "<h2 class='accordion-header' id='headingLegend'>"
        "<button class='accordion-button collapsed' type='button' "
        "data-bs-toggle='collapse' data-bs-target='#collapseLegend' "
        "aria-expanded='false' aria-controls='collapseLegend'>"
        "<i class='bi bi-info-circle me-2'></i> Participation Badge Legend"
        "</button></h2>"
        "<div id='collapseLegend' class='accordion-collapse collapse' "
        "aria-labelledby='headingLegend' data-bs-parent='#badgeLegendAccordion'>"
        "<div class='accordion-body'>{}</div></div></div></div>",
        body,
    )


def _short(text, limit=140):
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


# Keep the old function name for backward compatibility
@register.simple_tag
def duty_emoji_legend():
    """
    DEPRECATED: This is a backward compatibility wrapper for legacy templates.
    Please migrate to `duty_badge_legend` in future template updates.
    """
    return duty_badge_legend()


@register.simple_tag(takes_context=True)
def can_view_personal_info_tag(context, member):
    """Template tag wrapper for members.utils.can_view_personal_info.

    Usage: {% if can_view_personal_info_tag member %} ... {% endif %}
    """
    from members.utils import can_view_personal_info

    request = context.get("request")
    user = getattr(request, "user", None) if request else None
    return can_view_personal_info(user, member)


@register.simple_tag
def can_self_edit_profile_field(field, site_config=None):
    """Return whether the club permits direct member self-service for a field."""
    return get_member_profile_field_policy(field, site_config) == "direct"


@register.simple_tag(takes_context=True)
def is_kiosk_session(context):
    """
    Check if the current session is a kiosk session (Issue #364).

    Returns True if the user was authenticated via kiosk token by the
    KioskAutoLoginMiddleware, which means we should hide the logout button
    and treat them specially.

    Uses shared utility function from members.utils.kiosk.

    Usage: {% is_kiosk_session as kiosk_mode %}
           {% if not kiosk_mode %}...logout button...{% endif %}
    """
    request = context.get("request")
    if not request:
        return False

    return check_kiosk_session(request)

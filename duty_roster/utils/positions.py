"""Roster positions: the duty-day line-up a club configures.

Each roster position (DutyRoleDefinition) is filled from a role's eligible
holders and says three things about a duty day:

- ``is_scheduled``: the roster generator fills it ahead of time;
- ``shown_as_hole``: when empty, eligible members can volunteer for it;
- ``required_for_operations``: an ad-hoc day is confirmed only when every
  required position is filled, and swaps for it are critical.

Every club has a position for each built-in role (created by migration, and
for new installs when the Site Configuration is created), so the line-up is
read from one table. The defaults reproduce the behaviour that used to be
fixed in code: instructor, tow pilot, duty officer and assistant duty officer
are shown as holes; tow pilot and duty officer are required.
"""

# key, default name, Site Configuration title field, shown as hole, required
BUILTIN_POSITIONS = (
    ("instructor", "Instructor", "instructor_title", True, False),
    ("towpilot", "Tow Pilot", "towpilot_title", True, True),
    ("duty_officer", "Duty Officer", "duty_officer_title", True, True),
    (
        "assistant_duty_officer",
        "Assistant Duty Officer",
        "assistant_duty_officer_title",
        True,
        False,
    ),
    # Its hole is offered only while the club runs commercial-ride duty
    # (commercial_duty_enabled), as before.
    ("commercial_pilot", "Commercial Pilot", "commercial_pilot_title", True, False),
)
BUILTIN_KEYS = tuple(row[0] for row in BUILTIN_POSITIONS)

# Swap request role codes and the built-in position each one names.
SWAP_CODE_TO_KEY = {
    "INSTRUCTOR": "instructor",
    "TOW": "towpilot",
    "DO": "duty_officer",
    "ADO": "assistant_duty_officer",
}


def _config(config=None):
    if config is not None:
        return config
    from siteconfig.models import SiteConfiguration

    return SiteConfiguration.objects.first()


def roster_positions_enabled(config) -> bool:
    """Return True when ``config`` has at least one active roster position."""
    if not config or not getattr(config, "pk", None):
        return False
    from duty_roster.models import DutyRoleDefinition

    return DutyRoleDefinition.objects.filter(
        site_configuration_id=config.pk, is_active=True
    ).exists()


def clear_roster_positions_cache(config) -> None:
    """Kept for callers; positions are no longer cached on the config."""


def active_positions(config=None):
    """Active roster positions of ``config`` (or the site), in roster order."""
    from duty_roster.models import DutyRoleDefinition

    config = _config(config)
    if config is None or not config.pk:
        return DutyRoleDefinition.objects.none()
    return DutyRoleDefinition.objects.filter(
        site_configuration_id=config.pk, is_active=True
    ).order_by("sort_order", "display_name", "key")


def builtin_position(key, config=None):
    """The active position for built-in ``key`` (its own key or legacy key)."""
    from django.db.models import Q

    return (
        active_positions(config)
        .filter(Q(key=key) | Q(legacy_role_key=key))
        .order_by("sort_order", "pk")
        .first()
    )


def _builtin_flags(field, config=None):
    flags = dict.fromkeys(BUILTIN_KEYS, False)
    for position in active_positions(config).filter(**{field: True}):
        key = position.legacy_role_key or position.key
        if key in flags:
            flags[key] = True
    return flags


def scheduled_builtin_roles(config=None):
    """``{built-in key: scheduled?}`` for the five built-in positions."""
    return _builtin_flags("is_scheduled", config)


def hole_builtin_roles(config=None):
    """``{built-in key: shown as a hole?}`` for the five built-in positions."""
    return _builtin_flags("shown_as_hole", config)


def position_capacities(config=None):
    """``{position key: capacity}`` for the active positions (default 1)."""
    capacities = {}
    for position in active_positions(config):
        key = position.legacy_role_key or position.key
        capacities.setdefault(key, position.capacity or 1)
        capacities.setdefault(position.key, position.capacity or 1)
    return capacities


def position_capacity(key, config=None) -> int:
    """How many people can fill position ``key`` on one day."""
    return position_capacities(config).get(key, 1)


def has_open_place(assignment, key, config=None, capacities=None) -> bool:
    """Whether position ``key`` on ``assignment`` has a place left."""
    capacities = capacities if capacities is not None else position_capacities(config)
    return assignment.filled_count(key) < capacities.get(key, 1)


def is_position_scheduled(key, config=None):
    return scheduled_builtin_roles(config).get(key, False)


def required_position_keys(config=None):
    """Keys (legacy key for built-ins) of the positions required for ops.

    Without a Site Configuration, the built-in defaults apply.
    """
    if _config(config) is None:
        return [row[0] for row in BUILTIN_POSITIONS if row[4]]
    return [
        position.legacy_role_key or position.key
        for position in active_positions(config).filter(required_for_operations=True)
    ]


# Positions in the order emails and calendars list a day's crew; positions a
# club adds come after these, in roster order.
CREW_ORDER = (
    "duty_officer",
    "assistant_duty_officer",
    "instructor",
    "towpilot",
    "commercial_pilot",
)

# Title for the surge place (second member) of a surge position.
SURGE_TITLE_KEYS = {"instructor": "surge_instructor", "towpilot": "surge_towpilot"}


# Logsheet crew field -> (roster position, place): place 0 is the
# position's first member, place 1 its surge place.
LOGSHEET_CREW_POSITIONS = {
    "duty_officer": ("duty_officer", 0),
    "assistant_duty_officer": ("assistant_duty_officer", 0),
    "duty_instructor": ("instructor", 0),
    "surge_instructor": ("instructor", 1),
    "tow_pilot": ("towpilot", 0),
    "surge_tow_pilot": ("towpilot", 1),
}


def logsheet_crew_initial(assignment):
    """``{logsheet crew field: member id or None}`` from a duty day's crew."""
    initial = {}
    for field, (key, place) in LOGSHEET_CREW_POSITIONS.items():
        members = assignment.members_for(key) if assignment else []
        initial[field] = members[place].pk if len(members) > place else None
    return initial


def is_builtin_alias(legacy_key, role_key) -> bool:
    """Whether a position ``role_key`` stands in for built-in ``legacy_key``.

    A club position with a legacy key (e.g. "tow_am" for "towpilot") also
    fills the built-in position it maps to.
    """
    return bool(legacy_key) and legacy_key != role_key and legacy_key in CREW_ORDER


def position_titles(config=None):
    """``{position key: title}`` for every position a day's crew can fill.

    Built-in positions (and the surge places, keyed ``surge_instructor`` and
    ``surge_towpilot``) use the club's Site Configuration titles; positions
    the club added use their display name.
    """
    from siteconfig.utils import get_role_title

    titles = {key: get_role_title(key) for key in CREW_ORDER}
    titles.update({key: get_role_title(key) for key in SURGE_TITLE_KEYS.values()})
    for position in active_positions(config):
        key = position.legacy_role_key or position.key
        if key not in titles:
            titles[position.key] = position.display_name
    return titles


def ordered_crew(assignment, titles=None, order=CREW_ORDER):
    """``[(position key, title, member)]`` for a day's filled places.

    A position with several members appears once per member; the surge
    place (second member) of Instructor and Tow Pilot carries the surge
    title.

    Listed in ``order``, then the club's other positions in roster order.
    """
    titles = titles if titles is not None else position_titles()
    crew = assignment.crew_lists()
    order = list(order) + [
        key
        for key in titles
        if key not in order and key not in SURGE_TITLE_KEYS.values()
    ]
    order += sorted(key for key in crew if key not in order)
    listed = []
    for key in order:
        for place, member in enumerate(crew.get(key, ())):
            title_key = SURGE_TITLE_KEYS.get(key) if place == 1 else key
            title = titles.get(title_key) or titles.get(key)
            listed.append((key, title or key.replace("_", " ").title(), member))
    return listed


def required_position_titles(config=None):
    """Display names of the positions required for ops, in roster order.

    Built-in positions use the club's Site Configuration title (e.g. a club
    that calls its duty officer "Field Manager"). Without a Site
    Configuration, the built-in defaults apply.
    """
    from siteconfig.utils import get_role_title

    if _config(config) is None:
        return [get_role_title(row[0]) for row in BUILTIN_POSITIONS if row[4]]
    titles = []
    for position in active_positions(config).filter(required_for_operations=True):
        key = position.legacy_role_key or position.key
        if key in BUILTIN_KEYS:
            titles.append(get_role_title(key) or position.display_name)
        else:
            titles.append(position.display_name)
    return titles


def is_position_required(key, config=None):
    return key in required_position_keys(config)


def position_filled(assignment, key):
    """Whether ``assignment`` has someone in position ``key``."""
    return assignment.member_for(key) is not None


def minimum_crew_present(assignment, config=None) -> bool:
    """Whether every position required for operations is filled.

    False when no position is required: such a day is never confirmed
    automatically.
    """
    required = required_position_keys(config)
    crew = assignment.crew()
    return bool(required) and all(key in crew for key in required)


def ensure_builtin_positions(config):
    """Create any missing built-in position for ``config`` with defaults.

    New positions are not scheduled; the club chooses what to schedule.
    """
    from django.db.models import Q

    from duty_roster.models import DutyRoleDefinition
    from members.roles import builtin_role

    if config is None or not config.pk:
        return
    for order, (key, name, title_field, hole, required) in enumerate(
        BUILTIN_POSITIONS, start=1
    ):
        exists = DutyRoleDefinition.objects.filter(
            Q(key=key) | Q(legacy_role_key=key), site_configuration=config
        ).exists()
        if exists:
            continue
        DutyRoleDefinition.objects.create(
            site_configuration=config,
            key=key,
            display_name=getattr(config, title_field, "") or name,
            role=builtin_role(key),
            legacy_role_key=key,
            sort_order=order * 10,
            is_active=True,
            is_scheduled=False,
            shown_as_hole=hole,
            required_for_operations=required,
        )


def set_scheduled(config, **scheduled):
    """Set which built-in positions are scheduled, e.g. ``towpilot=True``."""
    for key, value in scheduled.items():
        position = builtin_position(key, config)
        if position is None:
            raise ValueError(f"No active roster position for {key!r}.")
        if position.is_scheduled != bool(value):
            position.is_scheduled = bool(value)
            position.save(update_fields=["is_scheduled", "updated_at"])

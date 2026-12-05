"""Whether a club's roster uses its configured roster positions.

A club that has active roster positions (DutyRoleDefinition rows) schedules
those positions, each filled from its role's eligible holders. A club with
none schedules the built-in positions chosen by the ``schedule_*`` switches
in Site Configuration. Either way, eligibility comes from roles; there is no
separate switch.
"""


def roster_positions_enabled(config) -> bool:
    """Return True when ``config`` has at least one active roster position."""
    if not config or not getattr(config, "pk", None):
        return False
    cached = getattr(config, "_roster_positions_enabled", None)
    if cached is not None:
        return cached
    from duty_roster.models import DutyRoleDefinition

    enabled = DutyRoleDefinition.objects.filter(
        site_configuration_id=config.pk, is_active=True
    ).exists()
    config._roster_positions_enabled = enabled
    return enabled


def clear_roster_positions_cache(config) -> None:
    if config is not None:
        config.__dict__.pop("_roster_positions_enabled", None)

"""Roster positions say how they take part in a duty day.

Adds Scheduled, Shown as a hole and Required for operations, and gives every
club a position for each built-in role, with settings that reproduce what
used to be fixed in code or set by the Site Configuration Schedule switches:

- Scheduled: the club's Schedule switch for that role. A club that already
  scheduled its own positions keeps scheduling only those.
- Shown as a hole: instructor, tow pilot, duty officer, assistant duty
  officer and commercial pilot (whose hole is still only offered while the
  club runs commercial-ride duty).
- Required for operations: tow pilot and duty officer.

A club position already mapped to a built-in role gets that role's hole and
required settings instead of a second position.
"""

from django.db import migrations, models
from django.db.models import Q

BUILTIN = (
    # key, default name, title field, Schedule switch, hole, required
    (
        "instructor",
        "Instructor",
        "instructor_title",
        "schedule_instructors",
        True,
        False,
    ),
    ("towpilot", "Tow Pilot", "towpilot_title", "schedule_tow_pilots", True, True),
    (
        "duty_officer",
        "Duty Officer",
        "duty_officer_title",
        "schedule_duty_officers",
        True,
        True,
    ),
    (
        "assistant_duty_officer",
        "Assistant Duty Officer",
        "assistant_duty_officer_title",
        "schedule_assistant_duty_officers",
        True,
        False,
    ),
    (
        "commercial_pilot",
        "Commercial Pilot",
        "commercial_pilot_title",
        "schedule_commercial_pilots",
        True,
        False,
    ),
)


def create_builtin_positions(apps, schema_editor):
    db = schema_editor.connection.alias
    SiteConfiguration = apps.get_model("siteconfig", "SiteConfiguration")
    DutyRoleDefinition = apps.get_model("duty_roster", "DutyRoleDefinition")
    Role = apps.get_model("members", "Role")

    for config in SiteConfiguration.objects.using(db).all():
        positions = DutyRoleDefinition.objects.using(db).filter(
            site_configuration=config
        )
        had_active = positions.filter(is_active=True).exists()
        for order, (key, name, title, switch, hole, required) in enumerate(
            BUILTIN, start=1
        ):
            existing = positions.filter(Q(key=key) | Q(legacy_role_key=key))
            if existing.exists():
                existing.update(shown_as_hole=hole, required_for_operations=required)
                continue
            DutyRoleDefinition.objects.using(db).create(
                site_configuration=config,
                key=key,
                display_name=getattr(config, title, "") or name,
                role=Role.objects.using(db).get_or_create(
                    key=key, defaults={"name": name, "is_builtin": True}
                )[0],
                legacy_role_key=key,
                sort_order=order * 10,
                is_active=True,
                is_scheduled=bool(getattr(config, switch, False)) and not had_active,
                shown_as_hole=hole,
                required_for_operations=required,
            )


def restore_schedule_switches(apps, schema_editor):
    """Reversed: set each Schedule switch from its built-in position."""
    db = schema_editor.connection.alias
    SiteConfiguration = apps.get_model("siteconfig", "SiteConfiguration")
    DutyRoleDefinition = apps.get_model("duty_roster", "DutyRoleDefinition")
    for config in SiteConfiguration.objects.using(db).all():
        changed = []
        for key, _name, _title, switch, _hole, _required in BUILTIN:
            scheduled = (
                DutyRoleDefinition.objects.using(db)
                .filter(
                    Q(key=key) | Q(legacy_role_key=key),
                    site_configuration=config,
                    is_active=True,
                    is_scheduled=True,
                )
                .exists()
            )
            setattr(config, switch, scheduled)
            changed.append(switch)
        config.save(update_fields=changed)


class Migration(migrations.Migration):

    dependencies = [
        ("duty_roster", "0020_roster_positions_use_roles"),
        ("siteconfig", "0065_remove_duty_roster_announcement"),
        ("members", "0072_admin_access_is_not_a_permission"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="dutyroledefinition",
            options={
                "ordering": ["sort_order", "display_name"],
                "verbose_name": "Roster position",
                "verbose_name_plural": "Roster positions",
            },
        ),
        migrations.AddField(
            model_name="dutyroledefinition",
            name="is_scheduled",
            field=models.BooleanField(
                default=True,
                help_text="The roster generator fills this position ahead of time.",
                verbose_name="Scheduled",
            ),
        ),
        migrations.AddField(
            model_name="dutyroledefinition",
            name="shown_as_hole",
            field=models.BooleanField(
                default=False,
                help_text=(
                    "When empty on a duty day, eligible members can volunteer for "
                    "it from the calendar. Built-in positions only for now."
                ),
                verbose_name="Shown as a hole",
            ),
        ),
        migrations.AddField(
            model_name="dutyroledefinition",
            name="required_for_operations",
            field=models.BooleanField(
                default=False,
                help_text=(
                    "An ad-hoc day is confirmed only when every required position "
                    "is filled; swap requests for it are treated as critical."
                ),
                verbose_name="Required for operations",
            ),
        ),
        migrations.RunPython(create_builtin_positions, restore_schedule_switches),
    ]

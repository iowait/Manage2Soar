"""Remove the "Enable Dynamic Duty Roles" switch.

A club now uses its roster positions whenever it has active ones. To keep
each club's roster exactly as it was, positions of a club that had the
switch off are set inactive before the switch is dropped.
"""

from django.db import migrations


def deactivate_positions_where_switch_was_off(apps, schema_editor):
    SiteConfiguration = apps.get_model("siteconfig", "SiteConfiguration")
    DutyRoleDefinition = apps.get_model("duty_roster", "DutyRoleDefinition")
    db = schema_editor.connection.alias
    off_ids = list(
        SiteConfiguration.objects.using(db)
        .filter(enable_dynamic_duty_roles=False)
        .values_list("pk", flat=True)
    )
    DutyRoleDefinition.objects.using(db).filter(
        site_configuration_id__in=off_ids, is_active=True
    ).update(is_active=False)


def switch_on_where_positions_are_active(apps, schema_editor):
    SiteConfiguration = apps.get_model("siteconfig", "SiteConfiguration")
    DutyRoleDefinition = apps.get_model("duty_roster", "DutyRoleDefinition")
    db = schema_editor.connection.alias
    active_ids = set(
        DutyRoleDefinition.objects.using(db)
        .filter(is_active=True)
        .values_list("site_configuration_id", flat=True)
    )
    SiteConfiguration.objects.using(db).filter(pk__in=active_ids).update(
        enable_dynamic_duty_roles=True
    )


class Migration(migrations.Migration):

    dependencies = [
        ("siteconfig", "0063_profile_qualifications_self_service"),
        ("duty_roster", "0020_roster_positions_use_roles"),
    ]

    # Reversed, the field comes back first, then active positions switch it on.
    operations = [
        migrations.RunPython(
            deactivate_positions_where_switch_was_off,
            switch_on_where_positions_are_active,
        ),
        migrations.RemoveField(
            model_name="siteconfiguration",
            name="enable_dynamic_duty_roles",
        ),
    ]

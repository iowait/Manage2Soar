"""Remove the five Schedule switches.

Whether a built-in position is scheduled is now its roster position's
Scheduled setting (copied from these switches by duty_roster 0021).
"""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("siteconfig", "0065_remove_duty_roster_announcement"),
        ("duty_roster", "0021_roster_position_lineup_settings"),
    ]

    operations = [
        migrations.RemoveField(model_name="siteconfiguration", name=name)
        for name in (
            "schedule_instructors",
            "schedule_tow_pilots",
            "schedule_duty_officers",
            "schedule_assistant_duty_officers",
            "schedule_commercial_pilots",
        )
    ]

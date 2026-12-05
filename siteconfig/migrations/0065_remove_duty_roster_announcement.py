"""Remove the deprecated plain-text duty roster announcement.

Nothing has displayed it since the Duty Roster Message replaced it (Issue
#551). Before the column goes, any text still in it is copied into the Duty
Roster Message, but only when no message exists yet, so nothing typed is lost.
"""

from django.db import migrations
from django.utils.html import escape, linebreaks


def copy_announcement_to_roster_message(apps, schema_editor):
    db = schema_editor.connection.alias
    SiteConfiguration = apps.get_model("siteconfig", "SiteConfiguration")
    DutyRosterMessage = apps.get_model("duty_roster", "DutyRosterMessage")

    text = (
        SiteConfiguration.objects.using(db)
        .exclude(duty_roster_announcement="")
        .values_list("duty_roster_announcement", flat=True)
        .first()
    )
    if not text or not text.strip():
        return
    if DutyRosterMessage.objects.using(db).exclude(content="").exists():
        return
    message = DutyRosterMessage.objects.using(db).first() or DutyRosterMessage(pk=1)
    message.content = linebreaks(escape(text.strip()))
    message.is_active = True
    message.save(using=db)


class Migration(migrations.Migration):

    dependencies = [
        ("siteconfig", "0064_remove_enable_dynamic_duty_roles"),
        ("duty_roster", "0020_roster_positions_use_roles"),
    ]

    operations = [
        migrations.RunPython(
            copy_announcement_to_roster_message, migrations.RunPython.noop
        ),
        migrations.RemoveField(
            model_name="siteconfiguration",
            name="duty_roster_announcement",
        ),
    ]

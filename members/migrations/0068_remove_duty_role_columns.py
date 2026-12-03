"""Drop the duty checkbox columns; roles keep their own holder lists now."""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("members", "0067_duty_checkboxes_to_roles")]

    operations = [
        migrations.RemoveField(
            model_name="member",
            name="assistant_duty_officer",
        ),
        migrations.RemoveField(
            model_name="member",
            name="duty_officer",
        ),
        migrations.RemoveField(
            model_name="member",
            name="instructor",
        ),
        migrations.RemoveField(
            model_name="member",
            name="towpilot",
        ),
    ]

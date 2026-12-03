"""Roles get a joining rule like groups: managers assign / members ask / open."""

from django.db import migrations, models


def forwards(apps, schema_editor):
    Role = apps.get_model("members", "Role")
    Role.objects.filter(self_assignable=True).update(join_policy="open")


def backwards(apps, schema_editor):
    Role = apps.get_model("members", "Role")
    Role.objects.filter(join_policy="open").update(self_assignable=True)


class Migration(migrations.Migration):

    dependencies = [
        ("members", "0069_move_qualifications"),
    ]

    operations = [
        migrations.AddField(
            model_name="role",
            name="join_policy",
            field=models.CharField(
                choices=[
                    ("admin", "Managers assign it"),
                    ("request", "Members ask; a manager approves"),
                    ("open", "Members take it on themselves"),
                ],
                default="admin",
                help_text=(
                    "How a member comes to hold this role from their profile "
                    "page. Either way, a member must hold every required "
                    "qualification first. A role that grants permissions "
                    "cannot be taken on by members themselves."
                ),
                max_length=10,
                verbose_name="who may take it on",
            ),
        ),
        migrations.RunPython(forwards, backwards),
        migrations.RemoveField(model_name="role", name="self_assignable"),
    ]

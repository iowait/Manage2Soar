from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("members", "0059_backfill_missing_role_assignment_events")]

    operations = [
        migrations.AddField(
            model_name="rolemetadata",
            name="kind",
            field=models.CharField(
                choices=[("office", "Office"), ("list", "List of people")],
                default="list",
                help_text="A label for sorting and display only; any group can be either.",
                max_length=10,
            ),
        ),
        migrations.AddField(
            model_name="rolemetadata",
            name="show_badge",
            field=models.BooleanField(
                default=False,
                help_text="Show a badge for this group on members' profiles.",
            ),
        ),
        migrations.AddField(
            model_name="rolemetadata",
            name="badge_label",
            field=models.CharField(
                blank=True,
                help_text="Badge text. Leave blank to use the display name.",
                max_length=60,
            ),
        ),
        migrations.AddField(
            model_name="rolemetadata",
            name="badge_icon",
            field=models.CharField(
                blank=True,
                help_text="Bootstrap icon name, for example bi-person-badge.",
                max_length=40,
            ),
        ),
        migrations.AddField(
            model_name="rolemetadata",
            name="badge_class",
            field=models.CharField(
                blank=True,
                default="bg-secondary",
                help_text="Bootstrap badge classes, for example bg-danger.",
                max_length=60,
            ),
        ),
    ]

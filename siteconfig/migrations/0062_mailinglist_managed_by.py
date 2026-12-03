from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("siteconfig", "0061_merge_20261116_2317"),
    ]

    operations = [
        migrations.AddField(
            model_name="mailinglist",
            name="managed_by",
            field=models.CharField(
                blank=True,
                db_default="",
                default="",
                editable=False,
                help_text=(
                    "Set when a group keeps this list (for example group:campers); "
                    "its audience follows the group's settings."
                ),
                max_length=110,
            ),
        ),
    ]

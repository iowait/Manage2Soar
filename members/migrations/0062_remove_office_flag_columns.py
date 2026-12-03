from django.db import migrations

OFFICE_FLAGS = (
    "director",
    "member_manager",
    "rostermeister",
    "safety_officer",
    "secretary",
    "stats_monger",
    "treasurer",
    "webmaster",
)


class Migration(migrations.Migration):
    dependencies = [("members", "0061_office_flags_to_group_membership")]

    operations = [
        migrations.RemoveField(model_name="member", name=flag) for flag in OFFICE_FLAGS
    ]

# Joins the parent project's unique-email migration (0060_unique_member_emails)
# with this fork's roles and groups redesign (0060-0072), and records the
# combined Member manager: members.models.MemberManager (roles and offices on
# create) now builds on members.managers.MemberManager (email spelling kept).

from django.db import migrations

import members.models


class Migration(migrations.Migration):

    dependencies = [
        ("members", "0060_unique_member_emails"),
        ("members", "0072_admin_access_is_not_a_permission"),
    ]

    operations = [
        migrations.AlterModelManagers(
            name="member",
            managers=[("objects", members.models.MemberManager())],
        ),
    ]

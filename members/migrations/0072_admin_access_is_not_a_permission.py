"""Admin access no longer counts as a permission; grant the real ones.

Several screens let any member with admin access (is_staff) in: seeing every
duty swap, editing the roster message, written-test administration and the
visiting pilots page. Those shortcuts are removed in the same release. So
that nobody loses anything, every group that has "Admin access" ticked when
this runs gets the permissions behind those screens.
"""

from django.db import migrations

import members.models

# permission -> (app_label, model) of its content type
GRANTS = {
    "duty_roster.view_all_swap_requests": ("duty_roster", "dutyswaprequest"),
    "duty_roster.can_edit_roster_message": ("duty_roster", "dutyassignment"),
    "knowledgetest.start_unassigned_written_test": (
        "knowledgetest",
        "writtentesttemplate",
    ),
    "knowledgetest.delete_any_written_test_attempt": (
        "knowledgetest",
        "writtentestattempt",
    ),
    "knowledgetest.view_recent_written_tests": (
        "knowledgetest",
        "writtentestattempt",
    ),
    "knowledgetest.delete_any_pending_written_test_assignment": (
        "knowledgetest",
        "writtentestassignment",
    ),
    "members.can_manage_visiting_pilots": ("members", "visitingpilotvisit"),
}

NAMES = {
    "view_all_swap_requests": "Can view all duty swap requests",
    "can_edit_roster_message": "Can edit roster message",
    "start_unassigned_written_test": "Can start an unassigned written test",
    "delete_any_written_test_attempt": "Can delete any written test attempt",
    "view_recent_written_tests": "Can view recent written tests",
    "delete_any_pending_written_test_assignment": (
        "Can delete any pending written test assignment"
    ),
    "can_manage_visiting_pilots": "Can manage visiting pilots",
}


def grant_to_admin_access_groups(apps, schema_editor):
    db = schema_editor.connection.alias
    ContentType = apps.get_model("contenttypes", "ContentType")
    Permission = apps.get_model("auth", "Permission")
    RoleMetadata = apps.get_model("members", "RoleMetadata")

    permissions = []
    for name, (app_label, model) in GRANTS.items():
        codename = name.split(".", 1)[1]
        content_type, _ = ContentType.objects.using(db).get_or_create(
            app_label=app_label, model=model
        )
        permission, _ = Permission.objects.using(db).get_or_create(
            content_type=content_type,
            codename=codename,
            defaults={"name": NAMES[codename]},
        )
        permissions.append(permission)

    for metadata in (
        RoleMetadata.objects.using(db).filter(admin_access=True).select_related("group")
    ):
        metadata.group.permissions.db_manager(db).add(*permissions)


class Migration(migrations.Migration):

    dependencies = [
        ("members", "0071_role_requests"),
        ("duty_roster", "0020_roster_positions_use_roles"),
        ("knowledgetest", "0009_test_preset_action_permissions"),
    ]

    operations = [
        # Recorded late: the member manager that accepts roles= and offices=.
        migrations.AlterModelManagers(
            name="member",
            managers=[("objects", members.models.MemberManager())],
        ),
        migrations.AlterModelOptions(
            name="visitingpilotvisit",
            options={
                "ordering": ["-visit_date", "-created_at"],
                "permissions": [
                    ("can_manage_visiting_pilots", "Can manage visiting pilots")
                ],
                "verbose_name": "Visiting Pilot Visit",
                "verbose_name_plural": "Visiting Pilot Visits",
            },
        ),
        migrations.RunPython(grant_to_admin_access_groups, migrations.RunPython.noop),
    ]

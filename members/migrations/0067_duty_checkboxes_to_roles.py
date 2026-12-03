"""Switch the duty checkboxes to roles, in one step.

1. Seed the built-in roles: Instructor, Tow Pilot, Duty Officer, Assistant
   Duty Officer and Commercial Pilot. None requires a rating yet and none
   can be self-assigned; the club configures both afterwards.
2. Every ticked duty checkbox puts the member on that role's list
   (source "migration", with history). Nobody gets Commercial Pilot.
3. The Instructor role carries the instructing permissions that Instructor
   Admins gave instructors through the old checkbox sync. Instructor Admins
   keeps only written-test administration and starts empty: its old
   checkbox-driven and other memberships are removed, with audit events.

Migration 0068 then drops the four checkbox columns.

Reversing restores the checkboxes from the role lists and the old
Instructor Admins set-up (its permissions and instructor memberships).
"""

from django.db import migrations

ROLES = (
    ("instructor", "Instructor", 10, "Instructor", "bi-mortarboard", "bg-primary"),
    ("towpilot", "Tow Pilot", 20, "Tow Pilot", "bi-airplane", "bg-success"),
    (
        "duty_officer",
        "Duty Officer",
        30,
        "Duty Officer",
        "bi-clipboard-check",
        "bg-warning text-dark",
    ),
    (
        "assistant_duty_officer",
        "Assistant Duty Officer",
        40,
        "Assistant Duty Officer",
        "bi-person-check",
        "bg-info",
    ),
    (
        "commercial_pilot",
        "Commercial Pilot",
        50,
        "Commercial Pilot",
        "bi-ticket-perforated",
        "bg-dark",
    ),
)
FLAG_ROLES = ("instructor", "towpilot", "duty_officer", "assistant_duty_officer")

# What Instructor Admins granted instructors before this migration.
INSTRUCTOR_ADMIN_PERMISSIONS = (
    "duty_roster.view_all_swap_requests",
    "duty_roster.can_manage_any_swap",
    "instructors.view_trainingrecord",
    "instructors.can_record_instruction",
    "instructors.can_assign_qualification",
    "instructors.can_bulk_assign_qualification",
    "instructors.can_export_training_record",
    "instructors.can_manage_ground_instruction",
    "knowledgetest.start_unassigned_written_test",
    "knowledgetest.delete_any_written_test_attempt",
    "knowledgetest.view_recent_written_tests",
    "knowledgetest.delete_any_pending_written_test_assignment",
)
# The Instructor role: instructing and syllabus editing. Instructor Admins
# keeps only written-test administration (every knowledgetest permission).
INSTRUCTOR_ROLE_PERMISSIONS = tuple(
    name for name in INSTRUCTOR_ADMIN_PERMISSIONS if name.startswith("instructors.")
) + tuple(
    f"instructors.{action}_{model}"
    for model in ("syllabusdocument", "traininglesson", "trainingphase")
    for action in ("add", "change", "delete", "view")
)
KEPT_APP_LABEL = "knowledgetest"


def _permissions(Permission, db, names):
    found = []
    for name in names:
        app_label, codename = name.split(".", 1)
        permission = (
            Permission.objects.using(db)
            .filter(content_type__app_label=app_label, codename=codename)
            .first()
        )
        if permission is not None:
            found.append(permission)
    return found


def _instructor_admins(Group, RoleMetadata, db):
    metadata = RoleMetadata.objects.using(db).filter(key="instructor_admins").first()
    if metadata is not None:
        return Group.objects.using(db).get(pk=metadata.group_id)
    return Group.objects.using(db).filter(name="Instructor Admins").first()


def forwards(apps, schema_editor):
    db = schema_editor.connection.alias
    Member = apps.get_model("members", "Member")
    Role = apps.get_model("members", "Role")
    RoleAssignment = apps.get_model("members", "RoleAssignment")
    RoleEvent = apps.get_model("members", "RoleAssignmentEvent")
    Group = apps.get_model("auth", "Group")
    Permission = apps.get_model("auth", "Permission")
    RoleMetadata = apps.get_model("members", "RoleMetadata")
    GroupAssignment = apps.get_model("members", "MemberRoleAssignment")
    GroupEvent = apps.get_model("members", "MemberRoleAssignmentEvent")

    roles = {}
    for key, name, sort_order, label, icon, css in ROLES:
        role, _ = Role.objects.using(db).get_or_create(
            key=key,
            defaults={
                "name": name,
                "is_builtin": True,
                "sort_order": sort_order,
                "badge_label": label,
                "badge_icon": icon,
                "badge_class": css,
            },
        )
        roles[key] = role
    roles["instructor"].permissions.add(
        *_permissions(Permission, db, INSTRUCTOR_ROLE_PERMISSIONS)
    )

    events = []
    for member in Member.objects.using(db).iterator():
        for flag in FLAG_ROLES:
            if not getattr(member, flag):
                continue
            _, created = RoleAssignment.objects.using(db).get_or_create(
                member_id=member.pk,
                role_id=roles[flag].pk,
                defaults={"source": "migration"},
            )
            if created:
                events.append(
                    RoleEvent(
                        member_id=member.pk,
                        member_username=member.username,
                        role_id=roles[flag].pk,
                        role_key=flag,
                        action="assigned",
                        source="migration",
                        note="From the old checkbox.",
                    )
                )
    RoleEvent.objects.using(db).bulk_create(events)

    group = _instructor_admins(Group, RoleMetadata, db)
    if group is None:
        return
    removed = list(group.permissions.exclude(content_type__app_label=KEPT_APP_LABEL))
    group.permissions.remove(*removed)
    group_events = []
    for row in GroupAssignment.objects.using(db).filter(group_id=group.pk):
        member = Member.objects.using(db).get(pk=row.member_id)
        group_events.append(
            GroupEvent(
                member_id=member.pk,
                member_id_snapshot=member.pk,
                member_username=member.username,
                group_id=group.pk,
                group_id_snapshot=group.pk,
                group_name=group.name,
                role_key="instructor_admins",
                action="revoke",
                actor_id=None,
                actor_id_snapshot=None,
                actor_username="",
                source=row.source,
                source_key=row.source_key,
            )
        )
    GroupEvent.objects.using(db).bulk_create(group_events)
    GroupAssignment.objects.using(db).filter(group_id=group.pk).delete()
    group.user_set.clear()


def backwards(apps, schema_editor):
    db = schema_editor.connection.alias
    Member = apps.get_model("members", "Member")
    Role = apps.get_model("members", "Role")
    RoleAssignment = apps.get_model("members", "RoleAssignment")
    Group = apps.get_model("auth", "Group")
    Permission = apps.get_model("auth", "Permission")
    RoleMetadata = apps.get_model("members", "RoleMetadata")
    GroupAssignment = apps.get_model("members", "MemberRoleAssignment")

    for flag in FLAG_ROLES:
        holder_ids = (
            RoleAssignment.objects.using(db)
            .filter(role__key=flag)
            .values_list("member_id", flat=True)
        )
        Member.objects.using(db).filter(pk__in=list(holder_ids)).update(**{flag: True})

    group = _instructor_admins(Group, RoleMetadata, db)
    if group is not None:
        group.permissions.add(
            *_permissions(Permission, db, INSTRUCTOR_ADMIN_PERMISSIONS),
            *_permissions(Permission, db, INSTRUCTOR_ROLE_PERMISSIONS),
        )
        for member in Member.objects.using(db).filter(instructor=True):
            GroupAssignment.objects.using(db).get_or_create(
                member_id=member.pk,
                group_id=group.pk,
                source="legacy",
                source_key="instructor",
            )
            member.groups.add(group.pk)

    RoleAssignment.objects.using(db).filter(source="migration").delete()
    Role.objects.using(db).filter(
        key__in=[key for key, *_rest in ROLES], holdings__isnull=True
    ).delete()


class Migration(migrations.Migration):
    dependencies = [("members", "0066_roles")]

    operations = [migrations.RunPython(forwards, backwards)]

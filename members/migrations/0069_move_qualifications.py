"""Move the qualification models from the instructors app to members.

State-only: the tables keep their names (instructors_*), so no data moves.
The content types are relabelled so existing permissions and grants keep
working under their new names (members.can_assign_qualification, ...).
Reversible.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

import utils.upload_entropy

MOVED = (
    "clubqualificationtype",
    "memberqualification",
    "qualificationpermissiongrant",
    "roleratingrequirement",
)


def _relabel(apps, schema_editor, old, new):
    ContentType = apps.get_model("contenttypes", "ContentType")
    Permission = apps.get_model("auth", "Permission")
    for model in MOVED:
        source = ContentType.objects.filter(app_label=old, model=model).first()
        if source is None:
            continue
        target = ContentType.objects.filter(app_label=new, model=model).first()
        if target is None:
            source.app_label = new
            source.save(update_fields=["app_label"])
            continue
        # Both exist (permissions were created under the new label already):
        # keep the target, move over any permission it lacks, drop the rest.
        existing = set(
            Permission.objects.filter(content_type=target).values_list(
                "codename", flat=True
            )
        )
        for permission in Permission.objects.filter(content_type=source):
            if permission.codename in existing:
                twin = Permission.objects.get(
                    content_type=target, codename=permission.codename
                )
                for group in permission.group_set.all():
                    group.permissions.add(twin)
                for user in permission.user_set.all():
                    user.user_permissions.add(twin)
                permission.delete()
            else:
                permission.content_type = target
                permission.save(update_fields=["content_type"])
        source.delete()


def forwards(apps, schema_editor):
    _relabel(apps, schema_editor, "instructors", "members")


def backwards(apps, schema_editor):
    _relabel(apps, schema_editor, "members", "instructors")


class Migration(migrations.Migration):

    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("members", "0068_remove_duty_role_columns"),
        ("instructors", "0011_role_rating_requirement"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.CreateModel(
                    name="ClubQualificationType",
                    fields=[
                        (
                            "id",
                            models.BigAutoField(
                                auto_created=True,
                                primary_key=True,
                                serialize=False,
                                verbose_name="ID",
                            ),
                        ),
                        ("code", models.CharField(max_length=30, unique=True)),
                        ("name", models.CharField(max_length=100)),
                        (
                            "icon",
                            models.ImageField(
                                blank=True,
                                null=True,
                                upload_to=utils.upload_entropy.upload_quals_icon,
                            ),
                        ),
                        (
                            "applies_to",
                            models.CharField(
                                choices=[
                                    ("student", "Student"),
                                    ("rated", "Rated"),
                                    ("both", "Both"),
                                ],
                                default="both",
                                max_length=10,
                            ),
                        ),
                        ("is_obsolete", models.BooleanField(default=False)),
                        ("tooltip", models.TextField(blank=True)),
                        (
                            "category",
                            models.CharField(
                                choices=[
                                    ("instruction", "Instruction"),
                                    ("glider", "Glider certificate"),
                                    ("towing", "Towing"),
                                    ("duty", "Duty"),
                                    ("safety", "Safety"),
                                    ("other", "Other"),
                                ],
                                default="other",
                                max_length=20,
                            ),
                        ),
                        (
                            "is_system_managed",
                            models.BooleanField(
                                default=False,
                                help_text="Kept up to date by the app (for example from a member's glider rating). Cannot be awarded or changed by hand.",
                            ),
                        ),
                        (
                            "glider_rating_value",
                            models.CharField(
                                blank=True,
                                help_text="For a system qualification: the member glider rating it mirrors, for example commercial.",
                                max_length=10,
                            ),
                        ),
                        (
                            "default_validity_months",
                            models.PositiveSmallIntegerField(
                                blank=True,
                                help_text="If set, a newly awarded qualification without an expiry date expires this many months after the award date.",
                                null=True,
                            ),
                        ),
                        (
                            "permission_group",
                            models.ForeignKey(
                                blank=True,
                                help_text="Optional opted-in Group whose explicit custom action permissions apply while qualified; standard add/change/delete/view permissions are not allowed.",
                                null=True,
                                on_delete=django.db.models.deletion.PROTECT,
                                related_name="qualification_types",
                                to="auth.group",
                            ),
                        ),
                    ],
                    options={
                        "verbose_name": "Club qualification type",
                        "verbose_name_plural": "Club qualification types",
                        "db_table": "instructors_clubqualificationtype",
                    },
                ),
                migrations.CreateModel(
                    name="MemberQualification",
                    fields=[
                        (
                            "id",
                            models.BigAutoField(
                                auto_created=True,
                                primary_key=True,
                                serialize=False,
                                verbose_name="ID",
                            ),
                        ),
                        ("is_qualified", models.BooleanField(default=True)),
                        ("date_awarded", models.DateField(blank=True, null=True)),
                        ("expiration_date", models.DateField(blank=True, null=True)),
                        ("notes", models.TextField(blank=True)),
                        ("imported", models.BooleanField(default=False)),
                        (
                            "instructor",
                            models.ForeignKey(
                                blank=True,
                                null=True,
                                on_delete=django.db.models.deletion.SET_NULL,
                                related_name="issued_quals",
                                to=settings.AUTH_USER_MODEL,
                            ),
                        ),
                        (
                            "member",
                            models.ForeignKey(
                                on_delete=django.db.models.deletion.CASCADE,
                                to=settings.AUTH_USER_MODEL,
                            ),
                        ),
                        (
                            "qualification",
                            models.ForeignKey(
                                on_delete=django.db.models.deletion.CASCADE,
                                to="members.clubqualificationtype",
                            ),
                        ),
                    ],
                    options={
                        "verbose_name": "Member qualification",
                        "verbose_name_plural": "Member qualifications",
                        "db_table": "instructors_memberqualification",
                        "unique_together": {("member", "qualification")},
                    },
                ),
                migrations.CreateModel(
                    name="QualificationPermissionGrant",
                    fields=[
                        (
                            "id",
                            models.BigAutoField(
                                auto_created=True,
                                primary_key=True,
                                serialize=False,
                                verbose_name="ID",
                            ),
                        ),
                        (
                            "group",
                            models.ForeignKey(
                                on_delete=django.db.models.deletion.CASCADE,
                                to="auth.group",
                            ),
                        ),
                        (
                            "permission",
                            models.ForeignKey(
                                on_delete=django.db.models.deletion.CASCADE,
                                to="auth.permission",
                            ),
                        ),
                    ],
                    options={
                        "db_table": "instructors_qualificationpermissiongrant",
                        "constraints": [
                            models.UniqueConstraint(
                                fields=("group", "permission"),
                                name="unique_qualification_permission_grant",
                            )
                        ],
                    },
                ),
                migrations.CreateModel(
                    name="RoleRatingRequirement",
                    fields=[
                        (
                            "id",
                            models.BigAutoField(
                                auto_created=True,
                                primary_key=True,
                                serialize=False,
                                verbose_name="ID",
                            ),
                        ),
                        (
                            "rating",
                            models.ForeignKey(
                                on_delete=django.db.models.deletion.PROTECT,
                                related_name="role_requirements",
                                to="members.clubqualificationtype",
                                verbose_name="qualification",
                            ),
                        ),
                        (
                            "role",
                            models.ForeignKey(
                                on_delete=django.db.models.deletion.CASCADE,
                                related_name="rating_requirements",
                                to="members.role",
                            ),
                        ),
                    ],
                    options={
                        "verbose_name": "Required qualification",
                        "verbose_name_plural": "Required qualifications",
                        "db_table": "instructors_roleratingrequirement",
                        "constraints": [
                            models.UniqueConstraint(
                                fields=("role", "rating"),
                                name="unique_role_rating_requirement",
                            )
                        ],
                    },
                ),
            ],
        ),
        migrations.RunPython(forwards, backwards),
    ]

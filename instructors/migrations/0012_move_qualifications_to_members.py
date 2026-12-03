"""The qualification models now live in the members app (state only)."""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("instructors", "0011_role_rating_requirement"),
        ("members", "0069_move_qualifications"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.DeleteModel(name="RoleRatingRequirement"),
                migrations.DeleteModel(name="QualificationPermissionGrant"),
                migrations.DeleteModel(name="MemberQualification"),
                migrations.DeleteModel(name="ClubQualificationType"),
            ],
        ),
    ]

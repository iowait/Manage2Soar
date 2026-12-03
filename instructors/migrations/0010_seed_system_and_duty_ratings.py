"""Seed system glider ratings and copy duty qualifications into ratings.

1. One system-managed rating per glider rating level (student, sport,
   transition, private, commercial). Each member gets the rating matching
   their current glider rating; the app keeps these in step afterwards.
2. Every duty qualification code becomes a rating (category "duty") and each
   member's duty qualification row is copied to a member rating. Existing
   member ratings with the same code are left as they are. The duty tables
   stay until roles go live.

Additive: reversing deletes only the rows this migration created.
"""

from django.db import migrations

SYSTEM_GLIDER_RATINGS = (
    ("student", "SYS-GLIDER-STUDENT", "Glider: Student"),
    ("sport", "SYS-GLIDER-SPORT", "Glider: Sport Pilot"),
    ("transition", "SYS-GLIDER-TRANSITION", "Glider: Transition"),
    ("private", "SYS-GLIDER-PRIVATE", "Glider: Private"),
    ("commercial", "SYS-GLIDER-COMMERCIAL", "Glider: Commercial"),
)
MIRROR_NOTE = "Kept in step with the member's glider rating."
DUTY_COPY_NOTE = "Copied from duty qualification."


def forwards(apps, schema_editor):
    db = schema_editor.connection.alias
    RatingType = apps.get_model("instructors", "ClubQualificationType")
    MemberRating = apps.get_model("instructors", "MemberQualification")
    Member = apps.get_model("members", "Member")
    DutyQualification = apps.get_model("duty_roster", "MemberDutyQualification")

    for value, code, name in SYSTEM_GLIDER_RATINGS:
        rating_type, created = RatingType.objects.using(db).get_or_create(
            code=code,
            defaults={
                "name": name,
                "category": "glider",
                "is_system_managed": True,
                "glider_rating_value": value,
                # Code that asks "is this a rated pilot?" reads applies_to.
                "applies_to": "student" if value == "student" else "rated",
            },
        )
        if not created and not rating_type.is_system_managed:
            raise RuntimeError(
                f"Rating code {code!r} already exists and is not system-managed; "
                "rename it before running this migration."
            )
        for member in Member.objects.using(db).filter(glider_rating=value):
            MemberRating.objects.using(db).get_or_create(
                member_id=member.pk,
                qualification_id=rating_type.pk,
                defaults={"is_qualified": True, "notes": MIRROR_NOTE},
            )

    for row in DutyQualification.objects.using(db).iterator():
        code = row.qualification_code[:30]
        rating_type, _ = RatingType.objects.using(db).get_or_create(
            code=code,
            defaults={
                "name": row.qualification_code.replace("_", " ")
                .replace("-", " ")
                .title()[:100],
                "category": "duty",
            },
        )
        MemberRating.objects.using(db).get_or_create(
            member_id=row.member_id,
            qualification_id=rating_type.pk,
            defaults={
                "is_qualified": row.is_qualified,
                "date_awarded": row.awarded_date,
                "expiration_date": row.expires_on,
                "notes": (row.notes or DUTY_COPY_NOTE)[:1000],
            },
        )


def backwards(apps, schema_editor):
    db = schema_editor.connection.alias
    RatingType = apps.get_model("instructors", "ClubQualificationType")
    MemberRating = apps.get_model("instructors", "MemberQualification")
    codes = [code for _value, code, _name in SYSTEM_GLIDER_RATINGS]
    MemberRating.objects.using(db).filter(qualification__code__in=codes).delete()
    RatingType.objects.using(db).filter(code__in=codes).delete()
    MemberRating.objects.using(db).filter(notes=DUTY_COPY_NOTE).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("instructors", "0009_rating_fields"),
        ("duty_roster", "0019_duty_swap_visibility_permission"),
        ("members", "0065_remove_member_tags"),
    ]

    operations = [migrations.RunPython(forwards, backwards)]

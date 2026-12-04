"""Roster positions are filled from roles; retire the duty qualification tables.

Each roster position (DutyRoleDefinition) gets a link to the role it is
filled from. Eligibility then comes from the role: its holders, with every
qualification the role requires current.

How each position is linked:

- No requirements, or one "legacy role flag" requirement and nothing else:
  linked to the role with that flag's key (else its legacy key, else its own
  key), when such a role exists.
- Any duty-qualification or glider-rating requirement, or more than one role
  flag: these rules were specific to the position, so the position gets a
  role of its own (managers assign it, no badge). Its required
  qualifications are the position's duty qualifications (as copied into
  club qualifications in instructors 0010) and glider ratings (the system
  glider qualifications). Its holders are the members who met the old rules
  when this runs, so the roster draws from the same people.

Then DutyQualificationRequirement and MemberDutyQualification are deleted.
Their member data was copied into member qualifications in instructors
0010. Reversing recreates the empty tables and unlinks the positions; roles
created here are kept.
"""

from django.db import migrations, models
import django.db.models.deletion
from django.db.models import Q
from django.utils import timezone

FLAG = "legacy_role_flag"
GLIDER = "legacy_glider_rating"
DUTY_QUAL = "member_duty_qualification"
NOTE = "Holder of roster position requirements when positions moved to roles."


def _unique_key(Role, base):
    base = base[:56] or "position"
    key, n = base, 2
    while Role.objects.filter(key=key).exists():
        key, n = f"{base}-{n}", n + 1
    return key


def _members_with_flag(apps, flag):
    """Members who held a former boolean flag: a role or an office group."""
    Member = apps.get_model("members", "Member")
    RoleAssignment = apps.get_model("members", "RoleAssignment")
    if apps.get_model("members", "Role").objects.filter(key=flag).exists():
        return set(
            RoleAssignment.objects.filter(role__key=flag).values_list(
                "member_id", flat=True
            )
        )
    return set(
        Member.objects.filter(groups__role_metadata__key=flag).values_list(
            "id", flat=True
        )
    )


def forwards(apps, schema_editor):
    Position = apps.get_model("duty_roster", "DutyRoleDefinition")
    Requirement = apps.get_model("duty_roster", "DutyQualificationRequirement")
    DutyQualification = apps.get_model("duty_roster", "MemberDutyQualification")
    Member = apps.get_model("members", "Member")
    Role = apps.get_model("members", "Role")
    RoleAssignment = apps.get_model("members", "RoleAssignment")
    RoleRequirement = apps.get_model("members", "RoleRatingRequirement")
    QualificationType = apps.get_model("members", "ClubQualificationType")
    today = timezone.localdate()

    for position in Position.objects.all():
        reqs = list(
            Requirement.objects.filter(role_definition=position, is_required=True)
        )
        flags = [r.requirement_value for r in reqs if r.requirement_type == FLAG]
        quals = [r.requirement_value for r in reqs if r.requirement_type == DUTY_QUAL]
        gliders = [r.requirement_value for r in reqs if r.requirement_type == GLIDER]

        if not quals and not gliders and len(flags) <= 1:
            key = flags[0] if flags else (position.legacy_role_key or position.key)
            role = Role.objects.filter(key=key).first()
            if role:
                position.role = role
                position.save(update_fields=["role"])
            continue

        # Rules specific to this position: give it a role of its own.
        role = Role.objects.create(
            key=_unique_key(Role, position.key),
            name=position.display_name[:100],
            description=(
                f"Fills the roster position {position.display_name}. Made "
                "from that position's eligibility rules."
            ),
            show_badge=False,
            sort_order=200,
        )
        rating_types = []
        for code in quals:
            rating_type, _ = QualificationType.objects.get_or_create(
                code=code[:30],
                defaults={
                    "name": code.replace("_", " ").replace("-", " ").title()[:100],
                    "category": "duty",
                },
            )
            rating_types.append(rating_type)
        for value in gliders:
            rating_type = QualificationType.objects.filter(
                code=f"SYS-GLIDER-{value.upper()}"
            ).first()
            if rating_type:
                rating_types.append(rating_type)
        for rating_type in {t.pk: t for t in rating_types}.values():
            RoleRequirement.objects.get_or_create(role=role, rating=rating_type)

        holders = set(Member.objects.values_list("id", flat=True))
        for flag in flags:
            holders &= _members_with_flag(apps, flag)
        for value in gliders:
            holders &= set(
                Member.objects.filter(glider_rating__iexact=value).values_list(
                    "id", flat=True
                )
            )
        for code in quals:
            holders &= set(
                DutyQualification.objects.filter(
                    qualification_code=code, is_qualified=True
                )
                .filter(Q(expires_on__isnull=True) | Q(expires_on__gte=today))
                .values_list("member_id", flat=True)
            )
        for member_id in holders:
            RoleAssignment.objects.get_or_create(
                member_id=member_id,
                role=role,
                defaults={"source": "migration", "notes": NOTE},
            )
        position.role = role
        position.save(update_fields=["role"])


class Migration(migrations.Migration):

    dependencies = [
        ("duty_roster", "0019_duty_swap_visibility_permission"),
        ("members", "0071_role_requests"),
        ("instructors", "0012_move_qualifications_to_members"),
    ]

    operations = [
        migrations.AddField(
            model_name="dutyroledefinition",
            name="role",
            field=models.ForeignKey(
                blank=True,
                help_text=(
                    "The role this position is filled from: members who hold "
                    "the role and have its required qualifications. Without "
                    "one, the position falls back to the role named by its "
                    "legacy key (or its own key)."
                ),
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="roster_positions",
                to="members.role",
            ),
        ),
        migrations.RunPython(forwards, migrations.RunPython.noop),
        migrations.DeleteModel(name="DutyQualificationRequirement"),
        migrations.DeleteModel(name="MemberDutyQualification"),
    ]

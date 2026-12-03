"""Keep system ratings in step with each member's glider rating.

A member's glider rating (student, private, commercial, ...) stays a single
field on the member because many screens read it. Each system-managed rating
type with a ``glider_rating_value`` mirrors it: the member holds that rating
exactly while their glider rating matches. These rows are written only here.
"""

from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone

from members.models import Member


def sync_glider_rating_ratings(member):
    from instructors.models import ClubQualificationType, MemberQualification

    if not member.pk:
        return
    system_types = ClubQualificationType.objects.filter(is_system_managed=True).exclude(
        glider_rating_value=""
    )
    held = {
        row.qualification_id: row
        for row in MemberQualification.objects.filter(
            member=member, qualification__in=system_types
        )
    }
    today = timezone.localdate()
    for rating_type in system_types:
        should_hold = member.glider_rating == rating_type.glider_rating_value
        row = held.get(rating_type.pk)
        if should_hold and (row is None or not row.is_qualified):
            row = row or MemberQualification(member=member, qualification=rating_type)
            row.is_qualified = True
            row.date_awarded = today
            row.expiration_date = None
            row.instructor = None
            row.notes = "Kept in step with the member's glider rating."
            row._system_write = True
            row.save()
        elif not should_hold and row is not None and row.is_qualified:
            row.is_qualified = False
            row._system_write = True
            row.save(update_fields=["is_qualified"])


@receiver(post_save, sender=Member, dispatch_uid="instructors.sync_glider_ratings")
def mirror_glider_rating(sender, instance, raw=False, update_fields=None, **kwargs):
    if raw:
        return
    if update_fields is not None and "glider_rating" not in update_fields:
        return
    sync_glider_rating_ratings(instance)


def _clear_role_requirements(*args, **kwargs):
    from members.roles import clear_requirements_cache

    clear_requirements_cache()


def _connect_requirement_cache_signals():
    from django.db.models.signals import post_delete

    from instructors.models import ClubQualificationType, RoleRatingRequirement
    from members.models import Role

    for model in (RoleRatingRequirement, Role, ClubQualificationType):
        post_save.connect(
            _clear_role_requirements,
            sender=model,
            dispatch_uid=f"roles.requirements.save.{model.__name__}",
        )
        post_delete.connect(
            _clear_role_requirements,
            sender=model,
            dispatch_uid=f"roles.requirements.delete.{model.__name__}",
        )


_connect_requirement_cache_signals()

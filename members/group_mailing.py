"""Mailing lists kept by groups.

When a group's settings have "has mailing list" ticked, the group keeps one
MailingList whose audience is the group's active members (``group:<key>``).
The list is marked ``managed_by = "group:<key>"``; unticking the setting
deactivates it rather than deleting it, so its address and history remain.
"""

from django.core.exceptions import ValidationError


def group_list_name(settings):
    return (settings.mailing_list_name or settings.key).strip().lower()


def managed_by_value(settings):
    return f"group:{settings.key}"


def validate_group_mailing_list(settings):
    """Raise ValidationError if the group's list cannot be created as named."""
    if not settings.has_mailing_list:
        return
    from siteconfig.models import MailingList

    name = group_list_name(settings)
    clash = (
        MailingList.objects.filter(name__iexact=name)
        .exclude(managed_by=managed_by_value(settings))
        .exists()
    )
    if clash:
        raise ValidationError(
            {
                "mailing_list_name": (
                    f"A mailing list named {name!r} already exists; choose "
                    "another name."
                )
            }
        )
    error = MailingList.name_error(name)
    if error:
        raise ValidationError({"mailing_list_name": error})


def sync_group_mailing_list(settings):
    """Create, update or deactivate the group's own mailing list."""
    from siteconfig.models import MailingList

    managed_by = managed_by_value(settings)
    existing = MailingList.objects.filter(managed_by=managed_by).first()
    if not settings.has_mailing_list:
        if existing is not None and existing.is_active:
            existing.is_active = False
            existing.save(update_fields=["is_active", "updated_at"])
        return existing

    mailing_list = existing or MailingList(managed_by=managed_by)
    mailing_list.name = group_list_name(settings)
    mailing_list.criteria = [managed_by]
    mailing_list.is_active = True
    if not mailing_list.description:
        mailing_list.description = f"Members of {settings.display_name}"
    mailing_list.full_clean()
    mailing_list.save()
    return mailing_list


def sync_role_mailing_list(role):
    """Create, update or deactivate a role's own list (eligible holders)."""
    from siteconfig.models import MailingList

    managed_by = f"memberrole:{role.key}"
    existing = MailingList.objects.filter(managed_by=managed_by).first()
    if not role.has_mailing_list:
        if existing is not None and existing.is_active:
            existing.is_active = False
            existing.save(update_fields=["is_active", "updated_at"])
        return existing
    name = (role.mailing_list_name or role.key.replace("_", "-")).strip().lower()
    error = MailingList.name_error(name)
    if not error and (
        MailingList.objects.filter(name__iexact=name)
        .exclude(managed_by=managed_by)
        .exists()
    ):
        error = f"A mailing list named {name!r} already exists; choose another name."
    if error:
        raise ValidationError({"mailing_list_name": error})
    mailing_list = existing or MailingList(managed_by=managed_by)
    mailing_list.name = name
    mailing_list.criteria = [managed_by]
    mailing_list.is_active = True
    if not mailing_list.description:
        mailing_list.description = f"{role.name} (eligible holders)"
    mailing_list.full_clean()
    mailing_list.save()
    return mailing_list

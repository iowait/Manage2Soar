import logging
import os
from datetime import date
from typing import Any, cast

from django.conf import settings
from django.contrib.auth.models import AbstractUser, Group
from django.core.exceptions import ValidationError
from django.db import models, router, transaction
from django.db.models import Q, Value
from django.db.models.functions import Lower, NullIf
from tinymce.models import HTMLField

from members.constants.locations import US_STATE_CHOICES
from members.constants.membership import MEMBERSHIP_STATUS_CHOICES
from members.email_identity import (
    EMAIL_WHITESPACE,
    TrimEmail,
    canonical_email,
    normalize_email,
    validate_email_available,
)
from utils.upload_entropy import (
    upload_badge_image,
    upload_biography,
    upload_profile_photo,
    upload_profile_photo_medium,
    upload_profile_photo_small,
    upload_quals_icon,
)

from .managers import MemberManager as EmailMemberManager
from .role_audit import get_actor, internal_group_write_scope

# Membership application models are in models_applications.py to avoid circular imports
from .utils.avatar_generator import generate_identicon

logger = logging.getLogger(__name__)


def _reconcile_saved_member(member_id, using):
    """Reconcile one member using the saved status on the same database."""
    from members.services.status_role_reconciliation import reconcile_member

    member = Member.objects.using(using).filter(pk=member_id).first()
    if member is not None:
        reconcile_member(member, using=using)


def get_membership_status_choices():
    """
    Get membership status choices dynamically from the MembershipStatus model.
    Falls back to hardcoded choices during migrations or if MembershipStatus doesn't exist.
    """
    try:
        from siteconfig.models import MembershipStatus

        return MembershipStatus.get_all_status_choices()
    except (ImportError, Exception):
        # Fallback to hardcoded choices during migrations or if table doesn't exist
        return MEMBERSHIP_STATUS_CHOICES


# Kept for migrations/0001_initial.py. New biography uploads use
# utils.upload_entropy.upload_biography and member-ID-based paths.
def biography_upload_path(instance, filename):
    return f"biography/{instance.member.username}/{filename}"


class Biography(models.Model):
    member = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    content = HTMLField(blank=True, null=True)
    uploaded_image = models.ImageField(
        upload_to=upload_biography, blank=True, null=True
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "Biographies"

    def __str__(self):
        return f"Biography of {self.member.get_full_name()}"


class RoleMetadata(models.Model):
    """Stable, user-facing metadata for a Django authentication Group."""

    group = models.OneToOneField(
        Group,
        on_delete=models.CASCADE,
        related_name="role_metadata",
    )
    key = models.CharField(max_length=100, unique=True)
    display_name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    is_builtin = models.BooleanField(default=False)
    is_protected = models.BooleanField(default=False)
    is_system_managed = models.BooleanField(default=False)
    is_assignable = models.BooleanField(default=True)
    mailing_list_eligible = models.BooleanField(default=False)
    admin_access = models.BooleanField(
        default=False,
        help_text=(
            "Allow members with this role to enter and see the administrative "
            "site. This does not grant model or application permissions."
        ),
    )
    qualification_permission_bundle = models.BooleanField(
        default=False,
        help_text=(
            "Allow this Group to be selected as a permission bundle for a "
            "current member qualification."
        ),
    )
    sort_order = models.PositiveIntegerField(default=0)

    KIND_OFFICE = "office"
    KIND_LIST = "list"
    KIND_CHOICES = (
        (KIND_OFFICE, "Office"),
        (KIND_LIST, "List of people"),
    )
    kind = models.CharField(
        max_length=10,
        choices=KIND_CHOICES,
        default=KIND_LIST,
        help_text="A label for sorting and display only; any group can be either.",
    )
    show_badge = models.BooleanField(
        default=False,
        help_text="Show a badge for this group on members' profiles.",
    )
    badge_label = models.CharField(
        max_length=60,
        blank=True,
        help_text="Badge text. Leave blank to use the display name.",
    )
    badge_icon = models.CharField(
        max_length=40,
        blank=True,
        help_text="Bootstrap icon name, for example bi-person-badge.",
    )
    badge_class = models.CharField(
        max_length=60,
        blank=True,
        default="bg-secondary",
        help_text="Bootstrap badge classes, for example bg-danger.",
    )

    JOIN_ADMIN = "admin"
    JOIN_REQUEST = "request"
    JOIN_OPEN = "open"
    JOIN_POLICY_CHOICES = (
        (JOIN_ADMIN, "Managers add members"),
        (JOIN_REQUEST, "Members ask; a manager approves"),
        (JOIN_OPEN, "Members join and leave themselves"),
    )
    join_policy = models.CharField(
        max_length=10,
        choices=JOIN_POLICY_CHOICES,
        default=JOIN_ADMIN,
        help_text=(
            "Who can add members. Self-service joining is only allowed for "
            "groups with no permissions and no admin access."
        ),
    )
    manager_group = models.ForeignKey(
        Group,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="managed_group_settings",
        help_text="Members of this group manage this group's members and requests.",
    )
    managers = models.ManyToManyField(
        "Member",
        blank=True,
        related_name="managed_group_settings",
        help_text="Individual members who manage this group's members and requests.",
    )
    has_mailing_list = models.BooleanField(
        default=False,
        help_text="Keep a mailing list of this group's active members.",
    )
    mailing_list_name = models.CharField(
        max_length=100,
        blank=True,
        help_text="List address local part, for example campers. Defaults to the key.",
    )

    class Meta:
        ordering = ("sort_order", "display_name", "pk")

    @property
    def is_self_service(self):
        return self.join_policy in (self.JOIN_REQUEST, self.JOIN_OPEN)

    def __str__(self):
        return self.display_name

    def clean(self):
        super().clean()
        if self.pk:
            using = self._state.db or router.db_for_read(type(self), instance=self)
            persisted_key = (
                type(self)
                .objects.using(using)
                .filter(pk=self.pk)
                .values_list("key", flat=True)
                .first()
            )
            if persisted_key is not None and persisted_key != self.key:
                raise ValidationError(
                    {"key": "Role keys are stable and cannot be changed."}
                )
        if self.is_self_service:
            if self.admin_access:
                raise ValidationError(
                    {
                        "join_policy": (
                            "Groups with admin access must be managed by their "
                            "managers; members cannot join them themselves."
                        )
                    }
                )
            if self.group_id and self.group.permissions.exists():
                raise ValidationError(
                    {
                        "join_policy": (
                            "Groups that grant permissions must be managed by "
                            "their managers; members cannot join them themselves."
                        )
                    }
                )
        if self.manager_group_id and self.manager_group_id == self.group_id:
            raise ValidationError(
                {"manager_group": "A group cannot be its own manager group."}
            )
        from members.group_mailing import validate_group_mailing_list

        validate_group_mailing_list(self)
        if self.qualification_permission_bundle and (
            self.is_protected or self.is_system_managed or self.is_builtin
        ):
            raise ValidationError(
                {
                    "qualification_permission_bundle": (
                        "Protected, system-managed, and built-in roles cannot "
                        "be qualification permission bundles."
                    )
                }
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        using = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            result = super().save(*args, **kwargs)
            from members.group_mailing import sync_group_mailing_list

            sync_group_mailing_list(self)
        return result


class MemberRoleAssignmentQuerySet(models.QuerySet):
    """Require the provenance service for bulk mutations."""

    _ALLOWED_FK_CLEARS = {"actor"}

    def bulk_create(self, objs, *args, **kwargs):
        raise ValidationError(
            "Use set_manual_role() or the role-assignment service to create "
            "provenance rows."
        )

    def bulk_update(self, objs, fields, *args, **kwargs):
        raise ValidationError(
            "Role assignment provenance rows are immutable; use the "
            "role-assignment service."
        )

    def update(self, **kwargs):
        # Django's deletion collector clears ``SET_NULL`` foreign keys through
        # a queryset update.  Permit only that exact operation so deleting a
        # granting Member does not abort; provenance and timestamps stay fixed.
        if (
            kwargs
            and set(kwargs) <= self._ALLOWED_FK_CLEARS
            and all(value is None for value in kwargs.values())
        ):
            return super().update(**kwargs)
        raise ValidationError(
            "Role assignment provenance rows are immutable; use the "
            "role-assignment service."
        )


class MemberRoleAssignment(models.Model):
    """An auditable reason a member belongs to an auth Group."""

    SOURCE_CHOICES = (
        ("manual", "Manual"),
        ("status", "Status"),
        ("legacy", "Legacy role flag"),
    )

    member = models.ForeignKey(
        "Member", on_delete=models.CASCADE, related_name="role_assignments"
    )
    group = models.ForeignKey(
        Group, on_delete=models.CASCADE, related_name="member_role_assignments"
    )
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES)
    source_key = models.CharField(max_length=201)
    actor = models.ForeignKey(
        "Member",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="role_assignments_made",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = MemberRoleAssignmentQuerySet.as_manager()

    class Meta:
        default_permissions = ()
        # Keep the immutability guard on related-object and generic ORM access
        # too; ``_base_manager`` would otherwise bypass it.
        base_manager_name = "objects"
        constraints = [
            models.UniqueConstraint(
                fields=("member", "group", "source", "source_key"),
                name="unique_member_role_assignment_provenance",
            )
        ]

    def __str__(self):
        return f"{self.member} - {self.group} ({self.source}:{self.source_key})"

    def save(self, *args, **kwargs):
        if self.pk is not None and not self._state.adding:
            raise ValidationError(
                "Role assignment provenance rows are immutable; use the "
                "role-assignment service."
            )
        return super().save(*args, **kwargs)


class MemberRoleAssignmentEventQuerySet(models.QuerySet):
    """Keep ordinary bulk ORM APIs from bypassing event immutability."""

    _ALLOWED_FK_CLEARS = {"member", "group", "actor"}

    def update(self, **kwargs):
        # Django's deletion collector clears SET_NULL foreign keys through a
        # queryset update.  Permit only that exact operation; the snapshot
        # fields remain untouched and the event keeps its audit identity.
        if (
            kwargs
            and set(kwargs) <= self._ALLOWED_FK_CLEARS
            and all(value is None for value in kwargs.values())
        ):
            return super().update(**kwargs)
        raise ValidationError("Role assignment audit events are immutable.")

    def bulk_create(self, *args, **kwargs):
        raise ValidationError(
            "Role assignment audit events must be appended individually."
        )

    def delete(self):
        raise ValidationError("Role assignment audit events cannot be deleted.")


class MemberRoleAssignmentEvent(models.Model):
    """Append-only audit record for a provenance-aware role change.

    The nullable foreign keys are conveniences for navigating current rows;
    the snapshot fields are the audit record.  In particular, deleting a
    Group or assignment must not make the event lose the role's identity.
    Database administrators can still bypass model methods, so immutability
    here is an application-level guarantee rather than a database-admin one.
    The only bulk update allowed through the default/base manager is clearing
    the nullable convenience foreign keys, which Django's deletion collector
    needs for ``SET_NULL``; the snapshot fields remain immutable.
    """

    ACTION_CHOICES = (("grant", "Grant"), ("revoke", "Revoke"))

    member = models.ForeignKey(
        "Member",
        on_delete=models.SET_NULL,
        null=True,
        related_name="role_assignment_events",
    )
    member_id_snapshot = models.PositiveBigIntegerField()
    member_username = models.CharField(max_length=150)
    group = models.ForeignKey(
        Group,
        on_delete=models.SET_NULL,
        null=True,
        related_name="role_assignment_events",
    )
    group_id_snapshot = models.PositiveBigIntegerField()
    group_name = models.CharField(max_length=150)
    role_key = models.CharField(max_length=100, blank=True)
    action = models.CharField(max_length=10, choices=ACTION_CHOICES)
    actor = models.ForeignKey(
        "Member",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="role_assignment_events_made",
    )
    actor_id_snapshot = models.PositiveBigIntegerField(null=True, blank=True)
    actor_username = models.CharField(max_length=150, blank=True)
    source = models.CharField(max_length=20)
    source_key = models.CharField(max_length=201)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        default_permissions = ()
        ordering = ("timestamp", "pk")
        # Make the guard apply through related-object and generic ORM access
        # too; ``_base_manager`` would otherwise be a plain Django manager.
        base_manager_name = "objects"

    objects = models.Manager.from_queryset(MemberRoleAssignmentEventQuerySet)()

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValidationError("Role assignment audit events are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Role assignment audit events cannot be deleted.")

    def __str__(self):
        return f"{self.action} {self.member_id_snapshot} -> {self.group_name}"


#########################
# Member Model

# Extends Django's AbstractUser to represent a club member.
# Includes personal information, contact details, SSA membership info,
# club roles, and membership status.

# Fields:
# - middle_initial: optional middle initial
# - name_suffix: suffix (Jr., Sr., III, etc.)
# - nickname: alternate first name or call sign
# - phone / mobile_phone: contact numbers
# - emergency_contact: emergency contact info
# - address, city, state_code/state_freeform, zip_code, country: mailing address
# - membership_status: current member status (active, student, etc.)
# - SSA_member_number: Soaring Society of America ID
# - glider_rating: pilot certification level (student, sport, private, commercial)
# - public_notes: viewable by all logged-in users
# - private_notes: visible only to officers/managers
# - profile_photo: optional image used in member directory
# - instructor / towpilot / duty_officer / assistant_duty_officer: role booleans
# - director / treasurer / secretary / webmaster / member_manager: club management roles
# - legacy_username: preserved for linking imported data
# - date_joined: original join date
# - last_updated_by: tracks last editor of this record
# - badges: M2M relation to awarded badges
# - biography: optional related biography object

# Methods:
# - is_active_member(): Returns True if the member has a qualifying active membership status


class MemberQuerySet(models.QuerySet):
    def create(self, **kwargs):
        roles = kwargs.pop("roles", ())
        offices = kwargs.pop("offices", ())
        member = super().create(**kwargs)
        member.set_initial_roles(roles=roles, offices=offices)
        return member


class MemberManager(EmailMemberManager.from_queryset(MemberQuerySet)):
    """User manager that can give a new member roles and offices.

    Builds on members.managers.MemberManager, which keeps the email's
    spelling (the database enforces case-insensitive uniqueness).

    ``roles`` takes role keys (``"instructor"``, ``"towpilot"``, ...) and
    ``offices`` takes office names as used by ``office_q`` (``"director"``,
    ``"treasurer"``, ...). Both are written through the role and group
    services, so they are recorded like any other assignment.
    """

    def create_user(self, username, email=None, password=None, **extra_fields):
        roles = extra_fields.pop("roles", ())
        offices = extra_fields.pop("offices", ())
        member = super().create_user(username, email, password, **extra_fields)
        member.set_initial_roles(roles=roles, offices=offices)
        return member

    def create_superuser(self, username, email=None, password=None, **extra_fields):
        roles = extra_fields.pop("roles", ())
        offices = extra_fields.pop("offices", ())
        member = super().create_superuser(username, email, password, **extra_fields)
        member.set_initial_roles(roles=roles, offices=offices)
        return member


class Member(AbstractUser):
    @classmethod
    def find_by_normalized_ssa(cls, number, exclude_pk=None):
        """Return the Member whose SSA member number matches ``number``.

        The comparison mirrors the ``member_unique_nonblank_ssa_member_number_ci``
        constraint: Unicode whitespace is trimmed and both sides are
        lowercased, so a stored ``" 1061 "`` matches ``"1061"`` (#1061
        review). Inactive and historical members are deliberately included:
        a caller checking availability must see every row the unique index
        protects. Returns None for blank input or no match.
        """
        number = (number or "").strip(EMAIL_WHITESPACE)
        if not number:
            return None
        queryset = cls.objects.alias(
            ssa_identity=Lower(TrimEmail("SSA_member_number"))
        ).filter(ssa_identity=number.lower())
        if exclude_pk is not None:
            queryset = queryset.exclude(pk=exclude_pk)
        # Unique per member, so the ordering only makes any legacy duplicate
        # rows deterministic.
        return queryset.order_by("pk").first()

    pilot_certificate_number = models.CharField(
        max_length=32,
        blank=True,
        null=True,
        help_text="FAA pilot certificate number (optional, but required for instructors giving instruction)",
    )
    private_glider_checkride_date = models.DateField(
        blank=True,
        null=True,
        help_text="Date member passed practical checkride for Private Pilot Glider.",
    )
    # Here are the legacy codes from the old database,
    # Legacy status codes:
    # M = Full Member
    # U = Student Member
    # Q = Family Member
    # F = Founding Member
    # H = Honorary Member
    # E = Introductory Member
    # C = SSEF Member (Scholarship)
    # I = Inactive
    # N = Non-Member
    # P = Probationary Member
    # T = Transient Member
    # A = FAST Member
    # S = Service Member

    membership_status = models.CharField(
        max_length=50,  # Increased length to accommodate longer status names
        choices=cast(Any, get_membership_status_choices),
        default="Non-Member",
        blank=True,
        null=True,
    )

    NAME_SUFFIX_CHOICES = [
        ("", "—"),  # blank default
        ("Jr.", "Jr."),
        ("Sr.", "Sr."),
        ("II", "II"),
        ("III", "III"),
        ("IV", "IV"),
        ("V", "V"),
    ]

    # Additional name-related fields
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="member_profile",
        null=True,
        blank=True,
    )
    middle_initial = models.CharField(max_length=2, blank=True, null=True)
    nickname = models.CharField(max_length=50, blank=True, null=True)
    name_suffix = models.CharField(
        max_length=10,
        choices=NAME_SUFFIX_CHOICES,
        blank=True,
        null=True,
    )

    # Additional contact information fields

    SSA_member_number = models.CharField(
        max_length=20, unique=True, blank=True, null=True
    )
    ssa_url = models.URLField(
        max_length=300,
        blank=True,
        null=True,
        help_text="Direct link to this member's SSA page for badges and achievements.",
    )
    legacy_username = models.CharField(
        max_length=50, unique=True, blank=True, null=True
    )
    phone = models.CharField(max_length=20, blank=True, null=True)
    mobile_phone = models.CharField(max_length=20, blank=True, null=True)
    country = models.CharField(max_length=2, blank=True, null=True, default="US")
    address = models.TextField(blank=True, null=True)
    city = models.CharField(max_length=50, blank=True, null=True)
    state_code = models.CharField(
        max_length=2, choices=US_STATE_CHOICES, blank=True, null=True
    )
    state_freeform = models.CharField(max_length=50, blank=True, null=True)
    zip_code = models.CharField(max_length=10, blank=True, null=True)
    profile_photo = models.ImageField(
        upload_to=upload_profile_photo, blank=True, null=True
    )
    # Thumbnail fields for efficient display in lists and navbars
    profile_photo_medium = models.ImageField(
        upload_to=upload_profile_photo_medium,
        blank=True,
        null=True,
        help_text="200x200 square thumbnail for profile views",
    )
    profile_photo_small = models.ImageField(
        upload_to=upload_profile_photo_small,
        blank=True,
        null=True,
        help_text="64x64 square thumbnail for navbar and lists",
    )
    GLIDER_RATING_CHOICES = [
        ("none", "None"),
        ("student", "Student"),
        ("sport", "Sport Pilot"),
        ("transition", "Transition"),
        ("private", "Private"),
        ("commercial", "Commercial"),
    ]
    glider_rating = models.CharField(
        max_length=10, choices=GLIDER_RATING_CHOICES, default="student"
    )

    objects = MemberManager()

    # Duty roles are kept as each Role's list of holders and offices as Group
    # membership; nothing about either is stored on the member. Use
    # has_role() / in_office() to read them, and the role and group services
    # (members.roles, members.office_roles) to change them.

    def has_role(self, role_key):
        """Whether the member holds ``role_key`` and is eligible today."""
        return role_key in self.eligible_role_keys()

    def in_office(self, office):
        """Whether the member belongs to the office group named ``office``.

        ``office`` is an office name as used by ``office_q`` (``"director"``,
        ``"treasurer"``, ...).
        """
        from members.role_definitions import OFFICE_FLAG_ROLE_KEYS

        return OFFICE_FLAG_ROLE_KEYS[office] in self.office_role_keys()

    def set_role(self, role_key, held=True, *, actor=None):
        """Add this saved member to, or remove them from, a role's list."""
        from members.roles import assign_role, builtin_role, remove_role

        if held:
            assign_role(self, builtin_role(role_key), actor=actor)
        else:
            remove_role(self, builtin_role(role_key), actor=actor)
        self.clear_role_cache()

    def set_office(self, office, held=True, *, actor=None):
        """Add this saved member to, or remove them from, an office group."""
        from members.office_roles import apply_office_flags

        apply_office_flags(self, {office: bool(held)}, actor=actor)

    def set_initial_roles(self, *, roles=(), offices=(), actor=None):
        """Give this saved member ``roles`` (keys) and ``offices`` (names)."""
        if offices:
            from members.office_roles import apply_office_flags

            apply_office_flags(self, {office: True for office in offices}, actor=actor)
        for role_key in roles:
            self.set_role(role_key, actor=actor)

    def office_role_keys(self):
        """Return the role keys of every Group this member belongs to.

        Cached on the instance; :meth:`clear_office_cache` resets it after a
        membership change made through this instance.
        """
        cached = self.__dict__.get("_office_role_keys_cache")
        if cached is not None:
            return cached
        prefetched = getattr(self, "_prefetched_objects_cache", {}).get("groups")
        if not self.pk:
            keys = frozenset()
        elif prefetched is not None:
            # Use prefetch_related("groups__role_metadata") results when the
            # caller loaded them, avoiding one query per member in lists.
            keys = frozenset(
                group.role_metadata.key
                for group in prefetched
                if getattr(group, "role_metadata", None) is not None
            )
        else:
            using = self._state.db or router.db_for_read(type(self), instance=self)
            keys = frozenset(
                self.groups.db_manager(using)
                .filter(role_metadata__isnull=False)
                .values_list("role_metadata__key", flat=True)
            )
        self.__dict__["_office_role_keys_cache"] = keys
        return keys

    def clear_office_cache(self):
        self.__dict__.pop("_office_role_keys_cache", None)

    def held_role_keys(self):
        """Keys of the roles on whose list this member is (eligible or not)."""
        cached = self.__dict__.get("_held_role_keys_cache")
        if cached is not None:
            return cached
        prefetched = getattr(self, "_prefetched_objects_cache", {}).get("role_holdings")
        if not self.pk:
            keys = frozenset()
        elif prefetched is not None:
            keys = frozenset(
                holding.role.key for holding in prefetched if holding.role.is_active
            )
        else:
            using = self._state.db or router.db_for_read(type(self), instance=self)
            keys = frozenset(
                RoleAssignment.objects.using(using)
                .filter(member_id=self.pk, role__is_active=True)
                .values_list("role__key", flat=True)
            )
        self.__dict__["_held_role_keys_cache"] = keys
        return keys

    def eligible_role_keys(self):
        """Held roles for which every required qualification is current today."""
        cached = self.__dict__.get("_eligible_role_keys_cache")
        if cached is not None:
            return cached
        from members.roles import eligible_subset

        keys = eligible_subset(self, self.held_role_keys())
        self.__dict__["_eligible_role_keys_cache"] = keys
        return keys

    def clear_role_cache(self):
        self.__dict__.pop("_held_role_keys_cache", None)
        self.__dict__.pop("_eligible_role_keys_cache", None)
        self.__dict__.pop("_role_perm_cache", None)

    def refresh_from_db(self, *args, **kwargs):
        super().refresh_from_db(*args, **kwargs)
        self.clear_office_cache()
        self.clear_role_cache()

    joined_club = models.DateField(blank=True, null=True)
    emergency_contact = models.TextField(blank=True, null=True)
    home_club = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        help_text="Home soaring club or organization for visiting pilots",
    )

    public_notes = HTMLField(blank=True, null=True)
    private_notes = HTMLField(blank=True, null=True)

    last_updated_by = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True
    )
    # When True, personal contact details are hidden from non-privileged viewers
    redact_contact = models.BooleanField(
        default=False,
        help_text="If set, personal contact details (address, phones, email, QR) are hidden from non-privileged viewers.",
    )
    contact_visibility = models.JSONField(
        default=dict,
        blank=True,
        help_text="Per-field contact sharing preferences: inherit, share, or hide.",
    )
    pending_email = models.EmailField(
        blank=True,
        default="",
        db_default="",
        help_text="Email address awaiting member confirmation.",
    )
    pending_email_requested_at = models.DateTimeField(
        blank=True,
        null=True,
        help_text="When the pending email confirmation was requested.",
    )

    @property
    def profile_image_url(self):
        from django.urls import reverse

        if self.profile_photo:
            # If it's a FieldFile, it has .url; if it's a str, build a URL
            if hasattr(self.profile_photo, "url"):
                return self.profile_photo.url  # type: ignore[attr-defined]
            # Fallback for string paths
            return f"{settings.MEDIA_URL}{self.profile_photo}"
        if not self.pk:
            return ""
        return reverse("pydenticon", kwargs={"member_id": self.pk})

    @property
    def profile_image_url_medium(self):
        """
        Return URL for medium (200x200) thumbnail.
        Falls back to full image if thumbnail not available, then pydenticon.
        """
        if self.profile_photo_medium:
            if hasattr(self.profile_photo_medium, "url"):
                return self.profile_photo_medium.url
            return f"{settings.MEDIA_URL}{self.profile_photo_medium}"
        # Fallback to full image
        return self.profile_image_url

    @property
    def profile_image_url_small(self):
        """
        Return URL for small (64x64) thumbnail.
        Falls back to medium, then full image, then pydenticon.
        """
        if self.profile_photo_small:
            if hasattr(self.profile_photo_small, "url"):
                return self.profile_photo_small.url
            return f"{settings.MEDIA_URL}{self.profile_photo_small}"
        # Fallback chain: medium -> full -> pydenticon
        if self.profile_photo_medium:
            return self.profile_image_url_medium
        return self.profile_image_url

    ##################################
    # full_display_name
    #
    # Return the member's display name for UI usage.
    # If a nickname exists, use it in place of the first name.
    # Example: 'Sam Gilbert' instead of 'Bret "Sam" Gilbert'
    #
    @property
    def full_display_name(self):
        if self.nickname:
            first = f"{self.nickname}"
        else:
            first = self.first_name

        name = f"{first} {self.middle_initial or ''} {self.last_name}".strip()

        if self.name_suffix:
            name = f"{name}, {self.name_suffix}"
        if self.membership_status == "Deceased":
            name += "†"
        return " ".join(name.split())  # Normalize spaces

    #################
    # is_active_member(self)
    # Returns True if the member's membership_status is in the configured active statuses.
    # Active statuses are configured via siteconfig.MembershipStatus in Django admin.
    # Used for filtering members in operational roles and UI.

    def is_active_member(self):
        """Check if this member has an active membership status.

        Active statuses are determined by siteconfig.MembershipStatus model.
        This uses the centralized helper from members.utils.membership.

        Returns:
            bool: True if member's status is in active statuses list.
        """
        from .utils.membership import get_active_membership_statuses

        return self.membership_status in get_active_membership_statuses()

    def _sync_groups(self, using=None):
        """Reconcile role-flag assignments without touching other grants."""
        if not self.pk:
            return
        using = (
            using or self._state.db or router.db_for_write(type(self), instance=self)
        )
        with transaction.atomic(using=using):
            # Save callbacks can run after a newer in-memory instance has
            # changed (and several callbacks can be queued in one request).
            # Lock and re-read the row so this reconciliation is serialized
            # with set_manual_role and always reflects committed values.
            locked_member = (
                type(self).objects.using(using).select_for_update().get(pk=self.pk)
            )
            from members.role_definitions import legacy_sync_group_names

            legacy_groups = legacy_sync_group_names()
            desired = {
                name: key
                for name, key in legacy_groups.items()
                if getattr(locked_member, key)
            }
            for name, source_key in desired.items():
                group, _ = Group.objects.using(using).get_or_create(name=name)
                MemberRoleAssignment.objects.using(using).get_or_create(
                    member=locked_member,
                    group=group,
                    source="legacy",
                    source_key=source_key,
                )

            stale = MemberRoleAssignment.objects.using(using).filter(
                member_id=locked_member.pk, source="legacy"
            )
            if desired:
                stale = stale.exclude(source_key__in=desired.values())
            for assignment in stale.select_related("group"):
                assignment.delete(using=using)
                if (
                    not MemberRoleAssignment.objects.using(using)
                    .filter(member_id=locked_member.pk, group_id=assignment.group_id)
                    .exists()
                ):
                    with internal_group_write_scope():
                        locked_member.groups.db_manager(using).remove(assignment.group)

            # Existing and newly-created provenance rows must be reflected in
            # the M2M table, but this deliberately never replaces the member's groups.
            with internal_group_write_scope():
                locked_member.groups.db_manager(using).add(
                    *Group.objects.using(using)
                    .filter(member_role_assignments__member_id=locked_member.pk)
                    .distinct()
                )

    @classmethod
    def get_membership_status_choices(cls):
        """Get dynamic membership status choices for forms."""
        return get_membership_status_choices()

    def clean(self):
        original_email = self.email
        super().clean()
        members = type(self).objects.using(
            self._state.db or router.db_for_write(type(self), instance=self)
        )
        if self.pk and members.filter(pk=self.pk, email=original_email).exists():
            # Unrelated forms must not rewrite a historical address or invalidate tokens.
            self.email = original_email
            return
        self.email = normalize_email(self.email)

    def clean_fields(self, exclude=None):
        super().clean_fields(exclude=exclude)
        if not exclude or "email" not in exclude:
            validate_email_available(
                type(self).objects.using(
                    self._state.db or router.db_for_write(type(self), instance=self)
                ),
                self.email,
                exclude_pk=self.pk,
            )

    def save(self, *args, **kwargs):
        using = (
            kwargs.get("using")
            or self._state.db
            or router.db_for_write(type(self), instance=self)
        )
        update_fields = kwargs.get("update_fields")
        previous_email = None
        previous_status = None
        persisted_member = False
        if self.pk:
            persisted_member = (
                type(self).objects.using(using).filter(pk=self.pk).exists()
            )
            if persisted_member:
                previous_status, previous_email = (
                    type(self)
                    .objects.using(using)
                    .filter(pk=self.pk)
                    .values_list("membership_status", "email")
                    .get()
                )
        if (update_fields is None or "email" in update_fields) and (
            not persisted_member or self.email != previous_email
        ):
            self.email = canonical_email(self.email, using=using)
            validate_email_available(
                type(self).objects.using(using), self.email, exclude_pk=self.pk
            )
        status_changed = (
            not persisted_member and self._state.adding and self.membership_status
        ) or (
            persisted_member
            and previous_status != self.membership_status
            and (update_fields is None or "membership_status" in update_fields)
        )

        # 1) pre-save flags
        # Superusers always have admin access. Everyone else's admin access
        # comes from groups with "Admin access" ticked (members.staff_access),
        # kept in step when group membership or group settings change.
        if self.is_superuser:
            self.is_staff = True

        # 2) Sync is_active with membership status
        # An active membership cannot override an explicit account deactivation.
        # Inactive membership still always disables the Django account.
        if not self.is_superuser:  # Don't override superuser active status
            from members.utils.membership import get_active_membership_statuses

            active_statuses = get_active_membership_statuses()
            active_membership = self.membership_status in active_statuses
            if (
                status_changed
                and persisted_member
                and previous_status not in active_statuses
                and active_membership
                and (update_fields is None or "is_active" not in update_fields)
            ):
                # Restore accounts disabled by the previous membership status.
                # An explicit account-status update still wins.
                self.is_active = True
            self.is_active = self.is_active and active_membership
            if update_fields is not None and status_changed:
                kwargs["update_fields"] = set(update_fields) | {"is_active"}

        # 3) persist first so generated media can use the member's immutable PK.
        super().save(*args, **kwargs)

        # 4) Generate an avatar only for members without a profile photo. Existing
        # generated avatars are migrated by copying their bytes, never regenerated.
        if not self.profile_photo and not (
            hasattr(settings, "TESTING") and settings.TESTING
        ):
            file_path = os.path.join(
                "generated_avatars", "by-member-id", f"profile_{self.pk}.png"
            )
            from django.core.files.storage import default_storage

            try:
                if not default_storage.exists(file_path):
                    generate_identicon(self.username, file_path)
            except Exception:
                # Avatar generation is ancillary to member creation. The member
                # remains usable and the avatar can be generated on a later save.
                logger.exception("Failed to generate avatar for member %s", self.pk)
            else:
                # Let DB errors propagate so transaction state is not silently
                # marked rollback-only under admin atomic blocks.
                updated = (
                    type(self)
                    .objects.filter(
                        Q(pk=self.pk)
                        & (Q(profile_photo__isnull=True) | Q(profile_photo=""))
                    )
                    .update(profile_photo=file_path)
                )
                if updated == 1:
                    self.profile_photo = file_path
                else:
                    # Preserve in-memory state when another writer set a photo
                    # concurrently between super().save() and this update.
                    self.profile_photo = (
                        type(self)
                        .objects.only("profile_photo")
                        .get(pk=self.pk)
                        .profile_photo
                    )

        def sync_roles():
            self._sync_groups(using=using)
            if status_changed:
                _reconcile_saved_member(self.pk, using)

        # Admin saves hold the member row lock and actor scope until both
        # reconciliations finish. A later writer cannot inherit this actor.
        if get_actor() is not None:
            sync_roles()
        else:
            transaction.on_commit(sync_roles, using=using)

    # Django treats each model's Meta as declarative options; inheriting
    # AbstractUser.Meta here could also inherit its abstract setting.
    class Meta:  # type: ignore[reportIncompatibleVariableOverride]
        verbose_name = "user"
        verbose_name_plural = "users"
        constraints = [
            models.UniqueConstraint(
                NullIf(Lower(TrimEmail("email")), Value("")),
                name="member_unique_nonblank_email_ci",
            ),
            # SSA numbers are matched case/whitespace-insensitively by
            # find_member_by_ssa_number() during application approval (#1061);
            # this constraint keeps concurrent writers from committing two
            # variants that differ only in case or surrounding whitespace.
            # The name deliberately contains "ssa_member_number" so the
            # IntegrityError backstop in models_applications still matches
            # database violation messages on both PostgreSQL and SQLite.
            models.UniqueConstraint(
                NullIf(Lower(TrimEmail("SSA_member_number")), Value("")),
                name="member_unique_nonblank_ssa_member_number_ci",
            ),
        ]
        permissions = [
            ("import_member", "Can import member profiles"),
        ]

    ##################################
    #  def __str__
    # Returns a readable name for the member, (the full display name)
    # Used in admin dropdowns and member selectors.

    def __str__(self):
        return self.full_display_name


#########################
# Badge Model

# Defines all possible badges that can be earned by members, such as SSA badges (A, B, C, etc.)
# or club-specific awards.

# Fields:
# - name: full name of the badge (e.g., "SSA A Badge")
# - code: short identifier (e.g., "A")
# - description: text explanation of the badge
# - category: optional grouping for organizational purposes
# - parent_badge: optional FK to the parent badge (for legs referencing full badge)

# Used in a many-to-many relationship with members through MemberBadge.


class EmergencyContact(models.Model):
    """A member's optional emergency contact."""

    class PreferredContactMethod(models.TextChoices):
        HOME_PHONE = "home_phone", "Home phone"
        MOBILE_PHONE = "mobile_phone", "Mobile phone"
        EMAIL = "email", "Email"
        OTHER = "other", "Other"

    member = models.ForeignKey(
        Member, on_delete=models.CASCADE, related_name="emergency_contacts"
    )
    name = models.CharField(max_length=200)
    relationship = models.CharField(max_length=100, blank=True)
    home_phone = models.CharField(max_length=20, blank=True)
    mobile_phone = models.CharField(max_length=20, blank=True)
    preferred_contact_method = models.CharField(
        max_length=20,
        choices=PreferredContactMethod.choices,
        blank=True,
    )
    preferred_contact_details = models.CharField(max_length=200, blank=True)
    address = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.name} ({self.member})"


class Badge(models.Model):
    name = models.CharField(max_length=100, unique=True)
    image = models.ImageField(upload_to=upload_badge_image, blank=True, null=True)
    description = HTMLField(blank=True)
    order = models.PositiveIntegerField(default=0)
    parent_badge = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="legs",
        help_text="Parent badge (e.g., FAI Silver for Silver Duration leg). "
        "When a member has earned the parent, legs are hidden on the badge board.",
    )

    class Meta:
        ordering = ["order"]

    def __str__(self):
        return self.name

    @property
    def is_leg(self):
        """Return True if this badge is a leg (has a parent badge)."""
        return self.parent_badge is not None


#########################
# MemberBadge Model

# Links a Member to a Badge. Represents a badge that has been earned.

# Fields:
# - member: foreign key to the Member who earned the badge
# - badge: the badge awarded
# - date_awarded: optional date of award
# - notes: optional comment for internal use


class MemberBadge(models.Model):
    member = models.ForeignKey(
        "Member", on_delete=models.CASCADE, related_name="badges"
    )
    badge = models.ForeignKey(Badge, on_delete=models.CASCADE)
    date_awarded = models.DateField()
    notes = models.TextField(blank=True)

    class Meta:
        unique_together = ("member", "badge")

    def __str__(self):
        return f"{self.member} - {self.badge.name}"


#########################
# KioskToken Model (Issue #364)
#
# Enables passwordless authentication for dedicated kiosk devices (e.g., club laptop).
# Uses a magic URL with device fingerprinting for security.
#
# Fields:
# - user: The role account this token authenticates as
# - token: Cryptographically secure token (used in magic URL)
# - name: Human-readable identifier (e.g., "Club Laptop")
# - device_fingerprint: Hash of device characteristics for binding
# - is_active: Can be revoked by admin
# - created_at/last_used_at: For auditing
# - landing_page: Where to redirect after authentication


class KioskToken(models.Model):
    """Token for passwordless kiosk device authentication."""

    LANDING_PAGE_CHOICES = [
        ("logsheet:today", "Today's Logsheet"),
        ("logsheet:index", "All Logsheets"),
        ("duty_roster:my_duties", "Duty Roster"),
        ("members:member_list", "Member List"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="kiosk_tokens",
        help_text="The role account this token authenticates as",
    )
    token = models.CharField(
        max_length=64,
        unique=True,
        editable=False,
        help_text="Cryptographic token for magic URL (auto-generated, 64 chars = ~288 bits entropy from secrets.token_urlsafe(48))",
    )
    name = models.CharField(
        max_length=100,
        help_text="Human-readable name (e.g., 'Club Laptop', 'Field Tablet')",
    )
    device_fingerprint = models.CharField(
        max_length=64,
        blank=True,
        null=True,
        help_text="SHA-256 hash of device characteristics (set on first use)",
    )
    is_active = models.BooleanField(
        default=True,
        help_text="Uncheck to immediately revoke this token",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(blank=True, null=True)
    last_used_ip = models.GenericIPAddressField(blank=True, null=True)
    landing_page = models.CharField(
        max_length=50,
        choices=LANDING_PAGE_CHOICES,
        default="logsheet:index",
        help_text="Page to redirect to after authentication",
    )
    notes = models.TextField(
        blank=True,
        help_text="Admin notes about this token/device",
    )

    class Meta:
        verbose_name = "Kiosk Token"
        verbose_name_plural = "Kiosk Tokens"
        ordering = ["-created_at"]

    def __str__(self):
        status = "Active" if self.is_active else "Revoked"
        return f"{self.name} ({status})"

    def save(self, *args, **kwargs):
        if not self.token:
            self.token = self._generate_token()
        super().save(*args, **kwargs)

    @staticmethod
    def _generate_token():
        """Generate a cryptographically secure token."""
        import secrets

        return secrets.token_urlsafe(48)

    def regenerate_token(self):
        """Generate a new token, invalidating the old URL."""
        self.token = self._generate_token()
        self.device_fingerprint = None  # Require re-binding
        self.save()
        return self.token

    def get_magic_url(self):
        """Return the magic URL for this token."""
        from django.urls import reverse

        return reverse("members:kiosk_login", kwargs={"token": self.token})

    def bind_device(self, fingerprint):
        """Bind this token to a specific device fingerprint."""
        self.device_fingerprint = fingerprint
        self.save(update_fields=["device_fingerprint"])

    def is_device_bound(self):
        """Check if token is bound to a device."""
        return bool(self.device_fingerprint)

    def should_allow_fingerprint(self, fingerprint):
        """
        Determine whether this token should be accepted for the given device
        fingerprint.

        Returns True if:
        - the token is not yet bound (first use; caller may bind the device), or
        - the stored fingerprint matches the provided fingerprint.
        """
        if not self.device_fingerprint:
            return True  # Not yet bound, will be bound on this request
        return self.device_fingerprint == fingerprint

    def validate_fingerprint(self, fingerprint):
        """
        Backwards-compatible wrapper for should_allow_fingerprint().

        This method historically both validated fingerprints for already-bound
        devices and allowed the first binding when no fingerprint was stored.
        New code should prefer should_allow_fingerprint() for clarity.

        DEPRECATED: Use should_allow_fingerprint() instead for clearer semantics.
        This method will be maintained for backwards compatibility but may be
        removed in a future major version.
        """
        return self.should_allow_fingerprint(fingerprint)

    def record_usage(self, ip_address=None):
        """Record that this token was used."""
        from django.utils import timezone

        self.last_used_at = timezone.now()
        if ip_address:
            self.last_used_ip = ip_address
        self.save(update_fields=["last_used_at", "last_used_ip"])


class KioskAccessLog(models.Model):
    """Audit log for kiosk token access attempts."""

    STATUS_CHOICES = [
        ("success", "Success"),
        ("invalid_token", "Invalid Token"),
        ("inactive_token", "Inactive Token"),
        ("fingerprint_mismatch", "Fingerprint Mismatch"),
        ("bound", "Device Bound"),
    ]

    kiosk_token = models.ForeignKey(
        KioskToken,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="access_logs",
    )
    token_value = models.CharField(
        max_length=64,
        help_text="Token value attempted (for failed lookups)",
    )
    timestamp = models.DateTimeField(auto_now_add=True)
    ip_address = models.GenericIPAddressField(blank=True, null=True)
    user_agent = models.TextField(blank=True)
    device_fingerprint = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES)
    details = models.TextField(blank=True)

    class Meta:
        verbose_name = "Kiosk Access Log"
        verbose_name_plural = "Kiosk Access Logs"
        ordering = ["-timestamp"]

    def __str__(self):
        return f"{self.timestamp} - {self.status}"


#########################
# SafetyReport Model
#
# Stores safety-related observations reported by members.
# Supports anonymous reporting to encourage honest safety feedback.
# Safety officers can review and manage reports.
#
# Related: Issue #554 - Add Safety Report form accessible to any member


class SafetyReport(models.Model):
    """Safety observation report submitted by club members.

    Members can report safety-related observations anonymously or with
    their identity attached. Reports are visible to safety officers
    for review and to facilitate club safety meetings.
    """

    STATUS_CHOICES = [
        ("new", "New"),
        ("reviewed", "Reviewed"),
        ("in_progress", "In Progress"),
        ("resolved", "Resolved"),
        ("closed", "Closed"),
    ]

    # Who submitted the report (null if anonymous)
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="safety_reports_submitted",
        help_text="Member who submitted the report (null if anonymous)",
    )

    # Flag to indicate if report was submitted anonymously
    is_anonymous = models.BooleanField(
        default=False,
        help_text="If true, reporter identity is hidden from all viewers",
    )

    # The report content - rich text for detailed descriptions
    observation = HTMLField(
        help_text="What did you observe? Describe the safety concern in detail.",
    )

    # Optional: Date when the observation occurred
    observation_date = models.DateField(
        blank=True,
        null=True,
        help_text="Date when the observation occurred (optional)",
    )

    # Optional: Location where observation occurred
    location = models.CharField(
        max_length=200,
        blank=True,
        help_text="Location where the observation occurred (optional)",
    )

    # Tracking fields
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="new",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Safety officer who reviewed the report
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="safety_reports_reviewed",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)

    # Safety officer notes (not visible to reporter)
    officer_notes = HTMLField(
        blank=True,
        null=True,
        help_text="Internal notes for safety officers (not visible to reporter)",
    )

    # Optional follow-up actions taken
    actions_taken = HTMLField(
        blank=True,
        null=True,
        help_text="Description of actions taken to address the concern",
    )

    class Meta:
        verbose_name = "Safety Report"
        verbose_name_plural = "Safety Reports"
        ordering = ["-created_at"]
        permissions = [
            ("access_safety_reports", "Can access safety reports"),
        ]

    def __str__(self):
        if self.is_anonymous:
            reporter_name = "Anonymous"
        elif self.reporter:
            reporter_name = self.reporter.get_full_name() or self.reporter.username
        else:
            reporter_name = "Unknown"
        return f"Safety Report #{self.pk} by {reporter_name} ({self.created_at.strftime('%Y-%m-%d')})"

    def get_reporter_display(self):
        """Return display name for reporter, respecting anonymity."""
        if self.is_anonymous:
            return "Anonymous"
        if self.reporter:
            return self.reporter.get_full_name() or self.reporter.username
        return "Unknown"


class VisitingPilotVisit(models.Model):
    """Log of each visiting-pilot check-in, used to enforce a per-year visit cap (Issue #1017)."""

    member = models.ForeignKey(
        "Member",
        on_delete=models.CASCADE,
        related_name="visiting_pilot_visits",
    )
    visit_date = models.DateField(default=date.today)
    logsheet = models.ForeignKey(
        "logsheet.Logsheet",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="visiting_pilot_visits",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Visiting Pilot Visit"
        verbose_name_plural = "Visiting Pilot Visits"
        ordering = ["-visit_date", "-created_at"]
        permissions = [
            ("can_manage_visiting_pilots", "Can manage visiting pilots"),
        ]

    def __str__(self):
        return f"{self.member} - {self.visit_date}"

    @classmethod
    def visits_this_year(cls, member, year=None):
        """Count visiting-pilot check-ins for `member` in the given (or current) calendar year."""
        year = year or date.today().year
        return cls.objects.filter(member=member, visit_date__year=year).count()


# Import MembershipApplication model from separate file to keep models.py manageable


class GroupJoinRequest(models.Model):
    """A member's request to join or leave a group, decided by a manager."""

    ACTION_JOIN = "join"
    ACTION_LEAVE = "leave"
    ACTION_CHOICES = ((ACTION_JOIN, "Join"), (ACTION_LEAVE, "Leave"))

    STATUS_PENDING = "pending"
    STATUS_APPROVED = "approved"
    STATUS_DECLINED = "declined"
    STATUS_CANCELLED = "cancelled"
    STATUS_CHOICES = (
        (STATUS_PENDING, "Pending"),
        (STATUS_APPROVED, "Approved"),
        (STATUS_DECLINED, "Declined"),
        (STATUS_CANCELLED, "Cancelled"),
    )

    member = models.ForeignKey(
        Member, on_delete=models.CASCADE, related_name="group_requests"
    )
    group = models.ForeignKey(
        Group, on_delete=models.CASCADE, related_name="join_requests"
    )
    action = models.CharField(
        max_length=10, choices=ACTION_CHOICES, default=ACTION_JOIN
    )
    status = models.CharField(
        max_length=10, choices=STATUS_CHOICES, default=STATUS_PENDING
    )
    note = models.TextField(blank=True, max_length=1000)
    created_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(
        Member,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="decided_group_requests",
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True, max_length=1000)

    class Meta:
        ordering = ("-created_at", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("member", "group"),
                condition=Q(status="pending"),
                name="one_pending_group_request_per_member",
            )
        ]

    def __str__(self):
        return f"{self.member} {self.get_action_display().lower()} {self.group}"


class Role(models.Model):
    """A duty a member performs (Instructor, Tow Pilot, Duty Officer, ...).

    Like a group, a role keeps its own list of holders (RoleAssignment).
    Unlike a group, a role can require qualifications: a holder without every
    required qualification current is not eligible, and gets none of the
    role's permissions, until it is renewed. Required qualifications live in
    ``RoleRatingRequirement``.
    """

    key = models.SlugField(max_length=64, unique=True)
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    is_builtin = models.BooleanField(
        default=False,
        help_text="Shipped with the platform; code refers to it by key.",
    )
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=100)
    JOIN_ADMIN = "admin"
    JOIN_REQUEST = "request"
    JOIN_OPEN = "open"
    JOIN_POLICY_CHOICES = (
        (JOIN_ADMIN, "Managers assign it"),
        (JOIN_REQUEST, "Members ask; a manager approves"),
        (JOIN_OPEN, "Members take it on themselves"),
    )
    join_policy = models.CharField(
        "who may take it on",
        max_length=10,
        choices=JOIN_POLICY_CHOICES,
        default=JOIN_ADMIN,
        help_text=(
            "How a member comes to hold this role from their profile page. "
            "Either way, a member must hold every required qualification "
            "first. A role that grants permissions cannot be taken on by "
            "members themselves."
        ),
    )
    permissions = models.ManyToManyField(
        "auth.Permission",
        blank=True,
        related_name="duty_roles",
        help_text=(
            "Permissions holders get while eligible. Only approved capability "
            "permissions are allowed."
        ),
    )
    show_badge = models.BooleanField(default=True)
    badge_label = models.CharField(max_length=60, blank=True)
    badge_icon = models.CharField(max_length=40, blank=True)
    badge_class = models.CharField(max_length=60, blank=True, default="bg-secondary")
    has_mailing_list = models.BooleanField(default=False)
    mailing_list_name = models.CharField(max_length=100, blank=True)
    manager_group = models.ForeignKey(
        Group,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="managed_roles",
        help_text="Members of this group manage the role's holders.",
    )
    managers = models.ManyToManyField(
        "Member", blank=True, related_name="managed_roles"
    )

    class Meta:
        ordering = ("sort_order", "name", "pk")

    def __str__(self):
        return self.name

    @property
    def self_assignable(self):
        return self.join_policy == self.JOIN_OPEN

    def clean(self):
        super().clean()
        if self.pk:
            persisted_key = (
                type(self)
                .objects.filter(pk=self.pk)
                .values_list("key", flat=True)
                .first()
            )
            if persisted_key is not None and persisted_key != self.key:
                raise ValidationError({"key": "Role keys cannot be changed."})

    def save(self, *args, **kwargs):
        self.full_clean()
        with transaction.atomic():
            result = super().save(*args, **kwargs)
            from members.group_mailing import sync_role_mailing_list

            sync_role_mailing_list(self)
        from django.core.cache import cache

        cache.delete(ROLE_BADGES_CACHE_KEY)
        return result

    def delete(self, *args, **kwargs):
        from django.core.cache import cache

        result = super().delete(*args, **kwargs)
        cache.delete(ROLE_BADGES_CACHE_KEY)
        return result


# Cached list of role badges (members.templatetags.member_extras).
ROLE_BADGES_CACHE_KEY = "members:role_badges:v1"


class RoleAssignment(models.Model):
    """A member on a role's list of holders."""

    SOURCE_ADMIN = "admin"
    SOURCE_SELF = "self"
    SOURCE_REQUEST = "request"
    SOURCE_MIGRATION = "migration"
    SOURCE_CHOICES = (
        (SOURCE_ADMIN, "Assigned"),
        (SOURCE_SELF, "Self-assigned"),
        (SOURCE_REQUEST, "Approved request"),
        (SOURCE_MIGRATION, "From the old checkbox"),
    )

    member = models.ForeignKey(
        Member, on_delete=models.CASCADE, related_name="role_holdings"
    )
    role = models.ForeignKey(Role, on_delete=models.CASCADE, related_name="holdings")
    source = models.CharField(
        max_length=20, choices=SOURCE_CHOICES, default=SOURCE_ADMIN
    )
    assigned_by = models.ForeignKey(
        Member,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="role_holdings_assigned",
    )
    assigned_at = models.DateTimeField(auto_now_add=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ("role__sort_order", "member__last_name", "member__first_name")
        constraints = [
            models.UniqueConstraint(
                fields=("member", "role"), name="unique_role_assignment"
            )
        ]

    def __str__(self):
        return f"{self.member} – {self.role}"


class RoleAssignmentEvent(models.Model):
    """Append-only history of role assignments."""

    ACTION_ASSIGNED = "assigned"
    ACTION_REMOVED = "removed"
    ACTION_REQUESTED = "requested"
    ACTION_REQUEST_CANCELLED = "request_cancelled"
    ACTION_REQUEST_DECLINED = "request_declined"
    ACTION_CHOICES = (
        (ACTION_ASSIGNED, "Assigned"),
        (ACTION_REMOVED, "Removed"),
        (ACTION_REQUESTED, "Requested"),
        (ACTION_REQUEST_CANCELLED, "Request cancelled"),
        (ACTION_REQUEST_DECLINED, "Request declined"),
    )

    member = models.ForeignKey(
        Member,
        null=True,
        on_delete=models.SET_NULL,
        related_name="role_holding_events",
    )
    member_username = models.CharField(max_length=150)
    role = models.ForeignKey(
        Role, null=True, on_delete=models.SET_NULL, related_name="events"
    )
    role_key = models.CharField(max_length=64)
    action = models.CharField(max_length=20, choices=ACTION_CHOICES)
    actor = models.ForeignKey(
        Member,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="role_holding_events_made",
    )
    source = models.CharField(max_length=20, blank=True)
    note = models.TextField(blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("timestamp", "pk")
        default_permissions = ("view",)

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValidationError("Role history is append-only.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Role history cannot be deleted.")

    def __str__(self):
        return f"{self.action} {self.member_username} {self.role_key}"


class RoleRequest(models.Model):
    """A member's request to take on or give up a role, decided by a manager."""

    ACTION_TAKE = "take"
    ACTION_GIVE_UP = "give_up"
    ACTION_CHOICES = ((ACTION_TAKE, "Take on"), (ACTION_GIVE_UP, "Give up"))

    STATUS_PENDING = "pending"
    STATUS_APPROVED = "approved"
    STATUS_DECLINED = "declined"
    STATUS_CANCELLED = "cancelled"
    STATUS_CHOICES = (
        (STATUS_PENDING, "Pending"),
        (STATUS_APPROVED, "Approved"),
        (STATUS_DECLINED, "Declined"),
        (STATUS_CANCELLED, "Cancelled"),
    )

    member = models.ForeignKey(
        Member, on_delete=models.CASCADE, related_name="role_requests"
    )
    role = models.ForeignKey(Role, on_delete=models.CASCADE, related_name="requests")
    action = models.CharField(
        max_length=10, choices=ACTION_CHOICES, default=ACTION_TAKE
    )
    status = models.CharField(
        max_length=10, choices=STATUS_CHOICES, default=STATUS_PENDING
    )
    note = models.TextField(blank=True, max_length=1000)
    created_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(
        Member,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="decided_role_requests",
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True, max_length=1000)

    class Meta:
        ordering = ("-created_at", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("member", "role"),
                condition=Q(status="pending"),
                name="one_pending_role_request_per_member",
            )
        ]

    def __str__(self):
        return f"{self.member} {self.get_action_display().lower()} {self.role}"


# Qualification-derived permissions are an explicit security boundary. Add a
# capability here only after reviewing its business impact and endpoint policy.
QUALIFICATION_ALLOWED_PERMISSIONS = frozenset(
    {"instructors.can_manage_ground_instruction"}
)


####################################################
# ClubQualificationType model
#
# Defines types of club qualifications (e.g., CFI, ASK-Back). Each type may
# include an icon and tooltip, and apply to students, rated pilots, or both.
#
# Fields:
# - code: Unique identifier.
# - name: Human-friendly name.
# - icon: Optional image for UI.
# - applies_to: Scope of qualification.
# - is_obsolete: Soft-delete flag.
# - tooltip: Text description for UI hints.

####################################################


class ClubQualificationType(models.Model):
    # e.g. 'CFI', 'ASK-Back'
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=100)  # Human-friendly name
    icon = models.ImageField(upload_to=upload_quals_icon, null=True, blank=True)
    applies_to = models.CharField(
        max_length=10,
        choices=[("student", "Student"), ("rated", "Rated"), ("both", "Both")],
        default="both",
    )
    is_obsolete = models.BooleanField(default=False)
    tooltip = models.TextField(blank=True)
    permission_group = models.ForeignKey(
        "auth.Group",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="qualification_types",
        help_text=(
            "Optional opted-in Group whose explicit custom action permissions "
            "apply while qualified; standard add/change/delete/view permissions "
            "are not allowed."
        ),
    )

    CATEGORY_INSTRUCTION = "instruction"
    CATEGORY_GLIDER = "glider"
    CATEGORY_TOWING = "towing"
    CATEGORY_DUTY = "duty"
    CATEGORY_SAFETY = "safety"
    CATEGORY_OTHER = "other"
    CATEGORY_CHOICES = (
        (CATEGORY_INSTRUCTION, "Instruction"),
        (CATEGORY_GLIDER, "Glider certificate"),
        (CATEGORY_TOWING, "Towing"),
        (CATEGORY_DUTY, "Duty"),
        (CATEGORY_SAFETY, "Safety"),
        (CATEGORY_OTHER, "Other"),
    )
    category = models.CharField(
        max_length=20, choices=CATEGORY_CHOICES, default=CATEGORY_OTHER
    )
    is_system_managed = models.BooleanField(
        default=False,
        help_text=(
            "Kept up to date by the app (for example from a member's glider "
            "rating). Cannot be awarded or changed by hand."
        ),
    )
    glider_rating_value = models.CharField(
        max_length=10,
        blank=True,
        help_text=(
            "For a system qualification: the member glider rating it "
            "mirrors, for example commercial."
        ),
    )
    default_validity_months = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text=(
            "If set, a newly awarded qualification without an expiry date "
            "expires this many months after the award date."
        ),
    )

    class Meta:
        db_table = "instructors_clubqualificationtype"
        verbose_name = "Club qualification type"
        verbose_name_plural = "Club qualification types"

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        if self.glider_rating_value and not self.is_system_managed:
            raise ValidationError(
                {
                    "glider_rating_value": (
                        "Only system-managed qualifications mirror a glider " "rating."
                    )
                }
            )
        if not self.permission_group_id:
            return
        try:
            metadata = self.permission_group.role_metadata
        except RoleMetadata.DoesNotExist:
            metadata = None
        if (
            metadata is None
            or not metadata.qualification_permission_bundle
            or metadata.is_builtin
            or metadata.is_protected
            or metadata.is_system_managed
        ):
            raise ValidationError(
                {
                    "permission_group": (
                        "Select an opted-in, non-built-in, non-protected, "
                        "non-system-managed Group."
                    )
                }
            )
        if any(
            f"{permission.content_type.app_label}.{permission.codename}"
            not in QUALIFICATION_ALLOWED_PERMISSIONS
            for permission in self.permission_group.permissions.select_related(
                "content_type"
            )
        ):
            raise ValidationError(
                {
                    "permission_group": (
                        "Qualification bundles cannot include broad "
                        "authentication or administration permissions."
                    )
                }
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class QualificationPermissionGrant(models.Model):
    """Explicit per-permission approval for a qualification bundle action."""

    group = models.ForeignKey("auth.Group", on_delete=models.CASCADE)
    permission = models.ForeignKey("auth.Permission", on_delete=models.CASCADE)

    class Meta:
        db_table = "instructors_qualificationpermissiongrant"
        constraints = [
            models.UniqueConstraint(
                fields=("group", "permission"),
                name="unique_qualification_permission_grant",
            )
        ]

    def clean(self):
        super().clean()
        permission_name = (
            f"{self.permission.content_type.app_label}.{self.permission.codename}"
            if self.permission_id
            else ""
        )
        if (
            not self.group_id
            or not self.permission_id
            or permission_name not in QUALIFICATION_ALLOWED_PERMISSIONS
        ):
            raise ValidationError(
                "Only explicitly approved, non-CRUD custom action permissions may be qualification-derived."
            )
        if (
            self.group_id
            and self.permission_id
            and not self.group.permissions.filter(pk=self.permission_id).exists()
        ):
            raise ValidationError(
                "The permission must already be assigned to the selected bundle Group."
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


####################################################
# MemberQualification model
#
# Links a Member to a ClubQualificationType with a status and metadata.
# Tracks award date, expiration, and whether it was imported from legacy data.
#
# Fields:
# - member: Reference to Member.
# - qualification: Reference to ClubQualificationType.
# - is_qualified: Current qualification status.
# - instructor: Issuing instructor (optional).
# - date_awarded, expiration_date: Temporal fields.
# - notes: Optional text.
# - imported: Flag for legacy import.
####################################################


class MemberQualification(models.Model):
    member = models.ForeignKey(Member, on_delete=models.CASCADE)
    qualification = models.ForeignKey(ClubQualificationType, on_delete=models.CASCADE)
    is_qualified = models.BooleanField(default=True)
    instructor = models.ForeignKey(
        Member,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="issued_quals",
    )
    date_awarded = models.DateField(null=True, blank=True)
    expiration_date = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    # track legacy-imported quals
    imported = models.BooleanField(default=False)

    class Meta:
        db_table = "instructors_memberqualification"
        unique_together = ("member", "qualification")
        verbose_name = "Member qualification"
        verbose_name_plural = "Member qualifications"

    def __str__(self):
        return f"{self.member} – {self.qualification.code}"

    def rating_rule_error(self):
        """Return why this qualification may not be saved as it stands, or ``""``.

        - System qualifications change only through the app's own mirror.
        - Nobody can award or extend their own qualification, except through
          profile self-service when Site Configuration allows it
          (``_self_service_write``, set only by the profile view).
        """
        if self.__dict__.get("_system_write"):
            return ""
        qualification = self.qualification if self.qualification_id else None
        if qualification is not None and qualification.is_system_managed:
            return (
                f"{qualification.name} is kept up to date by the app and "
                "cannot be changed by hand."
            )
        if (
            self.instructor_id
            and self.instructor_id == self.member_id
            and self.is_qualified
            and not self.imported
            and not self.__dict__.get("_self_service_write")
        ):
            return "Nobody can award or extend their own qualification."
        return ""

    def clean(self):
        super().clean()
        error = self.rating_rule_error()
        if error:
            raise ValidationError(error)

    def save(self, *args, **kwargs):
        error = self.rating_rule_error()
        if error:
            raise ValidationError(error)
        if self._apply_default_validity() and kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = {*kwargs["update_fields"], "expiration_date"}
        return super().save(*args, **kwargs)

    def _apply_default_validity(self):
        """Fill in the expiry from the type's default validity; True if set."""
        if self.expiration_date or not self.is_qualified or self.imported:
            return False
        qualification = self.qualification if self.qualification_id else None
        months = qualification.default_validity_months if qualification else None
        if not months:
            return False
        from dateutil.relativedelta import relativedelta
        from django.utils import timezone

        awarded = self.date_awarded or timezone.localdate()
        self.expiration_date = awarded + relativedelta(months=months)
        return True

    @property
    def is_current(self):
        from django.utils import timezone

        return self.is_qualified and (
            self.expiration_date is None or self.expiration_date >= timezone.localdate()
        )


class RoleRatingRequirement(models.Model):
    """A qualification a role requires: holders without it current are not
    eligible."""

    role = models.ForeignKey(
        Role, on_delete=models.CASCADE, related_name="rating_requirements"
    )
    rating = models.ForeignKey(
        ClubQualificationType,
        on_delete=models.PROTECT,
        related_name="role_requirements",
        verbose_name="qualification",
    )

    class Meta:
        db_table = "instructors_roleratingrequirement"
        verbose_name = "Required qualification"
        verbose_name_plural = "Required qualifications"
        constraints = [
            models.UniqueConstraint(
                fields=("role", "rating"), name="unique_role_rating_requirement"
            )
        ]

    def __str__(self):
        return f"{self.role} requires {self.rating}"

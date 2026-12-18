import csv
import logging
from urllib.parse import unquote

from django import forms
from django.contrib import admin
from django.contrib.admin import SimpleListFilter
from django.contrib.auth.admin import GroupAdmin as DjangoGroupAdmin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.forms import UserChangeForm, UserCreationForm
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models, router, transaction
from django.db.models import Count
from django.http import HttpResponse
from django.utils.html import format_html, format_html_join
from import_export.admin import ImportExportModelAdmin
from reversion.admin import VersionAdmin
from tinymce.widgets import TinyMCE

from utils.admin_helpers import AdminHelperMixin

from .account_emails import send_account_setup_email
from .authorization import (
    has_membership_application_modify_access,
    has_membership_application_view_access,
)
from .models import (
    Badge,
    Biography,
    EmergencyContact,
    KioskAccessLog,
    KioskToken,
    Member,
    MemberBadge,
    MemberQualification,
    MemberRoleAssignmentEvent,
    Role,
    RoleAssignmentEvent,
    RoleMetadata,
    SafetyReport,
    VisitingPilotVisit,
)
from .models_applications import MembershipApplication
from .permission_sources import get_permission_sources
from .resources import (
    MEMBER_CSV_FIELDS,
    MEMBER_CSV_PRIVILEGE_FIELDS,
    MemberResource,
    SafeMemberImportResource,
    member_csv_value,
    serialize_contact_visibility,
    serialize_emergency_contacts,
)
from .role_audit import actor_scope
from .roles import has_flag
from .services.member_administration import (
    can_manage_members,
    protected_identity,
    restricted_fields,
    validate_changes,
    validate_new_member,
)
from .services.role_assignments import set_manual_role
from .utils.image_processing import generate_profile_thumbnails

logger = logging.getLogger(__name__)


def _instance_db(instance):
    """Return the database selected for an already-loaded model instance."""
    return instance._state.db or router.db_for_write(type(instance), instance=instance)


def _role_metadata_is_referenced(metadata):
    """Return whether a mailing list still uses this role's stable key."""
    if metadata is None:
        return False

    # Keep siteconfig out of module import time; it imports member-related code.
    from siteconfig.models import _mailing_list_uses_role_key

    return _mailing_list_uses_role_key(metadata.key, _instance_db(metadata))


class RoleMetadataInline(admin.StackedInline):
    """Optional role metadata editor for the Group admin.

    Metadata was added after Groups already existed, so the inline deliberately
    does not require a row.  This keeps legacy Groups manageable while making a
    metadata-backed custom role a one-page operation.
    """

    model = RoleMetadata
    fk_name = "group"
    verbose_name = "Group settings"
    verbose_name_plural = "Group settings"
    extra = 1
    max_num = 1
    can_delete = True
    filter_horizontal = ("managers",)
    autocomplete_fields = ("manager_group",)
    fields = (
        "key",
        "display_name",
        "description",
        ("kind", "sort_order"),
        ("show_badge", "badge_label", "badge_icon", "badge_class"),
        "join_policy",
        "manager_group",
        "managers",
        ("has_mailing_list", "mailing_list_name", "mailing_list_eligible"),
        ("is_builtin", "is_protected", "is_system_managed"),
        (
            "is_assignable",
            "admin_access",
            "qualification_permission_bundle",
        ),
    )

    def get_readonly_fields(self, request, obj=None):
        # A stable key and the provenance flags are immutable once metadata
        # exists.  obj is the parent Group supplied by InlineModelAdmin, so
        # check for the related row before making the fields read-only.
        readonly = (
            ["key", "is_builtin", "is_protected", "is_system_managed"]
            if obj
            and obj.pk
            and RoleMetadata.objects.using(_instance_db(obj))
            .filter(group_id=obj.pk)
            .exists()
            else []
        )
        if not request.user.is_superuser:
            # Access-granting settings stay superuser-only.
            readonly += [
                "is_builtin",
                "is_protected",
                "is_system_managed",
                "is_assignable",
                "admin_access",
                "qualification_permission_bundle",
            ]
        return tuple(dict.fromkeys(readonly))

    def _is_authorized(self, request):
        from members.group_policy import can_manage_group_settings

        return can_manage_group_settings(request.user)

    def has_view_permission(self, request, obj=None):
        return self._is_authorized(request)

    def has_add_permission(self, request, obj=None):
        return self._is_authorized(request)

    def has_change_permission(self, request, obj=None):
        return self._is_authorized(request)

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        if db_field.name == "managers":
            kwargs["queryset"] = Member.objects.filter(is_active=True).order_by(
                "last_name", "first_name"
            )
        return super().formfield_for_manytomany(db_field, request, **kwargs)

    def has_delete_permission(self, request, obj=None):
        if not self._is_authorized(request):
            return False
        if obj is None:
            return True
        try:
            metadata = obj.role_metadata
        except RoleMetadata.DoesNotExist:
            return True
        return not metadata.is_protected and not _role_metadata_is_referenced(metadata)


class GroupAdminForm(forms.ModelForm):
    """Reject permissions on a group members may join themselves."""

    class Meta:
        model = Group
        fields = "__all__"

    def clean(self):
        cleaned = super().clean()
        permissions = cleaned.get("permissions")
        if permissions is None:
            permissions = self.instance.permissions.all() if self.instance.pk else []
        policy = self.data.get("role_metadata-0-join_policy")
        if policy is None and self.instance.pk:
            settings = RoleMetadata.objects.filter(group_id=self.instance.pk).first()
            policy = settings.join_policy if settings else None
        if policy in (RoleMetadata.JOIN_REQUEST, RoleMetadata.JOIN_OPEN) and len(
            permissions
        ):
            raise ValidationError(
                "A group members can join themselves cannot grant permissions. "
                "Remove the permissions or set joining to 'Managers add members'."
            )
        return cleaned


class RoleListFilter(SimpleListFilter):
    title = "role"
    parameter_name = "role"

    def lookups(self, request, model_admin):
        return [(role.key, role.name) for role in Role.objects.filter(is_active=True)]

    def queryset(self, request, queryset):
        if self.value():
            from members.roles import held_role_q

            return queryset.filter(held_role_q(self.value()))
        return queryset


class SuperuserOnlyGroupAdmin(DjangoGroupAdmin):
    """Group admin for superusers and role managers (Webmasters).

    Role managers edit group settings; a group's Django permissions stay
    superuser-only.
    """

    form = GroupAdminForm
    inlines = (RoleMetadataInline,)
    search_fields = ("name", "role_metadata__display_name", "role_metadata__key")
    list_display = (
        "name",
        "group_kind",
        "join_policy",
        "member_count",
        "has_badge",
        "has_mailing_list",
    )

    def _is_authorized(self, request):
        from members.group_policy import can_manage_group_settings

        return can_manage_group_settings(request.user)

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related("role_metadata")
            .annotate(_member_count=Count("user", distinct=True))
        )

    def get_readonly_fields(self, request, obj=None):
        if request.user.is_superuser:
            return ()
        return ("permissions",)

    @admin.display(description="Kind")
    def group_kind(self, obj):
        settings = getattr(obj, "role_metadata", None)
        return settings.get_kind_display() if settings else "—"

    @admin.display(description="Joining")
    def join_policy(self, obj):
        settings = getattr(obj, "role_metadata", None)
        return settings.get_join_policy_display() if settings else "—"

    @admin.display(description="Members", ordering="_member_count")
    def member_count(self, obj):
        return obj._member_count

    @admin.display(description="Badge", boolean=True)
    def has_badge(self, obj):
        settings = getattr(obj, "role_metadata", None)
        return bool(settings and settings.show_badge)

    @admin.display(description="Mailing list", boolean=True)
    def has_mailing_list(self, obj):
        settings = getattr(obj, "role_metadata", None)
        return bool(settings and settings.has_mailing_list)

    def has_module_permission(self, request):
        return self._is_authorized(request)

    def has_view_permission(self, request, obj=None):
        return self._is_authorized(request)

    def has_add_permission(self, request):
        return self._is_authorized(request)

    def has_change_permission(self, request, obj=None):
        return self._is_authorized(request)

    def get_actions(self, request):
        # The bulk action calls queryset.delete() and cannot apply the
        # per-group protected/reference checks in has_delete_permission().
        actions = super().get_actions(request)
        actions.pop("delete_selected", None)
        return actions

    def has_delete_permission(self, request, obj=None):
        if not self._is_authorized(request):
            return False
        if obj is None:
            return True
        try:
            metadata = obj.role_metadata
        except RoleMetadata.DoesNotExist:
            return True
        return not metadata.is_protected and not _role_metadata_is_referenced(metadata)


# auth.contrib.admin registers Group with its generic GroupAdmin.  Replace it
# here so the existing Group permissions UI remains intact while adding the
# deliberately narrower bootstrap access policy and metadata inline.
if admin.site.is_registered(Group):
    admin.site.unregister(Group)
admin.site.register(Group, SuperuserOnlyGroupAdmin)


class RoleAdminForm(forms.ModelForm):
    class Meta:
        model = Role
        fields = "__all__"

    def clean_permissions(self):
        from members.roles import allowed_role_permissions

        permissions = self.cleaned_data.get("permissions")
        if permissions is None:
            return permissions
        allowed = allowed_role_permissions()
        bad = [
            f"{p.content_type.app_label}.{p.codename}"
            for p in permissions
            if f"{p.content_type.app_label}.{p.codename}" not in allowed
        ]
        if bad:
            raise ValidationError(
                "These permissions cannot be given through a role: " + ", ".join(bad)
            )
        return permissions

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("join_policy") != Role.JOIN_OPEN:
            return cleaned
        if "permissions" in cleaned:
            has_permissions = bool(cleaned["permissions"])
        else:
            has_permissions = bool(
                self.instance.pk and self.instance.permissions.exists()
            )
        if has_permissions:
            raise ValidationError(
                {
                    "join_policy": (
                        "A role that grants permissions cannot be taken on by "
                        "members themselves. Choose 'Members ask; a manager "
                        "approves' instead."
                    )
                }
            )
        return cleaned


def _required_rating_inline():
    from members.models import RoleRatingRequirement

    class RoleRatingRequirementInline(admin.TabularInline):
        model = RoleRatingRequirement
        extra = 1
        autocomplete_fields = ("rating",)
        verbose_name = "Required qualification"
        verbose_name_plural = "Required qualifications"

        def _ok(self, request):
            from members.group_policy import can_manage_group_settings

            return can_manage_group_settings(request.user)

        def has_view_permission(self, request, obj=None):
            return self._ok(request)

        def has_add_permission(self, request, obj=None):
            return self._ok(request)

        def has_change_permission(self, request, obj=None):
            return self._ok(request)

        def has_delete_permission(self, request, obj=None):
            return self._ok(request)

    return RoleRatingRequirementInline


@admin.register(Role)
class RoleAdmin(AdminHelperMixin, admin.ModelAdmin):
    """Roles: settings, required qualifications and holders.

    Superusers and role managers (Webmasters) edit roles; the permissions a
    role carries stay superuser-only and are limited to approved
    capabilities. Holders are assigned on each member's page.
    """

    form = RoleAdminForm
    list_display = (
        "name",
        "key",
        "holder_count",
        "not_eligible_count",
        "join_policy",
        "is_active",
    )
    search_fields = ("name", "key")
    filter_horizontal = ("permissions", "managers")
    readonly_fields = ("holders",)
    fieldsets = (
        (None, {"fields": ("name", "key", "description", "sort_order", "is_active")}),
        ("Who may hold it", {"fields": ("join_policy",)}),
        (
            "Badge and mailing list",
            {
                "fields": (
                    ("show_badge", "badge_label", "badge_icon", "badge_class"),
                    ("has_mailing_list", "mailing_list_name"),
                )
            },
        ),
        ("Managers", {"fields": ("manager_group", "managers")}),
        ("Permissions while eligible", {"fields": ("permissions",)}),
        ("Holders", {"fields": ("holders",)}),
    )
    admin_helper_message = (
        "Roles: duty roles with their own list of holders. Required "
        "qualifications decide eligibility; assign holders on each member's "
        "page, or let members take on or ask for a role from their profile."
    )

    def get_inlines(self, request, obj):
        return [_required_rating_inline()]

    def _is_authorized(self, request):
        from members.group_policy import can_manage_group_settings

        return can_manage_group_settings(request.user)

    def has_module_permission(self, request):
        return self._is_authorized(request)

    def has_view_permission(self, request, obj=None):
        return self._is_authorized(request)

    def has_add_permission(self, request):
        return self._is_authorized(request)

    def has_change_permission(self, request, obj=None):
        return self._is_authorized(request)

    def has_delete_permission(self, request, obj=None):
        return bool(
            self._is_authorized(request) and (obj is None or not obj.is_builtin)
        )

    def get_actions(self, request):
        actions = super().get_actions(request)
        actions.pop("delete_selected", None)
        return actions

    def get_readonly_fields(self, request, obj=None):
        readonly = ["holders"]
        if obj is not None:
            readonly.append("key")
        if not request.user.is_superuser:
            readonly.append("permissions")
        return readonly

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(_holders=Count("holdings"))

    @admin.display(description="Holders", ordering="_holders")
    def holder_count(self, obj):
        return obj._holders

    @admin.display(description="Not eligible")
    def not_eligible_count(self, obj):
        from members.roles import role_q

        holders = Member.objects.filter(holdings_role_q(obj.key))
        return holders.count() - holders.filter(role_q(obj.key)).count()

    @admin.display(description="Holders")
    def holders(self, obj):
        if not obj or not obj.pk:
            return "—"
        from members.roles import missing_ratings

        rows = []
        for holding in obj.holdings.select_related("member"):
            missing = missing_ratings(holding.member, obj.key)
            status = (
                "eligible"
                if not missing
                else "not eligible: needs " + ", ".join(r.name for r in missing)
            )
            rows.append((holding.member.full_display_name, status))
        if not rows:
            return "Nobody holds this role yet."
        return format_html_join(
            "", "<div>{} <span class='text-muted'>({})</span></div>", rows
        )


def holdings_role_q(role_key):
    from members.roles import held_role_q

    return held_role_q(role_key)


@admin.register(RoleAssignmentEvent)
class RoleAssignmentEventAdmin(admin.ModelAdmin):
    list_display = ("timestamp", "member_username", "role_key", "action", "actor")
    list_filter = ("action", "role_key")
    search_fields = ("member_username", "role_key")

    def has_module_permission(self, request):
        from members.group_policy import can_manage_group_settings

        return can_manage_group_settings(request.user)

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(MemberRoleAssignmentEvent)
class MemberRoleAssignmentEventAdmin(admin.ModelAdmin):
    """Read-only assignment history for the bootstrap administrator boundary."""

    list_display = (
        "timestamp",
        "action",
        "member_username",
        "group_name",
        "source",
        "source_key",
        "actor_username",
    )
    list_filter = ("action", "source")
    search_fields = (
        "member_username",
        "group_name",
        "role_key",
        "actor_username",
        "source_key",
    )
    ordering = ("-timestamp", "-pk")

    @staticmethod
    def _is_authorized(request):
        return bool(
            request.user and request.user.is_active and request.user.is_superuser
        )

    def has_module_permission(self, request):
        return self._is_authorized(request)

    def has_view_permission(self, request, obj=None):
        return self._is_authorized(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


# --- Register or replace social_django admin entries with helpful admin banners ---
try:
    from django.contrib import admin as django_admin
    from social_django.models import Association, Nonce, UserSocialAuth

    def register_or_replace(model, admin_class):
        """If model is already registered in admin, unregister it first, then register our admin_class."""
        try:
            if model in django_admin.site._registry:
                django_admin.site.unregister(model)
        except Exception as e:
            # If unregister fails for any reason, continue and attempt to register
            logging.warning(f"Failed to unregister model {model}: {e}")
        try:
            django_admin.site.register(model, admin_class)
        except Exception as e:
            # If register fails, don't block app startup
            logging.warning(f"Failed to register admin for model {model}: {e}")

    class UserSocialAuthAdmin(AdminHelperMixin, django_admin.ModelAdmin):
        list_display = ("user", "provider", "uid")
        search_fields = ("user__username", "provider", "uid")
        admin_helper_message = "UserSocialAuth: external account links for members. Review before unlinking."

    class AssociationAdmin(AdminHelperMixin, django_admin.ModelAdmin):
        # Association doesn't always have uniform fields across versions; show a compact repr
        list_display = ("__str__",)
        admin_helper_message = "Association: backend association records for OAuth providers. Edit with care."

    class NonceAdmin(AdminHelperMixin, django_admin.ModelAdmin):
        list_display = ("__str__",)
        admin_helper_message = "Nonce: one-time values used during OAuth handshakes. Typically safe to leave alone."

    register_or_replace(UserSocialAuth, UserSocialAuthAdmin)
    register_or_replace(Association, AssociationAdmin)
    register_or_replace(Nonce, NonceAdmin)
except ImportError as e:
    # social_django may not be available in some environments; skip registrations silently
    logging.info(f"social_django not available, skipping OAuth admin registration: {e}")
    pass

# Custom filter for Active/Not active status


class ActiveStatusFilter(SimpleListFilter):
    title = "Active status"
    parameter_name = "active"

    def lookups(self, request, model_admin):
        return (
            ("active", "Active"),
            ("not_active", "Not active"),
        )

    def queryset(self, request, queryset):
        if self.value() == "active":
            return queryset.filter(is_active=True)
        if self.value() == "not_active":
            return queryset.filter(is_active=False)
        return queryset


@admin.register(Biography)
class BiographyAdmin(admin.ModelAdmin):
    list_display = ("member", "updated_at")
    search_fields = ("member__first_name", "member__last_name", "member__email")
    ordering = ("-updated_at",)


#########################
# MemberBadgeAdmin Class

# This class defines the admin interface for the MemberBadge model.
# MemberBadge entries represent specific SSA or club badges awarded to members.

# Extends Django's base ModelAdmin to provide standard editing, filtering,
# and list display capabilities for managing badge records directly.

# Currently uses default behavior with no customizations, but can be extended
# to include list_display, search_fields, filters, or inline editing.


@admin.register(MemberBadge)
class MemberBadgeAdmin(admin.ModelAdmin):
    list_display = ("member", "badge", "date_awarded")
    list_filter = ("badge",)
    search_fields = ("member__first_name", "member__last_name", "badge__name")


#########################
# BadgeAdmin Class

# This class defines the admin interface for the Badge model, which represents
# all possible types of soaring badges that can be awarded to members (e.g., SSA A, B, C,
# club-specific achievements, etc.).

# Admin users can use this interface to create, edit, and manage badge definitions.

# Fields typically include badge name, code, description, and any categorization fields.


@admin.register(Badge)
class BadgeAdmin(admin.ModelAdmin):
    formfield_overrides = {
        models.TextField: {"widget": TinyMCE(attrs={"cols": 80, "rows": 10})},
    }
    list_display = ["name", "order", "parent_badge", "leg_count"]
    list_filter = ["parent_badge"]
    search_fields = ["name", "description"]
    autocomplete_fields = ["parent_badge"]

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        return queryset.annotate(_leg_count=models.Count("legs"))

    @admin.display(description="Legs")
    def leg_count(self, obj):
        """Display the number of legs for this badge."""
        return getattr(obj, "_leg_count", obj.legs.count())


#########################
# MemberBadgeInline Class

# Inline admin class for editing MemberBadge entries directly within the
# MemberAdmin form. Each MemberBadge links a member to a badge they've earned.

# This inline allows badge assignments to be made while editing a member.

# model: MemberBadge — the linking model between Member and Badge
# extra: Set to 0 to avoid displaying extra empty rows by default


class MemberBadgeInline(admin.TabularInline):
    model = MemberBadge
    extra = 1  # Show one empty row to add a badge
    autocomplete_fields = ["badge"]  # Optional: if you have lots of badges


class EmergencyContactInline(admin.TabularInline):
    model = EmergencyContact
    extra = 0


class MemberQualificationInline(admin.TabularInline):
    """The member's qualifications, shown read-only on the member page.

    Qualifications are awarded and changed under Members → Member
    qualifications (or the instructor tools), where the award rules apply.
    """

    model = MemberQualification
    fk_name = "member"
    extra = 0
    can_delete = False
    show_change_link = True
    fields = (
        "qualification",
        "is_qualified",
        "date_awarded",
        "expiration_date",
        "instructor",
        "notes",
    )
    readonly_fields = fields
    verbose_name = "Qualification"
    verbose_name_plural = "Qualifications"

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related("qualification", "instructor")
            .order_by("qualification__category", "qualification__name")
        )


#########################
# CustomMemberChangeForm Class

# This form is used by the Django admin interface when editing an existing Member.
# It extends Django's built-in UserChangeForm and allows customization of field
# display, validation, and behavior specific to the Member model.


# This form is referenced by MemberAdmin via the 'form' attribute.
class CustomMemberChangeForm(UserChangeForm):
    CONTACT_VISIBILITY_CHOICES = (
        ("inherit", "Use club default"),
        ("share", "Share"),
        ("hide", "Hide"),
    )

    contact_visibility_email = forms.ChoiceField(
        label="Email visibility",
        choices=CONTACT_VISIBILITY_CHOICES,
        help_text="Controls visibility to regular members.",
    )
    contact_visibility_phone = forms.ChoiceField(
        label="Phone visibility",
        choices=CONTACT_VISIBILITY_CHOICES,
        help_text="Controls visibility to regular members.",
    )
    contact_visibility_address = forms.ChoiceField(
        label="Address visibility",
        choices=CONTACT_VISIBILITY_CHOICES,
        help_text="Controls visibility to regular members.",
    )

    duty_roles = forms.ModelMultipleChoiceField(
        label="Roles",
        queryset=Role.objects.none(),
        widget=forms.CheckboxSelectMultiple,
        required=False,
        help_text=(
            "Ticking a role puts the member on its list. A member who lacks a "
            "qualification the role requires stays on the list but is not "
            "eligible."
        ),
    )

    class Meta:
        model = Member
        fields = (
            "username",
            "email",
            "first_name",
            "last_name",
            "membership_status",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "duty_roles" in self.fields:
            self.fields["duty_roles"].queryset = Role.objects.filter(is_active=True)
            if self.instance.pk:
                self.fields["duty_roles"].initial = list(
                    Role.objects.filter(holdings__member=self.instance)
                )
        visibility = self.instance.contact_visibility or {}
        for field in ("email", "phone", "address"):
            self.fields[f"contact_visibility_{field}"].initial = (
                "hide"
                if self.instance.redact_contact
                else visibility.get(field, "inherit")
            )

    def save(self, commit=True):
        member = super().save(commit=False)
        member.contact_visibility = {
            field: self.cleaned_data[f"contact_visibility_{field}"]
            for field in ("email", "phone", "address")
            if self.cleaned_data[f"contact_visibility_{field}"] != "inherit"
        }
        member.redact_contact = False
        if commit:
            member.save()
        return member


#########################
# CustomMemberCreationForm Class

# This form is used by the Django admin interface when creating a new Member.
# It extends Django's built-in UserCreationForm and adds any custom validation
# or additional fields required by the Member model.

# This form is referenced by MemberAdmin via the 'add_form' attribute.


class CustomMemberCreationForm(UserCreationForm):
    send_account_setup_email = forms.BooleanField(
        required=False,
        initial=True,
        help_text="Email the new member a secure link to choose their password.",
    )

    class Meta:
        model = Member
        fields = ("username", "email", "first_name", "last_name")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["password1"].required = False
        self.fields["password2"].required = False

    def clean(self):
        cleaned_data = super().clean()
        send_email = cleaned_data.get("send_account_setup_email")
        password1 = cleaned_data.get("password1")
        password2 = cleaned_data.get("password2")

        if send_email and not cleaned_data.get("email"):
            self.add_error(
                "email", "An email address is required to send an account setup email."
            )

        if not send_email and not password1:
            self.add_error(
                "password1",
                "A password is required when not sending an account setup email.",
            )

        if not send_email and not password2:
            self.add_error(
                "password2",
                "Password confirmation is required when not sending an account setup email.",
            )

        return cleaned_data

    def save(self, commit=True):
        member = super().save(commit=False)
        if self.cleaned_data.get(
            "send_account_setup_email"
        ) and not self.cleaned_data.get("password1"):
            member.set_unusable_password()
        if commit:
            member.save()
        return member


#########################
# MemberBadgeInline Class

# Inline admin class for displaying and editing related MemberBadge entries
# directly within the MemberAdmin form.

# model: MemberBadge — the related model that stores a member's earned badges
# extra: Sets the number of blank inline forms to display by default (0 = none)


#########################
# MemberAdmin Class

# This class customizes the Django admin interface for the Member model.
# It extends both VersionAdmin (from django-reversion) and UserAdmin to
# provide editable fields, filters, and auditing of all member-related changes.

# add_form: Custom form used when creating a new member
# form: Custom form used when editing an existing member
# model: The Member model associated with this admin interface
# inlines: Displays related member badges inline in the admin form

# list_display: Controls which fields are displayed in the list view
# search_fields: Enables search by first name, last name, email, and username
# list_filter: Adds sidebar filters for membership status and member roles

# fieldsets: Organizes fields into logical sections in the admin form
#   - "Personal Info": Basic name, contact, and nickname fields
#   - "Membership": Membership status and internal club roles (DO, instructor, etc.)
#   - "Other Info": Address, rating, and notes fields
#   - "Permissions": Built-in Django auth flags and group permissions
#   - "Important Dates": Tracks login history

# add_fieldsets: Defines fields used during initial member creation
#   (uses "wide" layout for better visual spacing)


@admin.register(Member)
class MemberAdmin(AdminHelperMixin, ImportExportModelAdmin, VersionAdmin, UserAdmin):
    # Groups whose membership still follows a duty flag. Office groups are
    # managed directly in the Groups panel; group membership is their only
    # record.
    legacy_role_groups = {}
    privilege_fields = set(MEMBER_CSV_PRIVILEGE_FIELDS) | {"duty_roles"}
    resource_classes = [MemberResource]
    actions = ["export_members_csv", "mark_inactive"]

    # Issue #1174: make the mobile-first contact precedence explicit.
    labels = {
        "mobile_phone": "Mobile Phone (preferred)",
        "phone": "Phone (fallback)",
    }
    help_texts = {
        "mobile_phone": "Preferred number for contact when provided.",
        "phone": "Fallback when no mobile number is on file.",
    }

    def get_form(self, request, obj=None, change=False, **kwargs):
        kwargs.setdefault("labels", self.labels)
        kwargs.setdefault("help_texts", self.help_texts)
        if obj is not None and not request.user.is_superuser:
            kwargs["exclude"] = (
                *self.get_readonly_fields(request, obj),
                *restricted_fields(request.user, obj),
            )
        form = super().get_form(request, obj, change=change, **kwargs)
        return self._checked_form(request, form, adding=obj is None)

    def get_changelist_form(self, request, **kwargs):
        return self._checked_form(
            request, super().get_changelist_form(request, **kwargs)
        )

    @staticmethod
    def _checked_form(request, base, *, adding=False):
        if request.user.is_superuser:
            return base

        class CheckedMemberForm(base):
            password = None

            def clean(self):
                data = super().clean()
                changes = {key: data[key] for key in self.changed_data if key in data}
                if adding:
                    validate_new_member(self.instance)
                elif not self.instance.pk:
                    raise ValidationError("Select an existing member.")
                elif changes:
                    validate_changes(request.user, self.instance, changes)
                return data

        return CheckedMemberForm

    @admin.action(description="Export selected members to CSV")
    def export_members_csv(self, request, queryset):
        fields = list(MEMBER_CSV_FIELDS)
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = "attachment; filename=members_export.csv"
        writer = csv.writer(response)
        writer.writerow(fields)
        for member in queryset.prefetch_related(
            "emergency_contacts", "groups__role_metadata", "role_holdings__role"
        ):
            row = [
                (
                    serialize_emergency_contacts(member)
                    if field == "emergency_contacts"
                    else (
                        serialize_contact_visibility(member)
                        if field == "contact_visibility"
                        else member_csv_value(member, field)
                    )
                )
                for field in fields
            ]
            writer.writerow(row)
        return response

    # Admin access (is_staff) is read-only here: it follows the "Admin access"
    # setting of the member's groups (members.staff_access).
    readonly_fields = (
        "profile_photo_preview",
        "redact_contact",
        "is_staff",
        "permission_source_summary",
    )

    add_form = CustomMemberCreationForm
    form = CustomMemberChangeForm
    inlines = [MemberBadgeInline, EmergencyContactInline, MemberQualificationInline]

    list_display = (
        "last_name",
        "first_name",
        "email",
        "membership_status",
        "redact_contact",
    )
    search_fields = ("first_name", "last_name", "email", "username")
    list_filter = (
        "membership_status",
        RoleListFilter,
        "groups",
        ActiveStatusFilter,
    )
    # Allow quick inline editing of membership status. `redact_contact` is
    # retired as a writable flag (see contact-privacy retirement): it is exposed
    # read-only so admins can still inspect it but cannot set the legacy
    # full-redaction override that members have no UI/endpoint to clear.
    list_editable = ("membership_status",)

    def get_changelist_instance(self, request):
        changelist = super().get_changelist_instance(request)
        if not can_manage_members(request.user):
            changelist.list_editable = ()
        return changelist

    # Allow filtering by redact flag in the admin sidebar
    list_filter = list_filter + ("redact_contact",)

    fieldsets = (
        (None, {"fields": ("username", "password")}),
        (
            "Personal Info",
            {
                "fields": (
                    "first_name",
                    "middle_initial",
                    "last_name",
                    "name_suffix",
                    "nickname",
                    "profile_photo",
                    "profile_photo_preview",
                    "email",
                    "phone",
                    "mobile_phone",
                    "emergency_contact",
                )
            },
        ),
        (
            "Membership",
            {
                "fields": (
                    "membership_status",
                    "date_joined",
                    "private_glider_checkride_date",
                )
            },
        ),
        (
            "Roles",
            {
                "description": (
                    "Duty roles. Each role keeps its own list of members and "
                    "may require qualifications."
                ),
                "fields": ("duty_roles",),
            },
        ),
        (
            "Groups",
            {
                "description": (
                    "Offices and lists of people. Ticking a group adds the "
                    "member to it; this is the only place office membership "
                    "is recorded."
                ),
                "fields": ("groups",),
            },
        ),
        (
            "Other Info",
            {
                "fields": (
                    "address",
                    "city",
                    "state_code",
                    "state_freeform",
                    "zip_code",
                    "country",
                    "pilot_certificate_number",
                    "SSA_member_number",
                    "ssa_url",
                    "glider_rating",
                    "private_notes",
                    "public_notes",
                    "contact_visibility_email",
                    "contact_visibility_phone",
                    "contact_visibility_address",
                    "redact_contact",
                )
            },
        ),
        (
            "Permissions",
            {
                "fields": (
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "user_permissions",
                    "permission_source_summary",
                )
            },
        ),
        ("Important Dates", {"fields": ("last_login",)}),
    )

    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": (
                    "username",
                    "email",
                    "first_name",
                    "last_name",
                    "password1",
                    "password2",
                    "send_account_setup_email",
                ),
            },
        ),
    )

    def has_delete_permission(self, request, obj=None):
        if (
            obj is not None
            and not request.user.is_superuser
            and (obj.pk == request.user.pk or protected_identity(obj))
        ):
            return False
        return super().has_delete_permission(request, obj)

    def revision_view(self, request, object_id, version_id, extra_context=None):
        # Reversion restores the full account before validating the edit form.
        if not request.user.is_superuser:
            raise PermissionDenied
        return super().revision_view(request, object_id, version_id, extra_context)

    def recover_view(self, request, version_id, extra_context=None):
        if not request.user.is_superuser:
            raise PermissionDenied
        return super().recover_view(request, version_id, extra_context)

    def _limited_member_editor(self, request):
        """All non-superuser member editors require field-level checks."""
        user = getattr(request, "user", None)
        return bool(
            user
            and user.is_active
            and not user.is_superuser
            and user.has_perm("members.change_member")
        )

    def has_import_permission(self, request):
        """Require an explicit member-import capability.

        django-import-export permits imports by default when no setting-level
        permission is configured. That default is unsafe for this admin,
        because the member CSV schema contains role fields. Member Managers
        receive the dedicated capability for profile imports, while only a
        superuser receives the complete role-capable resource.
        """
        user = getattr(request, "user", None)
        return bool(
            user
            and user.is_active
            and user.has_perm("members.change_member")
            and (user.is_superuser or user.has_perm("members.import_member"))
        )

    def get_import_resource_classes(self, request):
        """Prevent non-superuser imports from changing roles or privileges."""
        if getattr(request.user, "is_superuser", False):
            return super().get_import_resource_classes(request)
        return [SafeMemberImportResource]

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        if self._limited_member_editor(request) or not request.user.is_superuser:
            # Declared form fields survive fieldset filtering, so drop the
            # role selector explicitly for anyone who may not assign roles.
            from members.group_policy import can_manage_group_settings

            if self._limited_member_editor(request) or not can_manage_group_settings(
                request.user
            ):
                form.base_fields.pop("duty_roles", None)
        return form

    def get_fieldsets(self, request, obj=None):
        fieldsets = super().get_fieldsets(request, obj)
        if request.user.is_superuser or obj is None:
            return fieldsets
        restricted = restricted_fields(request.user, obj)
        return tuple(
            (
                title,
                {
                    **options,
                    "fields": tuple(
                        field
                        for field in options.get("fields", ())
                        if (field if isinstance(field, str) else field[0])
                        not in restricted
                    ),
                },
            )
            for title, options in fieldsets
        )

    def user_change_password(self, request, id, form_url=""):
        """Keep limited member editors from changing another account's password.

        ``UserAdmin`` exposes password changes through a separate URL, so
        removing the password field from the regular member form is not
        sufficient.  Limited editors may still use this endpoint for their
        own account; superusers retain the normal UserAdmin behavior.
        """
        user = self.get_object(request, unquote(id))
        if (
            user is not None
            and self._limited_member_editor(request)
            and user.pk != request.user.pk
        ):
            raise PermissionDenied
        return super().user_change_password(request, id, form_url)

    @admin.display(description="Current Photo")
    def profile_photo_preview(self, obj):
        if obj.profile_photo:
            return format_html(
                '<img src="{}" style="max-height:200px; border:1px solid #ccc;" />',
                obj.profile_photo.url,
            )
        return ""

    filter_horizontal = ("user_permissions",)

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        if db_field.name == "groups":
            kwargs.setdefault("widget", forms.CheckboxSelectMultiple)
            kwargs.setdefault(
                "queryset",
                Group.objects.select_related("role_metadata").order_by(
                    "role_metadata__kind", "role_metadata__sort_order", "name"
                ),
            )
        return super().formfield_for_manytomany(db_field, request, **kwargs)

    def get_search_results(self, request, queryset, search_term):
        # Show all members (active and inactive) in admin
        return super().get_search_results(request, queryset, search_term)

    # Short helper shown at top of member admin pages; full guidance lives in docs/admin/members_delete.md
    admin_helper_message = (
        "Members: manage member profiles and roles. <br>See member deletion guidance."
    )
    admin_helper_doc_url = "https://github.com/pietbarber/Manage2Soar/tree/main/members/docs/admin/members_delete.md"

    def get_actions(self, request):
        actions = super().get_actions(request)
        if not request.user.is_superuser:
            actions.pop("delete_selected", None)
            if not can_manage_members(request.user):
                actions.pop("mark_inactive", None)
        return actions

    @admin.action(description="Mark selected members inactive", permissions=["change"])
    def mark_inactive(self, request, queryset):
        from siteconfig.models import MembershipStatus

        using = queryset.db
        if not can_manage_members(request.user):
            raise PermissionDenied
        with transaction.atomic(using=using), actor_scope(request.user):
            if (
                not MembershipStatus.objects.using(using)
                .filter(name="Inactive", is_active=False)
                .exists()
            ):
                self.message_user(
                    request,
                    "No inactive status named Inactive is configured.",
                    level="ERROR",
                )
                return
            members = list(queryset.select_for_update().order_by("pk"))
            try:
                for member in members:
                    validate_changes(
                        request.user, member, {"membership_status": "Inactive"}
                    )
            except ValidationError as exc:
                self.message_user(request, exc.messages[0], level="ERROR")
                return
            for member in members:
                member.membership_status = "Inactive"
                # Superusers are exempt from automatic status synchronization.
                member.is_active = False
                member.save(
                    using=using, update_fields=["membership_status", "is_active"]
                )
                self.log_change(
                    request, member, "Changed membership status to Inactive."
                )
        self.message_user(request, f"Marked {len(members)} members as inactive.")

    def save_model(self, request, obj, form, change):
        """Generate thumbnails when a profile photo is uploaded via admin.

        Issue #479: When uploading photos via admin interface, thumbnails
        were not being generated. This ensures the same processing happens
        as when members upload their own photos.
        """
        # Save the pre-edit membership so save_related can distinguish a
        # direct admin grant from role synchronization.
        using = _instance_db(obj)
        if change and not request.user.is_superuser:
            original = Member.objects.using(using).select_for_update().get(pk=obj.pk)
            changes = {
                field.name: getattr(obj, field.name)
                for field in Member._meta.concrete_fields
                if getattr(original, field.name) != getattr(obj, field.name)
            }
            try:
                validate_changes(request.user, original, changes)
            except ValidationError as exc:
                raise PermissionDenied from exc
        obj._admin_groups_before = (
            set(obj.groups.db_manager(using).values_list("pk", flat=True))
            if obj.pk
            else set()
        )

        if "profile_photo" in form.changed_data and obj.profile_photo:
            try:
                thumbnails = generate_profile_thumbnails(obj.profile_photo)

                # Get base filename from original
                base_name = obj.profile_photo.name.split("/")[-1]

                # Save processed "original": resized/optimized (max 800x800) version replaces the upload
                obj.profile_photo.save(base_name, thumbnails["original"], save=False)

                # Save medium thumbnail (200x200) using same base filename as form upload
                obj.profile_photo_medium.save(
                    base_name,
                    thumbnails["medium"],
                    save=False,
                )

                # Save small thumbnail (64x64) using same base filename as form upload
                obj.profile_photo_small.save(
                    base_name,
                    thumbnails["small"],
                    save=False,
                )
            except (ValidationError, ValueError) as e:
                raise ValidationError(f"Photo processing failed: {e}")

        with transaction.atomic(using=using), actor_scope(request.user):
            super().save_model(request, obj, form, change)

        # Use the database of the saved instance for all subsequent related
        # reads and writes.  This matters when the admin is used with a
        # database router (and also records the alias for save_related).
        using = _instance_db(obj)
        obj._admin_db = using

        if not change and form.cleaned_data.get("send_account_setup_email"):
            transaction.on_commit(lambda: self._send_account_setup_email_safely(obj))

    @admin.display(description="Effective permissions and all sources")
    def permission_source_summary(self, obj):
        if obj is None or not obj.pk:
            return "Save the member before inspecting permission sources."

        breakdown = get_permission_sources(obj)
        lines = []
        if breakdown["superuser_override"]:
            lines.append("SUPERUSER OVERRIDE: all permissions")
        for permission, detail in breakdown["permissions"].items():
            state = "effective" if detail["effective"] else "not effective"
            lines.append(f"{permission} [{state}]")
            for source in detail["sources"]:
                source_type = source["type"]
                if source_type == "direct":
                    label = "direct member permission"
                elif source_type == "group":
                    role = source.get("role_label") or source["group_name"]
                    provenance = source.get("source")
                    source_key = source.get("source_key")
                    reason = (
                        f"{provenance}:{source_key}"
                        if source_key is not None
                        else provenance
                    )
                    label = f"Group {role} ({reason})"
                    if source.get("actor_id"):
                        label += f", actor member #{source['actor_id']}"
                elif source_type == "qualification":
                    label = (
                        "qualification "
                        f"{source['qualification_code']} "
                        f"(record #{source['member_qualification_id']})"
                    )
                else:
                    label = source_type
                if not source.get("effective", False):
                    reason = source.get("ineffective_reason")
                    label += f" [not effective{f': {reason}' if reason else ''}]"
                lines.append(f"  - {label}")
        if not lines:
            lines.append("No configured permission sources.")
        lines.append("")
        lines.append(breakdown["cache_warning"])
        return format_html(
            "<pre style='white-space: pre-wrap'>{}</pre>", "\n".join(lines)
        )

    def save_related(self, request, form, formsets, change):
        member = form.instance
        cleaned = getattr(form, "cleaned_data", None) or {}
        if (
            "duty_roles" in cleaned
            and "duty_roles" in getattr(form, "fields", {})
            and not self._limited_member_editor(request)
        ):
            from members.roles import assign_role, remove_role

            selected = set(cleaned["duty_roles"])
            held = set(Role.objects.filter(holdings__member=member))
            for role in selected - held:
                assign_role(member, role, actor=request.user)
            for role in held - selected:
                remove_role(member, role, actor=request.user)
        using = getattr(member, "_admin_db", None) or _instance_db(member)
        before = getattr(member, "_admin_groups_before", set())
        cleaned_data = getattr(form, "cleaned_data", None)
        # ModelForm.save_m2m would replace Groups before provenance is written.
        # Save every other M2M/inline normally, but route the Groups selection
        # exclusively through the source-specific manual role service.
        selected_groups = None
        if cleaned_data is not None and "groups" in cleaned_data:
            selected_groups = cleaned_data.pop("groups")
        try:
            super().save_related(request, form, formsets, change)
        finally:
            if selected_groups is not None:
                cleaned_data["groups"] = selected_groups

        # Changelist forms have no Groups field. Any differences here came
        # from synchronization, never from an explicit manual selection.
        if selected_groups is None and (
            cleaned_data is not None or not request.user.is_superuser
        ):
            return
        after = (
            {group.pk for group in selected_groups}
            if selected_groups is not None
            else set(member.groups.db_manager(using).values_list("pk", flat=True))
        )
        for group in Group.objects.using(using).filter(pk__in=after - before):
            # Legacy flag reconciliation owns this source while the flag is set.
            source_key = self.legacy_role_groups.get(group.name)
            if source_key and has_flag(member, source_key):
                continue
            set_manual_role(member, group, enabled=True, actor=request.user)
        # If an administrator disables a legacy flag but deliberately leaves
        # its canonical Group selected, convert that selected membership to an
        # explicit manual source now that legacy sync has removed its source.
        changed_fields = set(getattr(form, "changed_data", ()))
        for group in Group.objects.using(using).filter(pk__in=after):
            source_key = self.legacy_role_groups.get(group.name)
            if (
                source_key
                and source_key in changed_fields
                and not has_flag(member, source_key)
            ):
                set_manual_role(member, group, enabled=True, actor=request.user)
        for group in Group.objects.using(using).filter(pk__in=before - after):
            set_manual_role(member, group, enabled=False, actor=request.user)
            # The role-assignment backfill used this source for memberships
            # that had no recognizable legacy flag.  Removing a group in the
            # admin must revoke that source too, without touching any other
            # manual/status/legacy provenance.
            set_manual_role(
                member,
                group,
                enabled=False,
                actor=request.user,
                source_key="migration",
            )

    @staticmethod
    def _send_account_setup_email_safely(member):
        try:
            send_account_setup_email(member)
        except Exception:
            logger.exception(
                "Failed to send account setup email for admin-created member %s",
                member.pk,
            )


# --- MembershipApplication Admin ---


class ApplicationStatusFilter(SimpleListFilter):
    """Custom filter for membership application status with better grouping."""

    title = "application status"
    parameter_name = "status"

    def lookups(self, request, model_admin):
        return (
            ("active", "Active (Pending/Under Review/Need Info)"),
            ("pending", "Pending"),
            ("under_review", "Under Review"),
            ("additional_info_needed", "Additional Info Needed"),
            ("waitlisted", "Waitlisted"),
            ("approved", "Approved"),
            ("rejected", "Rejected"),
            ("withdrawn", "Withdrawn"),
        )

    def queryset(self, request, queryset):
        if self.value() == "active":
            return queryset.filter(
                status__in=["pending", "under_review", "additional_info_needed"]
            )
        elif self.value():
            return queryset.filter(status=self.value())
        return queryset


@admin.register(MembershipApplication)
class MembershipApplicationAdmin(AdminHelperMixin, VersionAdmin, admin.ModelAdmin):
    """
    Django admin interface for membership applications.
    Provides comprehensive view and search for all applications including withdrawn ones.
    """

    list_display = [
        "full_name",
        "email",
        "status_badge",
        "glider_rating",
        "submitted_at",
        "reviewed_at",
        "reviewed_by",
        "days_since_submission",
    ]

    list_filter = [
        ApplicationStatusFilter,
        "glider_rating",
        "has_private_pilot",
        "has_commercial_pilot",
        "has_cfi",
        "country",
        "submitted_at",
        "reviewed_at",
        "reviewed_by",
    ]

    search_fields = [
        "first_name",
        "last_name",
        "email",
        "phone",
        "city",
        "state",
        "application_id",
    ]

    # Issue #1174: make the mobile-first contact precedence explicit.
    labels = {
        "mobile_phone": "Mobile Phone (preferred)",
        "phone": "Phone (fallback)",
    }
    help_texts = {
        "mobile_phone": "Preferred number for contact when provided.",
        "phone": "Fallback when no mobile number is on file.",
    }

    readonly_fields = [
        "application_id",
        "submitted_at",
        "full_name",
        "address_display",
        "aviation_summary",
        "days_since_submission",
    ]

    fieldsets = (
        (
            "Application Info",
            {
                "fields": (
                    "application_id",
                    "status",
                    "submitted_at",
                    "reviewed_at",
                    "reviewed_by",
                    "days_since_submission",
                )
            },
        ),
        (
            "Personal Information",
            {
                "fields": (
                    ("first_name", "middle_initial", "last_name", "name_suffix"),
                    "email",
                    ("phone", "mobile_phone"),
                    "address_display",
                    "country",
                )
            },
        ),
        (
            "Emergency Contact",
            {
                "fields": (
                    "emergency_contact_name",
                    "emergency_contact_relationship",
                    "emergency_contact_phone",
                )
            },
        ),
        (
            "Aviation Experience",
            {
                "fields": (
                    "aviation_summary",
                    "pilot_certificate_number",
                    "glider_rating",
                    ("has_private_pilot", "has_commercial_pilot", "has_cfi"),
                    (
                        "total_flight_hours",
                        "glider_flight_hours",
                        "recent_flight_hours",
                    ),
                    "ssa_member_number",
                )
            },
        ),
        (
            "History & Background",
            {
                "fields": (
                    "previous_club_memberships",
                    ("previous_member_at_this_club", "previous_membership_details"),
                    ("insurance_rejection_history", "insurance_rejection_details"),
                    ("club_rejection_history", "club_rejection_details"),
                    ("aviation_incidents", "aviation_incident_details"),
                ),
                "classes": ("collapse",),
            },
        ),
        (
            "Goals & Comments",
            {
                "fields": (
                    "soaring_goals",
                    "availability",
                    "additional_comments",
                ),
                "classes": ("collapse",),
            },
        ),
        (
            "Management",
            {
                "fields": (
                    "admin_notes",
                    "waitlist_position",
                    "member_account",
                )
            },
        ),
    )

    date_hierarchy = "submitted_at"
    ordering = ["-submitted_at"]

    @admin.display(description="Name")
    def full_name(self, obj):
        """Display full name with suffix."""
        name_parts = [obj.first_name]
        if obj.middle_initial:
            name_parts.append(obj.middle_initial)
        name_parts.append(obj.last_name)
        if obj.name_suffix:
            name_parts.append(obj.name_suffix)
        return " ".join(name_parts)

    @admin.display(description="Status")
    def status_badge(self, obj):
        """Display status with color-coded badge."""
        colors = {
            "pending": "orange",
            "under_review": "blue",
            "additional_info_needed": "purple",
            "waitlisted": "gray",
            "approved": "green",
            "rejected": "red",
            "withdrawn": "darkgray",
        }
        color = colors.get(obj.status, "black")
        return format_html(
            '<span style="color: {}; font-weight: bold;">{}</span>',
            color,
            obj.get_status_display(),
        )

    @admin.display(description="Address")
    def address_display(self, obj):
        """Display formatted address."""
        parts = []
        if obj.address_line1:
            parts.append(obj.address_line1)
        if obj.address_line2:
            parts.append(obj.address_line2)
        city_state = []
        if obj.city:
            city_state.append(obj.city)
        if obj.state:
            city_state.append(obj.state)
        if city_state:
            parts.append(", ".join(city_state))
        if obj.zip_code:
            parts.append(obj.zip_code)
        if obj.country and obj.country != "USA":
            parts.append(obj.country)
        return "\n".join(parts)

    @admin.display(description="Aviation Experience")
    def aviation_summary(self, obj):
        """Display aviation experience summary."""
        summary = []
        if obj.glider_rating and obj.glider_rating != "none":
            summary.append(f"Glider: {obj.get_glider_rating_display()}")
        if obj.has_private_pilot:
            summary.append("Private Pilot")
        if obj.has_commercial_pilot:
            summary.append("Commercial Pilot")
        if obj.has_cfi:
            summary.append("CFI-G")
        if obj.total_flight_hours:
            summary.append(f"Total Hours: {obj.total_flight_hours}")
        if obj.glider_flight_hours:
            summary.append(f"Glider Hours: {obj.glider_flight_hours}")
        return "\n".join(summary) if summary else "No aviation experience"

    @admin.display(description="Submitted")
    def days_since_submission(self, obj):
        """Calculate days since application submission."""
        from django.utils import timezone

        days = (timezone.now() - obj.submitted_at).days
        return f"{days} days ago"

    def has_view_permission(self, request, obj=None):
        """Match admin read access to the application-management policy."""
        return has_membership_application_view_access(request.user)

    def has_module_permission(self, request):
        """Show the admin module to the same principals who may read it."""
        return self.has_view_permission(request)

    def has_add_permission(self, request):
        """Applications are submitted through the public application form."""
        return False

    def has_change_permission(self, request, obj=None):
        """Only member managers and webmasters may edit applications."""
        return has_membership_application_modify_access(request.user)

    def has_delete_permission(self, request, obj=None):
        """Restrict deletion - applications should be retained for records."""
        return False  # Never allow deletion of applications

    def get_actions(self, request):
        """Remove delete action since applications should never be deleted."""
        actions = super().get_actions(request)
        if "delete_selected" in actions:
            del actions["delete_selected"]
        return actions

    # Admin helper guidance
    admin_helper_message = (
        "Membership Applications: View and manage all membership applications including withdrawn ones. "
        "Applications are never deleted to preserve club records. Use the web interface at "
        "/members/applications/ for application review workflow."
    )


# =============================================================================
# Kiosk Token Admin (Issue #364)
# =============================================================================


@admin.register(KioskToken)
class KioskTokenAdmin(AdminHelperMixin, admin.ModelAdmin):
    """Admin interface for managing kiosk authentication tokens."""

    list_display = (
        "name",
        "user",
        "is_active",
        "is_device_bound_display",
        "last_used_at",
        "created_at",
    )
    list_filter = ("is_active", "landing_page")
    search_fields = ("name", "user__username", "user__first_name", "user__last_name")
    readonly_fields = (
        "token",
        "device_fingerprint",
        "created_at",
        "last_used_at",
        "last_used_ip",
        "magic_url_display",
    )
    fieldsets = (
        (
            None,
            {
                "fields": ("name", "user", "is_active", "landing_page"),
            },
        ),
        (
            "Magic URL",
            {
                "fields": ("magic_url_display",),
                "description": "Bookmark this URL on the kiosk device for passwordless access.",
            },
        ),
        (
            "Device Binding",
            {
                "fields": ("device_fingerprint",),
                "description": "Device fingerprint is set automatically on first use.",
            },
        ),
        (
            "Usage Tracking",
            {
                "fields": ("last_used_at", "last_used_ip", "created_at"),
            },
        ),
        (
            "Notes",
            {
                "fields": ("notes",),
                "classes": ("collapse",),
            },
        ),
    )
    actions = ["revoke_tokens", "regenerate_tokens", "unbind_devices"]

    @admin.display(description="Device Bound", boolean=True)
    def is_device_bound_display(self, obj):
        return obj.is_device_bound()

    @admin.display(description="Magic URL")
    def magic_url_display(self, obj):
        if obj.pk:
            from django.conf import settings

            # Get domain from settings or use placeholder
            # Note: We avoid django.contrib.sites to keep dependencies minimal
            domain = getattr(settings, "ALLOWED_HOSTS", ["localhost"])[0]
            if domain == "*":
                domain = "localhost:8001" if settings.DEBUG else "example.com"

            # Determine protocol for magic URL display
            # Prefer SECURE_SSL_REDIRECT setting over DEBUG flag to handle
            # staging/internal deployments correctly
            if getattr(settings, "SECURE_SSL_REDIRECT", False):
                protocol = "https"
            elif settings.DEBUG:
                protocol = "http"
            else:
                # Production without SSL redirect (e.g., behind load balancer)
                protocol = "https"

            url = obj.get_magic_url()
            full_url = f"{protocol}://{domain}{url}"
            return format_html(
                '<a href="{url}" target="_blank">{url}</a><br>'
                '<small class="text-muted">Copy this URL and bookmark it on the kiosk device.</small>',
                url=full_url,
            )
        return "Save to generate URL"

    @admin.action(description="Revoke selected tokens")
    def revoke_tokens(self, request, queryset):
        count = queryset.update(is_active=False)
        self.message_user(request, f"Revoked {count} kiosk token(s).")

    @admin.action(description="Regenerate tokens (new URLs)")
    def regenerate_tokens(self, request, queryset):
        count = 0
        for token in queryset:
            token.regenerate_token()
            count += 1
        self.message_user(
            request,
            f"Regenerated {count} token(s). Update bookmarks on affected devices.",
        )

    @admin.action(description="Unbind devices (allow re-binding)")
    def unbind_devices(self, request, queryset):
        count = queryset.update(device_fingerprint=None)
        self.message_user(
            request,
            f"Unbound {count} device(s). Tokens can now be bound to new devices.",
        )

    admin_helper_message = (
        "Kiosk Tokens: Manage passwordless authentication for dedicated kiosk devices. "
        "Each token is bound to a specific device fingerprint for security. "
        "Use 'Regenerate tokens' if a token URL is compromised, or 'Unbind devices' "
        "to allow a token to be used on a replacement device."
    )


@admin.register(KioskAccessLog)
class KioskAccessLogAdmin(admin.ModelAdmin):
    """Admin interface for viewing kiosk access audit logs."""

    list_display = (
        "timestamp",
        "kiosk_token",
        "status",
        "ip_address",
        "short_fingerprint",
    )
    list_filter = ("status", "timestamp", "kiosk_token")
    search_fields = ("token_value", "ip_address", "user_agent", "details")
    readonly_fields = (
        "kiosk_token",
        "token_value",
        "timestamp",
        "ip_address",
        "user_agent",
        "device_fingerprint",
        "status",
        "details",
    )
    date_hierarchy = "timestamp"
    ordering = ("-timestamp",)

    def has_add_permission(self, request):
        """Logs are created automatically, not manually."""
        return False

    def has_change_permission(self, request, obj=None):
        """Logs are read-only."""
        return False

    def has_delete_permission(self, request, obj=None):
        """
        Prevent deletion of kiosk access audit logs via admin.

        Audit logs are intended to be append-only to preserve the integrity of
        security investigations. If cleanup or retention management is needed,
        it should be implemented via a controlled archival/retention process
        (e.g., management command), not ad-hoc admin deletions.
        """
        return False

    @admin.display(description="Fingerprint")
    def short_fingerprint(self, obj):
        if obj.device_fingerprint:
            return obj.device_fingerprint[:12] + "..."
        return "-"


@admin.register(VisitingPilotVisit)
class VisitingPilotVisitAdmin(admin.ModelAdmin):
    """Admin interface for the visiting-pilot visit log used to enforce the yearly visit cap."""

    list_display = ("member", "visit_date", "logsheet", "created_at")
    list_filter = ("visit_date",)
    search_fields = ("member__first_name", "member__last_name", "member__email")
    date_hierarchy = "visit_date"
    ordering = ("-visit_date",)

    def has_add_permission(self, request):
        """Visits are logged automatically by the visiting-pilot signup flow."""
        return False


@admin.register(SafetyReport)
class SafetyReportAdmin(VersionAdmin, AdminHelperMixin, admin.ModelAdmin):
    """Admin interface for managing safety reports."""

    list_display = (
        "id",
        "get_reporter_display",
        "status",
        "observation_date",
        "location",
        "created_at",
        "reviewed_by",
    )
    list_filter = ("status", "is_anonymous", "created_at", "observation_date")
    search_fields = (
        "observation",
        "location",
        "reporter__first_name",
        "reporter__last_name",
        "reporter__username",
    )
    readonly_fields = ("created_at", "updated_at")
    date_hierarchy = "created_at"
    ordering = ("-created_at",)

    fieldsets = (
        (
            "Report Details",
            {
                "fields": (
                    "reporter",
                    "is_anonymous",
                    "observation",
                    "observation_date",
                    "location",
                )
            },
        ),
        (
            "Status & Review",
            {
                "fields": (
                    "status",
                    "reviewed_by",
                    "reviewed_at",
                )
            },
        ),
        (
            "Officer Notes",
            {
                "fields": (
                    "officer_notes",
                    "actions_taken",
                ),
                "classes": ("collapse",),
            },
        ),
        (
            "Timestamps",
            {
                "fields": ("created_at", "updated_at"),
                "classes": ("collapse",),
            },
        ),
    )

    admin_helper_message = (
        "Safety Reports: Member-submitted safety observations. "
        "Anonymous reports have the reporter field hidden. "
        "Use officer_notes for internal review comments."
    )

    @admin.display(description="Reporter")
    def get_reporter_display(self, obj):
        return obj.get_reporter_display()


# Qualification admin lives in its own module; import it so it registers.
from . import admin_qualifications  # noqa: E402,F401

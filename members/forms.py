import logging

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import PasswordResetForm
from django.contrib.auth.forms import SetPasswordForm as AuthSetPasswordForm
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.template import loader
from tinymce.widgets import TinyMCE

from utils.email import enforce_noreply_from_email

from .email_identity import email_matches, normalize_email
from .models import (
    Biography,
    ClubQualificationType,
    EmergencyContact,
    Member,
    MemberQualification,
    SafetyReport,
)
from .utils.image_processing import generate_profile_thumbnails

#########################
# MemberProfilePhotoForm Class

# Form for uploading or updating a member's profile photo.
# Used in the member directory or personal settings.
# Automatically generates medium (200x200) and small (64x64) thumbnails.

# Meta:
# - model: Member
# - fields: only includes profile_photo


class MemberProfilePhotoForm(forms.ModelForm):
    class Meta:
        model = Member
        fields = ["profile_photo"]

    def save(self, commit=True):
        """
        Save the profile photo and generate thumbnails.

        Generates both medium (200x200) and small (64x64) square thumbnails
        for efficient display in member lists and navigation.
        """
        instance = super().save(commit=False)

        # Check if a new photo was uploaded
        if "profile_photo" in self.changed_data and self.cleaned_data.get(
            "profile_photo"
        ):
            uploaded_file = self.cleaned_data["profile_photo"]

            try:
                # Generate all image sizes
                thumbnails = generate_profile_thumbnails(uploaded_file)

                # Save original (it's already handled by the form, but we use
                # the processed version for consistency)
                instance.profile_photo.save(
                    uploaded_file.name, thumbnails["original"], save=False
                )

                # Save medium thumbnail (upload path function adds directory prefix)
                instance.profile_photo_medium.save(
                    uploaded_file.name, thumbnails["medium"], save=False
                )

                # Save small thumbnail (upload path function adds directory prefix)
                instance.profile_photo_small.save(
                    uploaded_file.name, thumbnails["small"], save=False
                )
            except ValueError as e:
                # Re-raise as validation error so it shows in form
                raise ValidationError(str(e))

        if commit and self.changed_data:
            update_fields = ["profile_photo"]
            if "profile_photo" in self.changed_data and self.cleaned_data.get(
                "profile_photo"
            ):
                update_fields.extend(["profile_photo_medium", "profile_photo_small"])
            instance.save(update_fields=update_fields)

        return instance


#########################
# BiographyForm Class

# Form for creating or editing a member's rich text biography.
# Supports HTML input and optional image embedding via TinyMCE.

# Meta:
# - model: Biography
# - fields: includes body (HTML content of the biography)


class BiographyForm(forms.ModelForm):
    class Meta:
        model = Biography
        fields = ["content"]


# Formatting a member may use in their own public notes. Anything else
# (scripts, iframes, images, event handlers, styles) is stripped on save,
# because the notes are shown to every logged-in member.
PUBLIC_NOTES_ALLOWED_TAGS = [
    "p",
    "br",
    "strong",
    "b",
    "em",
    "i",
    "u",
    "s",
    "ul",
    "ol",
    "li",
    "a",
    "blockquote",
    "h3",
    "h4",
]
PUBLIC_NOTES_ALLOWED_ATTRIBUTES = {"a": ["href", "title"]}


class MemberPublicNotesForm(forms.ModelForm):
    """A member's own public notes, edited from their profile."""

    class Meta:
        model = Member
        fields = ["public_notes"]
        labels = {"public_notes": "Your public notes"}

    def clean_public_notes(self):
        import bleach

        notes = self.cleaned_data.get("public_notes") or ""
        cleaned = bleach.clean(
            notes,
            tags=PUBLIC_NOTES_ALLOWED_TAGS,
            attributes=PUBLIC_NOTES_ALLOWED_ATTRIBUTES,
            protocols=["http", "https", "mailto"],
            strip=True,
        ).strip()
        return cleaned or None


class EmergencyContactForm(forms.ModelForm):
    class Meta:
        model = EmergencyContact
        fields = [
            "name",
            "relationship",
            "home_phone",
            "mobile_phone",
            "preferred_contact_method",
            "preferred_contact_details",
            "address",
        ]
        widgets = {
            "address": forms.Textarea(attrs={"rows": 3, "class": "form-control"}),
            "preferred_contact_method": forms.Select(attrs={"class": "form-select"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if name not in self.Meta.widgets:
                field.widget.attrs["class"] = "form-control"


class EmergencyContactDeclineForm(forms.Form):
    confirmation = forms.CharField(
        help_text='Type "NO EMERGENCY CONTACT" to confirm.',
    )

    def clean_confirmation(self):
        confirmation = self.cleaned_data["confirmation"].strip().upper()
        if confirmation != "NO EMERGENCY CONTACT":
            raise ValidationError("Enter the confirmation phrase exactly.")
        return confirmation


#########################
# SetPasswordForm Class

# Custom form for allowing a logged-in user to set or update their password.
# Used when transitioning from OAuth to username/password authentication.

# Fields:
# - new_password1: new password
# - new_password2: confirmation of new password

# Methods:
# - clean(): validates that the two passwords match


class SetPasswordForm(forms.Form):
    new_password1 = forms.CharField(label="New password", widget=forms.PasswordInput)
    new_password2 = forms.CharField(
        label="Confirm new password", widget=forms.PasswordInput
    )

    def clean(self):
        cleaned_data = super().clean()
        p1 = cleaned_data.get("new_password1")
        p2 = cleaned_data.get("new_password2")
        if p1 and p2 and p1 != p2:
            raise ValidationError("Passwords do not match.")
        return cleaned_data


class DirectRecipientPasswordResetForm(PasswordResetForm):
    """Password reset form with OAuth account support.

    Password reset emails intentionally bypass EMAIL_DEV_MODE redirection so the
    member who requested access always receives the reset link directly.
    """

    def get_users(self, email):
        """Return active users matching email, including OAuth-only accounts.

        Django's default PasswordResetForm excludes users with unusable passwords.
        In this project, many members authenticate via OAuth first and therefore
        start with an unusable local password. They should still be able to use
        "Forgot your password?" to bootstrap a local password.
        """
        if not normalize_email(email):
            return []
        # Include inactive accounts in ambiguity detection: the identity rule
        # applies to every account, even before a tenant finishes migration.
        matches = list(email_matches(get_user_model()._default_manager.all(), email))
        if len(matches) > 1:
            logging.getLogger(__name__).error(
                "Password reset blocked: ambiguous email identity for member IDs %s",
                [user.pk for user in matches],
            )
            return []
        return [user for user in matches if user.is_active]

    def send_mail(
        self,
        subject_template_name,
        email_template_name,
        context,
        from_email,
        to_email,
        html_email_template_name=None,
    ):
        subject = loader.render_to_string(subject_template_name, context)
        subject = "".join(subject.splitlines())
        body = loader.render_to_string(email_template_name, context)
        normalized_from_email = enforce_noreply_from_email(from_email)

        email_message = EmailMultiAlternatives(
            subject=subject,
            body=body,
            from_email=normalized_from_email,
            to=[normalize_email(to_email)],
        )

        if html_email_template_name is not None:
            html_email = loader.render_to_string(html_email_template_name, context)
            email_message.attach_alternative(html_email, "text/html")

        email_message.send()


class PasswordResetConfirmForm(AuthSetPasswordForm):
    """Save password resets without overwriting concurrent member changes."""

    def save(self, commit=True):
        self.user.set_password(self.cleaned_data["new_password1"])
        if commit:
            self.user.save(update_fields=["password"])
        return self.user


#########################
# SafetyReportForm Class

# Form for submitting safety observations.
# Members can optionally submit anonymously.

# Related: Issue #554 - Add Safety Report form accessible to any member


class SafetyReportForm(forms.ModelForm):
    """Form for members to submit safety observations."""

    class Meta:
        model = SafetyReport
        fields = ["observation", "observation_date", "location", "is_anonymous"]
        widgets = {
            "observation": TinyMCE(
                attrs={
                    "cols": 80,
                    "rows": 10,
                    "placeholder": "Describe what you observed...",
                },
            ),
            "observation_date": forms.DateInput(
                attrs={
                    "type": "date",
                    "class": "form-control",
                },
            ),
            "location": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "e.g., Runway, Launch area, Tie-down area",
                },
            ),
            "is_anonymous": forms.CheckboxInput(
                attrs={
                    "class": "form-check-input",
                },
            ),
        }
        labels = {
            "observation": "What did you observe?",
            "observation_date": "When did this occur? (optional)",
            "location": "Where did this occur? (optional)",
            "is_anonymous": "Submit anonymously",
        }
        help_texts = {
            "observation": "Describe the safety concern in as much detail as possible.",
            "is_anonymous": (
                "If checked, your identity will not be recorded with this report. "
                "Be honest - anonymous reports are taken seriously."
            ),
        }


# SafetyReportOfficerForm Class

# Form for safety officers to update report status, notes, and actions taken.
# Related: Issue #585 - Safety Officer Interface


class SafetyReportOfficerForm(forms.ModelForm):
    """Form for safety officers to update safety reports."""

    class Meta:
        model = SafetyReport
        fields = ["status", "officer_notes", "actions_taken"]
        widgets = {
            "status": forms.Select(
                attrs={
                    "class": "form-select",
                },
            ),
            "officer_notes": TinyMCE(
                attrs={
                    "cols": 80,
                    "rows": 6,
                },
            ),
            "actions_taken": TinyMCE(
                attrs={
                    "cols": 80,
                    "rows": 6,
                },
            ),
        }
        labels = {
            "status": "Report Status",
            "officer_notes": "Internal Notes (not visible to reporter)",
            "actions_taken": "Actions Taken",
        }
        help_texts = {
            "officer_notes": "These notes are only visible to safety officers.",
            "actions_taken": "Describe what actions were taken to address this concern.",
        }


class MyQualificationForm(forms.ModelForm):
    """A member adding or editing one of their own qualifications.

    Used only when Site Configuration lets members edit their own
    qualifications. Qualifications the app keeps up to date (system ones)
    are never offered here.
    """

    class Meta:
        model = MemberQualification
        fields = ("qualification", "date_awarded", "expiration_date", "notes")
        widgets = {
            "date_awarded": forms.DateInput(attrs={"type": "date"}),
            "expiration_date": forms.DateInput(attrs={"type": "date"}),
            "notes": forms.Textarea(attrs={"rows": 2}),
        }
        help_texts = {
            "expiration_date": (
                "Leave blank to use the qualification's usual validity, or if "
                "it does not expire."
            ),
        }

    def __init__(self, *args, member, **kwargs):
        super().__init__(*args, **kwargs)
        self.member = member
        choices = ClubQualificationType.objects.filter(
            is_obsolete=False, is_system_managed=False
        ).order_by("category", "name")
        if self.instance.pk:
            choices = choices.filter(pk=self.instance.qualification_id)
            self.fields["qualification"].disabled = True
        else:
            choices = choices.exclude(
                pk__in=MemberQualification.objects.filter(member=member).values(
                    "qualification_id"
                )
            )
        self.fields["qualification"].queryset = choices
        self.fields["qualification"].label = "Qualification"
        for name, field in self.fields.items():
            css = "form-select" if name == "qualification" else "form-control"
            field.widget.attrs.setdefault("class", css)

    def clean(self):
        cleaned = super().clean()
        awarded = cleaned.get("date_awarded")
        expires = cleaned.get("expiration_date")
        if awarded and expires and expires < awarded:
            self.add_error("expiration_date", "The expiry is before the award date.")
        return cleaned

    def _post_clean(self):
        # The member enters it themselves; the profile view only builds this
        # form when Site Configuration allows it.
        self.instance.member = self.member
        self.instance.instructor = self.member
        self.instance.is_qualified = True
        self.instance._self_service_write = True
        super()._post_clean()

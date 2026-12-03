"""Ratings: glider-rating mirror, self-award block, default validity, expiry."""

from datetime import date, timedelta

import pytest
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from instructors.forms import BulkQualificationAssignForm, QualificationAssignForm
from instructors.models import ClubQualificationType, MemberQualification
from members.models import Member


def system_rating(value):
    return ClubQualificationType.objects.get(
        is_system_managed=True, glider_rating_value=value
    )


@pytest.fixture
def pilot(db):
    return Member.objects.create_user(
        username="pilot",
        password="pw",
        membership_status="Full Member",
        glider_rating="private",
    )


@pytest.fixture
def instructor(db):
    member = Member.objects.create_user(
        username="cfig",
        password="pw",
        membership_status="Full Member",
        glider_rating="commercial",
    )
    member.user_permissions.add(
        Permission.objects.get(codename="can_bulk_assign_qualification")
    )
    return Member.objects.get(pk=member.pk)


@pytest.fixture
def cfi_rating(db):
    return ClubQualificationType.objects.create(
        code="CFI-G", name="CFI Glider", category="instruction"
    )


@pytest.mark.django_db
def test_system_ratings_are_seeded(db):
    values = set(
        ClubQualificationType.objects.filter(is_system_managed=True).values_list(
            "glider_rating_value", flat=True
        )
    )
    assert {"student", "private", "commercial"} <= values


@pytest.mark.django_db
def test_glider_rating_is_mirrored_into_system_ratings(pilot):
    private = MemberQualification.objects.get(
        member=pilot, qualification=system_rating("private")
    )
    assert private.is_qualified

    pilot.glider_rating = "commercial"
    pilot.save()

    private.refresh_from_db()
    assert not private.is_qualified
    assert MemberQualification.objects.get(
        member=pilot, qualification=system_rating("commercial")
    ).is_qualified


@pytest.mark.django_db
def test_system_ratings_cannot_be_changed_by_hand(pilot, instructor):
    with pytest.raises(ValidationError):
        MemberQualification.objects.update_or_create(
            member=pilot,
            qualification=system_rating("commercial"),
            defaults={"is_qualified": True, "instructor": instructor},
        )
    form = QualificationAssignForm(instructor=instructor, student=pilot)
    assert (
        not form.fields["qualification"]
        .queryset.filter(is_system_managed=True)
        .exists()
    )


@pytest.mark.django_db
def test_nobody_can_award_their_own_rating(instructor, cfi_rating):
    with pytest.raises(ValidationError, match="own rating"):
        MemberQualification.objects.create(
            member=instructor,
            qualification=cfi_rating,
            instructor=instructor,
            is_qualified=True,
        )
    form = QualificationAssignForm(
        data={"qualification": cfi_rating.pk, "is_qualified": "on"},
        instructor=instructor,
        student=instructor,
    )
    assert not form.is_valid()


@pytest.mark.django_db
def test_bulk_assign_skips_the_person_recording(pilot, instructor, cfi_rating):
    form = BulkQualificationAssignForm(
        data={
            "qualification": cfi_rating.pk,
            "date_awarded": date.today().isoformat(),
            "members": [pilot.pk, instructor.pk],
        }
    )
    assert form.is_valid(), form.errors
    created, updated = form.save(instructor=instructor)
    assert (created, updated) == (1, 0)
    assert form.skipped_self
    assert not MemberQualification.objects.filter(
        member=instructor, qualification=cfi_rating
    ).exists()


@pytest.mark.django_db
def test_default_validity_sets_expiry(pilot, instructor):
    flight_review = ClubQualificationType.objects.create(
        code="FR", name="Flight review", default_validity_months=24
    )
    row = MemberQualification.objects.create(
        member=pilot,
        qualification=flight_review,
        instructor=instructor,
        date_awarded=date(2026, 1, 15),
    )
    assert row.expiration_date == date(2028, 1, 15)

    row, _ = MemberQualification.objects.update_or_create(
        member=pilot,
        qualification=flight_review,
        defaults={"date_awarded": date(2026, 6, 1), "expiration_date": None},
    )
    row.refresh_from_db()
    assert row.expiration_date == date(2028, 6, 1)


@pytest.mark.django_db
def test_expiring_ratings_page(client, pilot, instructor, cfi_rating):
    today = timezone.localdate()
    MemberQualification.objects.create(
        member=pilot,
        qualification=cfi_rating,
        instructor=instructor,
        expiration_date=today + timedelta(days=10),
    )
    later = ClubQualificationType.objects.create(code="LATER", name="Later one")
    MemberQualification.objects.create(
        member=pilot,
        qualification=later,
        instructor=instructor,
        expiration_date=today + timedelta(days=200),
    )
    client.force_login(instructor)
    response = client.get(reverse("instructors:expiring_ratings"))
    assert response.status_code == 200
    assert b"CFI Glider" in response.content
    assert b"Later one" not in response.content

    client.force_login(pilot)
    assert client.get(reverse("instructors:expiring_ratings")).status_code == 403


@pytest.mark.django_db
def test_mirror_does_not_notify_member(pilot):
    from notifications.models import Notification

    pilot.glider_rating = "commercial"
    pilot.save()
    assert not Notification.objects.filter(
        user=pilot, message__contains="Glider:"
    ).exists()

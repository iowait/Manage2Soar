import pytest
from django.core.cache import cache

from members.templatetags import member_extras
from members.utils.roles import get_member_role_metadata
from siteconfig.cache_contract import SITECONFIG_DEFERRED_CACHE_KEY
from siteconfig.models import SiteConfiguration


class DummyMember:
    instructor = True


@pytest.mark.django_db
def test_get_member_role_metadata_uses_cached_site_configuration(
    django_assert_num_queries,
):
    cache.delete(SITECONFIG_DEFERRED_CACHE_KEY)
    SiteConfiguration.objects.create(
        club_name="Test Club",
        domain_name="test.example.com",
        club_abbreviation="TC",
        instructor_title="Chief Instructor",
    )

    with django_assert_num_queries(1):
        first = get_member_role_metadata()
    with django_assert_num_queries(0):
        second = get_member_role_metadata()

    assert first[1]["label"] == "Chief Instructor"
    assert second[1]["label"] == "Chief Instructor"


@pytest.mark.django_db
def test_get_member_role_metadata_uses_deferred_siteconfig_cache_key():
    cache.delete(SITECONFIG_DEFERRED_CACHE_KEY)
    SiteConfiguration.objects.create(
        club_name="Test Club",
        domain_name="test.example.com",
        club_abbreviation="TC",
        instructor_title="Chief Instructor",
        webcam_snapshot_url="https://user:pass@example.com/webcam.jpg",
    )

    get_member_role_metadata()

    assert cache.get(SITECONFIG_DEFERRED_CACHE_KEY) is not None


@pytest.mark.django_db
def test_get_member_role_metadata_caches_missing_configuration(
    django_assert_num_queries,
):
    SiteConfiguration.objects.all().delete()
    cache.delete(SITECONFIG_DEFERRED_CACHE_KEY)

    with django_assert_num_queries(1):
        first = get_member_role_metadata()
    with django_assert_num_queries(0):
        second = get_member_role_metadata()

    assert first[0]["label"] == "Tow Pilot"
    assert second[0]["label"] == "Tow Pilot"


@pytest.mark.django_db
def test_render_duties_escapes_configured_role_labels():
    from members.models import Member, Role, RoleAssignment

    cache.clear()
    role = Role.objects.create(
        key="scripty", name="Scripty", badge_label='<script>alert("x")</script>'
    )
    member = Member.objects.create_user(
        username="scripty", password="pw", membership_status="Full Member"
    )
    RoleAssignment.objects.create(member=member, role=role)
    member.clear_role_cache()

    rendered = str(member_extras.render_duties(member))

    assert "<script>" not in rendered
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in rendered


@pytest.mark.django_db
def test_get_member_role_metadata_uses_configured_secretary_and_treasurer_titles():
    cache.delete(SITECONFIG_DEFERRED_CACHE_KEY)
    SiteConfiguration.objects.create(
        club_name="Test Club",
        domain_name="test.example.com",
        club_abbreviation="TC",
        secretary_title="Records Officer",
        treasurer_title="Cash",
    )

    roles = get_member_role_metadata()
    secretary = next(role for role in roles if role["field"] == "secretary")
    treasurer = next(role for role in roles if role["field"] == "treasurer")

    assert secretary["label"] == "Records Officer"
    assert treasurer["label"] == "Cash"


@pytest.mark.django_db
def test_duty_badge_legend_uses_configured_secretary_and_treasurer_titles():
    cache.delete("site_configuration")
    SiteConfiguration.objects.create(
        club_name="Test Club",
        domain_name="test.example.com",
        club_abbreviation="TC",
        secretary_title="Records Officer",
        treasurer_title="Cash",
    )

    rendered = str(member_extras.duty_badge_legend())

    assert "Records Officer" in rendered
    assert "Cash" in rendered


@pytest.mark.django_db
def test_badge_legend_lists_roles_and_groups_dynamically():
    from django.contrib.auth.models import Group

    from members.models import Role, RoleMetadata

    cache.clear()
    Role.objects.create(
        key="wing_runner",
        name="Wing Runner",
        description="Runs the wing on launch.",
        badge_icon="bi-wind",
        badge_class="bg-info",
    )
    Role.objects.create(key="hidden_role", name="Hidden Role", show_badge=False)
    campers = Group.objects.create(name="Campers")
    RoleMetadata.objects.create(
        group=campers,
        key="campers",
        display_name="Campers",
        kind="list",
        show_badge=True,
        badge_icon="bi-tree",
        description="Weekend campers.",
    )

    rendered = str(member_extras.duty_badge_legend())

    assert "Participation Badge Legend" in rendered
    assert "Role Badge Legend" not in rendered
    assert "Wing Runner" in rendered and "bi-wind" in rendered
    assert "Runs the wing on launch." in rendered
    assert "Hidden Role" not in rendered
    assert "Campers" in rendered and "Weekend campers." in rendered
    assert "Duties" in rendered and "Lists" in rendered


@pytest.mark.django_db
def test_custom_role_badge_shows_for_eligible_holder():
    from members.models import Member, Role, RoleAssignment

    cache.clear()
    role = Role.objects.create(
        key="wing_runner", name="Wing Runner", badge_icon="bi-wind"
    )
    member = Member.objects.create_user(
        username="wr", password="pw", membership_status="Full Member"
    )
    RoleAssignment.objects.create(member=member, role=role)
    member.clear_role_cache()

    assert "Wing Runner" in str(member_extras.render_duties(member))


@pytest.mark.django_db
def test_badge_legend_aligns_descriptions_and_names_requirements():
    from members.models import ClubQualificationType, Role, RoleRatingRequirement

    cache.clear()
    plain = Role.objects.create(key="greeter", name="Greeter")
    towing = Role.objects.create(
        key="tug_driver", name="Tug Driver", description="Flies the tow plane."
    )
    cfi = ClubQualificationType.objects.create(code="TOW", name="Tow Endorsement")
    RoleRatingRequirement.objects.create(role=towing, rating=cfi)

    rendered = str(member_extras.duty_badge_legend())

    assert "<dl class='badge-legend'>" in rendered
    assert "Flies the tow plane. Needs Tow Endorsement." in rendered
    assert plain.name in rendered and "Duty role." in rendered
    assert "Duty roles members hold" in rendered

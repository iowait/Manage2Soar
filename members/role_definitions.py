"""Canonical built-in role metadata and migrated capability grants.

Historical migrations remain the replayable record of how existing databases
were changed. This module is the current registry for runtime code and future
role/capability changes; it must stay keyed by stable role keys rather than
editable Group display names.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class RoleDefinition:
    key: str
    group_name: str
    display_name: str
    sort_order: int
    legacy_flag: str | None = None


CANONICAL_ROLES = (
    RoleDefinition(
        "instructor_admins", "Instructor Admins", "Instructor Admins", 10, "instructor"
    ),
    RoleDefinition("webmasters", "Webmasters", "Webmasters", 20, "webmaster"),
    RoleDefinition(
        "member_managers", "Member Managers", "Member Managers", 30, "member_manager"
    ),
    RoleDefinition(
        "rostermeisters", "Rostermeisters", "Rostermeisters", 40, "rostermeister"
    ),
    RoleDefinition("secretary", "Secretary", "Secretary", 50, "secretary"),
    RoleDefinition("treasurer", "Treasurer", "Treasurer", 60, "treasurer"),
    RoleDefinition("directors", "Directors", "Directors", 25, "director"),
    RoleDefinition(
        "safety_officers", "Safety Officers", "Safety Officers", 30, "safety_officer"
    ),
)

ROLE_BY_KEY = {role.key: role for role in CANONICAL_ROLES}
ROLE_BY_GROUP_NAME = {role.group_name: role for role in CANONICAL_ROLES}

# Mailing-list audiences are presented as singular role names. Keep these
# labels separate from Group display names because the latter are also used in
# administration and audit contexts where the canonical plural names are
# useful.
MAILING_LIST_ROLE_LABELS = {
    "instructor_admins": "Instructor Admin",
    "webmasters": "Webmaster",
    "member_managers": "Member Manager",
    "rostermeisters": "Rostermeister",
    "safety_officers": "Safety Officer",
    "directors": "Director",
    "secretary": "Secretary",
    "treasurer": "Treasurer",
}


def mailing_list_role_label(role):
    """Return the user-facing singular label for a mailing-list role."""
    return MAILING_LIST_ROLE_LABELS.get(role.key, role.display_name)


# Office names (as used by office_q and member.in_office) and the stable role
# key of each office Group; group membership is the only record.
OFFICE_FLAG_ROLE_KEYS = {
    "director": "directors",
    "treasurer": "treasurer",
    "secretary": "secretary",
    "webmaster": "webmasters",
    "member_manager": "member_managers",
    "rostermeister": "rostermeisters",
    "safety_officer": "safety_officers",
    "stats_monger": "stats_mongers",
}
OFFICE_FLAGS = tuple(OFFICE_FLAG_ROLE_KEYS)

# Group names for office keys that are not in CANONICAL_ROLES.
EXTRA_OFFICE_GROUP_NAMES = {"stats_mongers": "Stats Mongers"}

# Default badge settings (show, label, icon, css class) for the built-in office
# groups. A blank label falls back to the club's configured title (secretary,
# treasurer) or the group's display name. Migration 0061 keeps its own frozen
# copy of these values.
OFFICE_BADGE_DEFAULTS = {
    "directors": (True, "Director", "bi-person-badge", "bg-danger"),
    "member_managers": (True, "Member Manager", "bi-person-rolodex", "bg-purple"),
    "webmasters": (True, "Webmaster", "bi-globe", "bg-dark"),
    "secretary": (True, "", "bi-pen", "bg-secondary"),
    "treasurer": (True, "", "bi-cash-coin", "bg-success"),
    "rostermeisters": (
        False,
        "Rostermeister",
        "bi-calendar-check",
        "bg-info text-dark",
        "knowledgetest.start_unassigned_written_test",
        "knowledgetest.delete_any_written_test_attempt",
        "knowledgetest.view_recent_written_tests",
        "knowledgetest.delete_any_pending_written_test_assignment",
        "members.can_manage_visiting_pilots",
    ),
    "safety_officers": (
        False,
        "Safety Officer",
        "bi-shield-check",
        "bg-warning text-dark",
    ),
    "stats_mongers": (False, "Stats Monger", "bi-graph-up", "bg-secondary"),
}

# Built-in groups whose "Admin access" setting starts ticked when a club is
# first set up (or a built-in group is recreated). These are defaults only:
# once the group settings exist, admin access is read from the table
# (members.staff_access) and never from this list.
DEFAULT_ADMIN_ACCESS_ROLE_KEYS = frozenset(
    {
        "instructor_admins",
        "webmasters",
        "member_managers",
        "rostermeisters",
        "secretary",
        "treasurer",
    }
)

# No flag synchronizes into a Group any more: offices are group membership
# and duty roles are role lists. Instructor Admins is managed directly.
LEGACY_SYNC_ROLES = ()

# Capability grants migrated after the original Group permission seed. The
# written-test, roster-message, all-swaps and visiting-pilot grants on the
# admin-access offices replaced the old "admin access counts as permission"
# shortcut (migration 0072), so those offices keep what they could do. Keep
# this allowlist explicit so new migrations can extend one registry and parity
# tests can verify that the database still reflects it.
CAPABILITY_GRANTS = {
    "treasurer": (
        "billing.can_manage_billing",
        "logsheet.can_manage_logsheet_finances",
        "logsheet.can_export_logsheet_finances",
        "logsheet.can_unfinalize_logsheet",
        "members.view_privileged_contact",
        "duty_roster.view_all_swap_requests",
        "duty_roster.can_manage_any_swap",
        "duty_roster.can_edit_roster_message",
        "knowledgetest.start_unassigned_written_test",
        "knowledgetest.delete_any_written_test_attempt",
        "knowledgetest.view_recent_written_tests",
        "knowledgetest.delete_any_pending_written_test_assignment",
        "members.can_manage_visiting_pilots",
    ),
    "safety_officers": (
        "members.access_safety_reports",
        "members.view_safetyreport",
        "members.change_safetyreport",
        "members.can_review_safety_report",
        "members.can_view_safety_dashboard",
        "members.can_bulk_assign_qualification",
    ),
    "directors": (
        "members.view_membership_applications",
        "cms.view_page",
        "cms.change_page",
        "duty_roster.view_duty_delinquents",
    ),
    "rostermeisters": (
        "duty_roster.edit_dutyroster_message",
        "duty_roster.can_edit_roster_message",
        "duty_roster.can_generate_roster",
        "duty_roster.can_edit_roster",
        "duty_roster.view_duty_delinquents",
        "duty_roster.view_all_swap_requests",
        "duty_roster.can_manage_any_swap",
        "members.view_privileged_contact",
        "logsheet.can_unfinalize_logsheet",
        "logsheet.can_resolve_maintenance_issue",
        "logsheet.can_update_maintenance_deadline",
    ),
    "member_managers": (
        "members.view_privileged_contact",
        "members.view_membership_applications",
        "members.can_manage_membership_applications",
        "members.can_review_membership_application",
        "members.can_approve_membership_application",
        "members.can_manage_membership_waitlist",
        "duty_roster.view_duty_delinquents",
        "duty_roster.view_all_swap_requests",
        "duty_roster.can_manage_any_swap",
        "duty_roster.can_edit_roster_message",
        "knowledgetest.start_unassigned_written_test",
        "knowledgetest.delete_any_written_test_attempt",
        "knowledgetest.view_recent_written_tests",
        "knowledgetest.delete_any_pending_written_test_assignment",
        "members.can_manage_visiting_pilots",
    ),
    "webmasters": (
        "members.view_privileged_contact",
        "members.view_membership_applications",
        "members.can_manage_membership_applications",
        "duty_roster.view_all_swap_requests",
        "duty_roster.can_manage_any_swap",
        "logsheet.can_unfinalize_logsheet",
        "logsheet.can_resolve_maintenance_issue",
        "logsheet.can_update_maintenance_deadline",
        "members.can_manage_member_roles",
        "duty_roster.can_edit_roster_message",
        "knowledgetest.start_unassigned_written_test",
        "knowledgetest.delete_any_written_test_attempt",
        "knowledgetest.view_recent_written_tests",
        "knowledgetest.delete_any_pending_written_test_assignment",
        "members.can_manage_visiting_pilots",
    ),
    "secretary": (
        "cms.view_page",
        "cms.change_page",
        "duty_roster.view_all_swap_requests",
        "duty_roster.can_manage_any_swap",
        "duty_roster.can_edit_roster_message",
        "knowledgetest.start_unassigned_written_test",
        "knowledgetest.delete_any_written_test_attempt",
        "knowledgetest.view_recent_written_tests",
        "knowledgetest.delete_any_pending_written_test_assignment",
        "members.can_manage_visiting_pilots",
    ),
    # Written-test administration only; instructing moved to the Instructor
    # role (ROLE_CAPABILITY_GRANTS) in migration 0067.
    "instructor_admins": (
        "knowledgetest.start_unassigned_written_test",
        "knowledgetest.delete_any_written_test_attempt",
        "knowledgetest.view_recent_written_tests",
        "knowledgetest.delete_any_pending_written_test_assignment",
        "duty_roster.view_all_swap_requests",
        "duty_roster.can_edit_roster_message",
        "members.can_manage_visiting_pilots",
        "knowledgetest.can_manage_question_bank",
    ),
}


# Permissions built-in duty roles carry while the holder is eligible.
ROLE_CAPABILITY_GRANTS = {
    "instructor": (
        "instructors.view_trainingrecord",
        "instructors.can_record_instruction",
        "members.can_assign_qualification",
        "members.can_bulk_assign_qualification",
        "instructors.can_export_training_record",
        "instructors.can_manage_ground_instruction",
        # Syllabus editing (previously through Instructor Admins).
        "instructors.add_syllabusdocument",
        "instructors.change_syllabusdocument",
        "instructors.delete_syllabusdocument",
        "instructors.view_syllabusdocument",
        "instructors.add_traininglesson",
        "instructors.change_traininglesson",
        "instructors.delete_traininglesson",
        "instructors.view_traininglesson",
        "instructors.add_trainingphase",
        "instructors.change_trainingphase",
        "instructors.delete_trainingphase",
        "instructors.view_trainingphase",
    ),
}


def legacy_sync_group_names():
    """Return the legacy groups whose membership sync remains flag-driven."""
    return {
        role.group_name: role.legacy_flag
        for role in LEGACY_SYNC_ROLES
        if role.legacy_flag
    }

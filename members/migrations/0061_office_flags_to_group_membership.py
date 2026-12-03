"""Make office Group membership the only record of club offices.

Before this migration the eight office booleans on Member (director,
treasurer, secretary, webmaster, member_manager, rostermeister,
safety_officer, stats_monger) were synchronized one-way into Groups through
"legacy" provenance rows. This migration:

1. gives the Stats Mongers group role metadata (key ``stats_mongers``);
2. labels the built-in office groups as offices and seeds their badges with
   the values the hard-coded badge list used;
3. records every set office flag as a manual ("migration") membership of the
   office group, and retires the flag's legacy provenance row, writing audit
   events for both.

Migration 0062 then drops the boolean columns.
"""

from django.db import migrations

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

# Badge values previously hard-coded in members/utils/roles.py. Blank labels
# fall back to the club's configured title (secretary, treasurer) or the
# group's display name.
OFFICE_BADGES = {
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
    ),
    "safety_officers": (
        False,
        "Safety Officer",
        "bi-shield-check",
        "bg-warning text-dark",
    ),
    "stats_mongers": (False, "Stats Monger", "bi-graph-up", "bg-secondary"),
    "instructor_admins": (False, "Instructor Admin", "bi-mortarboard", "bg-primary"),
}

MIGRATION_SOURCE_KEY = "migration"


def _event(Event, *, member, group, role_key, action, source, source_key, groups):
    return Event(
        member_id=member.pk,
        member_id_snapshot=member.pk,
        member_username=member.username,
        group_id=group.pk,
        group_id_snapshot=group.pk,
        group_name=groups.get(group.pk, group.name),
        role_key=role_key,
        action=action,
        actor_id=None,
        actor_id_snapshot=None,
        actor_username="",
        source=source,
        source_key=source_key,
    )


def forwards(apps, schema_editor):
    db = schema_editor.connection.alias
    Member = apps.get_model("members", "Member")
    Group = apps.get_model("auth", "Group")
    RoleMetadata = apps.get_model("members", "RoleMetadata")
    Assignment = apps.get_model("members", "MemberRoleAssignment")
    Event = apps.get_model("members", "MemberRoleAssignmentEvent")

    # 1. Stats Mongers metadata.
    stats_group, _ = Group.objects.using(db).get_or_create(name="Stats Mongers")
    if not RoleMetadata.objects.using(db).filter(group_id=stats_group.pk).exists():
        if RoleMetadata.objects.using(db).filter(key="stats_mongers").exists():
            raise RuntimeError(
                "Role key 'stats_mongers' is already used by another group; "
                "resolve the collision before running migration 0061."
            )
        RoleMetadata.objects.using(db).create(
            group_id=stats_group.pk,
            key="stats_mongers",
            display_name="Stats Mongers",
            description="Members who may export raw flight statistics.",
            is_builtin=True,
            is_protected=True,
            is_system_managed=True,
            is_assignable=True,
            mailing_list_eligible=True,
            sort_order=70,
        )

    # 2. Office kind and badges.
    for key, (show, label, icon, css) in OFFICE_BADGES.items():
        RoleMetadata.objects.using(db).filter(key=key).update(
            kind="office",
            show_badge=show,
            badge_label=label,
            badge_icon=icon,
            badge_class=css,
        )

    # 3. Office flags become manual group membership.
    office_groups = {}
    for flag, key in OFFICE_FLAG_ROLE_KEYS.items():
        metadata = (
            RoleMetadata.objects.using(db)
            .filter(key=key)
            .select_related("group")
            .first()
        )
        if metadata is None:
            if not Member.objects.using(db).filter(**{flag: True}).exists():
                # Nothing to carry over (for example an emptied test database);
                # the office group is seeded again when its metadata is.
                continue
            raise RuntimeError(
                f"Office role metadata {key!r} is missing; cannot migrate the "
                f"{flag!r} flag to group membership."
            )
        office_groups[flag] = (metadata.group, key)

    group_names = dict(Group.objects.using(db).values_list("pk", "name"))
    events = []
    for member in Member.objects.using(db).iterator():
        for flag, (group, key) in office_groups.items():
            legacy_rows = Assignment.objects.using(db).filter(
                member_id=member.pk, group_id=group.pk, source="legacy"
            )
            if getattr(member, flag):
                _, created = Assignment.objects.using(db).get_or_create(
                    member_id=member.pk,
                    group_id=group.pk,
                    source="manual",
                    source_key=MIGRATION_SOURCE_KEY,
                )
                member.groups.db_manager(db).add(group.pk)
                if created:
                    events.append(
                        _event(
                            Event,
                            member=member,
                            group=group,
                            role_key=key,
                            action="grant",
                            source="manual",
                            source_key=MIGRATION_SOURCE_KEY,
                            groups=group_names,
                        )
                    )
            for row in legacy_rows:
                events.append(
                    _event(
                        Event,
                        member=member,
                        group=group,
                        role_key=key,
                        action="revoke",
                        source="legacy",
                        source_key=row.source_key,
                        groups=group_names,
                    )
                )
            # Historical models use a plain manager, so this delete is allowed.
            legacy_rows.delete()
            if not getattr(member, flag):
                # A membership left behind after the flag was cleared (failed
                # sync, bulk update) would otherwise become a held office.
                # Keep it only when another recorded reason remains.
                in_group = member.groups.db_manager(db).filter(pk=group.pk).exists()
                still_owned = (
                    Assignment.objects.using(db)
                    .filter(member_id=member.pk, group_id=group.pk)
                    .exists()
                )
                if in_group and not still_owned:
                    member.groups.db_manager(db).remove(group.pk)
                    events.append(
                        _event(
                            Event,
                            member=member,
                            group=group,
                            role_key=key,
                            action="revoke",
                            source="manual",
                            source_key=MIGRATION_SOURCE_KEY,
                            groups=group_names,
                        )
                    )
        if len(events) >= 500:
            Event.objects.using(db).bulk_create(events)
            events = []
    if events:
        Event.objects.using(db).bulk_create(events)


def backwards(apps, schema_editor):
    """Restore office flags and legacy provenance from group membership.

    The columns are re-added by reversing 0062. Members of an office group get
    the flag back, and the manual rows written by this migration or by the
    office checkboxes become the legacy flag rows the earlier code expects, so
    clearing a flag under that code removes the membership again.
    """
    db = schema_editor.connection.alias
    Member = apps.get_model("members", "Member")
    RoleMetadata = apps.get_model("members", "RoleMetadata")
    Assignment = apps.get_model("members", "MemberRoleAssignment")
    for flag, key in OFFICE_FLAG_ROLE_KEYS.items():
        metadata = RoleMetadata.objects.using(db).filter(key=key).first()
        if metadata is None:
            continue
        holders = Member.objects.using(db).filter(groups=metadata.group_id)
        holders.update(**{flag: True})
        Assignment.objects.using(db).filter(
            group_id=metadata.group_id,
            source="manual",
            source_key__in=(MIGRATION_SOURCE_KEY, "admin"),
        ).delete()
        for member_id in holders.values_list("pk", flat=True):
            Assignment.objects.using(db).get_or_create(
                member_id=member_id,
                group_id=metadata.group_id,
                source="legacy",
                source_key=flag,
            )


class Migration(migrations.Migration):
    dependencies = [("members", "0060_rolemetadata_kind_and_badges")]

    operations = [migrations.RunPython(forwards, backwards)]

"""Retire member tags: every tag becomes a list group with the same members.

For each MemberTag this creates (or reuses, when an unconfigured Group of the
same name exists) a Group with list-kind group settings under the tag's key,
adds the tag's members as recorded manual memberships (source key "tag") with
audit events, and rewrites mailing-list selectors:

- ``tag:<key>`` becomes ``group:<new key>``;
- ``role:<key>`` (the earlier name for group selectors) becomes ``group:<key>``.

Migration 0065 then drops the tag tables.

Reversing rewrites ``group:`` selectors back to ``role:``, which the earlier
code also resolves through group membership, so lists keep their audiences.
The groups created from tags are kept.
"""

from django.db import migrations

TAG_SOURCE_KEY = "tag"


def _unique_key(RoleMetadata, db, base):
    key = base[:100]
    suffix = 1
    while RoleMetadata.objects.using(db).filter(key=key).exists():
        suffix += 1
        tail = f"-list{suffix if suffix > 2 else ''}"
        key = f"{base[: 100 - len(tail)]}{tail}"
    return key


def _group_for_tag(Group, RoleMetadata, db, tag):
    group = Group.objects.using(db).filter(name=tag.display_label).first()
    if (
        group is not None
        and not RoleMetadata.objects.using(db).filter(group_id=group.pk).exists()
    ):
        return group
    name = tag.display_label[:150]
    suffix = 1
    while Group.objects.using(db).filter(name=name).exists():
        suffix += 1
        tail = f" (list{f' {suffix - 1}' if suffix > 2 else ''})"
        name = f"{tag.display_label[: 150 - len(tail)]}{tail}"
    return Group.objects.using(db).create(name=name)


def forwards(apps, schema_editor):
    db = schema_editor.connection.alias
    Group = apps.get_model("auth", "Group")
    RoleMetadata = apps.get_model("members", "RoleMetadata")
    MemberTag = apps.get_model("members", "MemberTag")
    MemberTagAssignment = apps.get_model("members", "MemberTagAssignment")
    Assignment = apps.get_model("members", "MemberRoleAssignment")
    Event = apps.get_model("members", "MemberRoleAssignmentEvent")
    Member = apps.get_model("members", "Member")
    MailingList = apps.get_model("siteconfig", "MailingList")

    tag_key_map = {}
    for tag in MemberTag.objects.using(db).order_by("sort_order", "pk"):
        group = _group_for_tag(Group, RoleMetadata, db, tag)
        key = _unique_key(RoleMetadata, db, tag.key)
        RoleMetadata.objects.using(db).create(
            group_id=group.pk,
            key=key,
            display_name=tag.display_label,
            description=tag.description,
            sort_order=tag.sort_order,
            kind="list",
            mailing_list_eligible=tag.is_active,
            is_assignable=True,
        )
        tag_key_map[tag.key] = key
        members = Member.objects.using(db).filter(
            pk__in=MemberTagAssignment.objects.using(db)
            .filter(tag_id=tag.pk)
            .values("member_id")
        )
        events = []
        for member in members:
            _, created = Assignment.objects.using(db).get_or_create(
                member_id=member.pk,
                group_id=group.pk,
                source="manual",
                source_key=TAG_SOURCE_KEY,
            )
            member.groups.db_manager(db).add(group.pk)
            if created:
                events.append(
                    Event(
                        member_id=member.pk,
                        member_id_snapshot=member.pk,
                        member_username=member.username,
                        group_id=group.pk,
                        group_id_snapshot=group.pk,
                        group_name=group.name,
                        role_key=key,
                        action="grant",
                        actor_id=None,
                        actor_id_snapshot=None,
                        actor_username="",
                        source="manual",
                        source_key=TAG_SOURCE_KEY,
                    )
                )
        if events:
            Event.objects.using(db).bulk_create(events)

    for mailing_list in MailingList.objects.using(db).all():
        rewritten = []
        for criterion in mailing_list.criteria or []:
            if isinstance(criterion, str) and criterion.startswith("tag:"):
                tag_key = criterion[4:]
                criterion = f"group:{tag_key_map.get(tag_key, tag_key)}"
            elif isinstance(criterion, str) and criterion.startswith("role:"):
                criterion = f"group:{criterion[5:]}"
            if criterion not in rewritten:
                rewritten.append(criterion)
        if rewritten != (mailing_list.criteria or []):
            mailing_list.criteria = rewritten
            mailing_list.save(update_fields=["criteria"])


def backwards(apps, schema_editor):
    db = schema_editor.connection.alias
    MailingList = apps.get_model("siteconfig", "MailingList")
    for mailing_list in MailingList.objects.using(db).all():
        rewritten = [
            (
                f"role:{criterion[6:]}"
                if isinstance(criterion, str) and criterion.startswith("group:")
                else criterion
            )
            for criterion in mailing_list.criteria or []
        ]
        if rewritten != (mailing_list.criteria or []):
            mailing_list.criteria = rewritten
            mailing_list.save(update_fields=["criteria"])


class Migration(migrations.Migration):
    dependencies = [
        ("members", "0063_group_join_settings_and_requests"),
        ("siteconfig", "0062_mailinglist_managed_by"),
    ]

    operations = [migrations.RunPython(forwards, backwards)]

"""The import_legacy_member_csv command keeps the old per-column meaning."""

from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from members.models import Member


def _write(tmp_path, text):
    path = tmp_path / "legacy.csv"
    path.write_text(text)
    return str(path)


@pytest.mark.django_db
def test_legacy_columns_add_remove_or_leave_roles_and_offices(tmp_path):
    member = Member.objects.create_user(username="legacy-target", first_name="Old")
    member.set_role("towpilot", True)
    member.set_office("secretary", True)
    path = _write(
        tmp_path,
        "id,username,first_name,instructor,towpilot,duty_officer,director,secretary\n"
        f"{member.pk},legacy-target,New,1,0,,1,\n",
    )

    out = StringIO()
    call_command("import_legacy_member_csv", path, stdout=out)

    stored = Member.objects.get(pk=member.pk)
    assert stored.first_name == "New"
    assert stored.held_role_keys() == {"instructor"}
    assert stored.in_office("director") and stored.in_office("secretary")
    assert "2 role and 1 office changes" in out.getvalue()


@pytest.mark.django_db
def test_dry_run_saves_nothing(tmp_path):
    member = Member.objects.create_user(username="legacy-dry", first_name="Old")
    path = _write(
        tmp_path,
        f"id,username,first_name,instructor\n{member.pk},legacy-dry,New,1\n",
    )

    call_command("import_legacy_member_csv", path, "--dry-run", stdout=StringIO())

    stored = Member.objects.get(pk=member.pk)
    assert stored.first_name == "Old"
    assert not stored.held_role_keys()


@pytest.mark.django_db
def test_file_without_legacy_columns_is_refused(tmp_path):
    path = _write(tmp_path, "id,username,roles\n1,someone,instructor\n")
    with pytest.raises(CommandError, match="No legacy role or office columns"):
        call_command("import_legacy_member_csv", path, stdout=StringIO())

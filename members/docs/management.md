# Management Commands & Legacy Data Import

This document describes the management commands for the `members` app, especially those used to import data from the legacy database. It also documents the structure of the legacy tables used in these imports.

## Management Commands

### Legacy Data Import Commands
- `import_members_only`: Imports member records from the legacy `members` table.
- `import_legacy_member_csv`: Imports a member CSV that uses the legacy one-column-per-role and office layout (see below).
- `import_member_biographies`: Imports biographies from the legacy `bios` table.
- `import_member_badges`: Imports badge awards from the legacy `badges_earned` and `badge_link` tables.
- `import_member_photos`: Imports member profile photos from CSV (not from legacy DB).
- `export_member_photos`: Command for exporting member photos.

### Membership Application Management Commands
- `cleanup_approved_applications`: Removes approved membership applications older than 365 days to maintain data retention policies.
- `cleanup_applications_cronjob`: CronJob version of application cleanup with distributed locking for Kubernetes environments.

**Note:** The cleanup commands preserve all application data for 365 days before removal, ensuring adequate time for record-keeping and administrative review.

## Administrator Member CSV

Both member CSV export paths include an `emergency_contacts` column containing a
JSON array. Each contact object contains `name`, `relationship`, `home_phone`,
`mobile_phone`, `preferred_contact_method`, `preferred_contact_details`, and
`address`. For example:

```json
[{"name":"Jane Doe","relationship":"Spouse","home_phone":"555-0100","mobile_phone":"","preferred_contact_method":"home_phone","preferred_contact_details":"Call after 5","address":""}]
```

The member import resource reads this column and replaces the member's
structured contacts with the listed contacts. An empty array (`[]`) removes all
structured contacts. CSV imports without the column leave existing structured
contacts unchanged. The legacy `emergency_contact` column remains available
for compatibility.

### Roles and offices columns

Duty roles and offices are two columns, each listing keys separated by
semicolons:

- `roles`: role keys the member holds, for example `instructor;towpilot`
  (any active role, including roles the club added).
- `offices`: office names, for example `director;treasurer` (one of
  `director`, `treasurer`, `secretary`, `webmaster`, `member_manager`,
  `rostermeister`, `safety_officer`, `stats_monger`).

On import a cell sets the member's roles or offices to exactly that list, a
blank cell leaves them unchanged, and `none` clears them. Unknown keys are
reported as row errors. Only superusers can import these columns.

### Importing legacy member CSV files

Older exports had one yes/no column per role and office (`instructor`,
`towpilot`, `duty_officer`, `assistant_duty_officer`, `director`,
`member_manager`, `rostermeister`, `webmaster`, `secretary`, `treasurer`,
`stats_monger`, `safety_officer`). Import those files with:

```
python manage.py import_legacy_member_csv path/to/members.csv [--dry-run]
```

It imports every other column as the admin import does and keeps the legacy
meaning for the role and office columns: `1`/`true` adds, `0`/`false` removes,
and a blank cell leaves the role or office unchanged. `--dry-run` checks the
file and reports the changes without saving.

## Legacy Database Reference

### `members`
- Stores all member profile data in the legacy system.
- **Columns:** handle, first_name, last_name, email, join_date, status, etc.

### `bios`
- Stores member biographies as plain text.
- **Columns:** handle, biography_text, last_updated, etc.

### `badges_earned`
- Tracks which badges each member earned and when.
- **Columns:** handle, badge, earned_date

### `badge_link`
- Maps badge handles to external URLs (e.g., SSA badge links).
- **Columns:** handle, url

## Also See
- [README.md](README.md)
- [models.md](models.md)
- [decorators.md](decorators.md)
- [pipeline.md](pipeline.md)
- [views.md](views.md)
- [tests.md](tests.md)
- [forms.md](forms.md)

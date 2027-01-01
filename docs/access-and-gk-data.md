# Access control and gamma-ray log imports

[Overview](../README.md) · [Русский](ru/access-and-gk-data.md) · [Boreholes](chartmap.md) · [Angles](roseplot.md)

The browser uses the abbreviation `ГК` for gamma-ray logging. The spectra,
borehole and angular workspaces have separate permissions.

## Manage users

Open **Пользователи и доступ** as an administrator. Search by email, edit the
display name and account status, or assign a level for each workspace.

| Level in the UI | Effective access |
| --- | --- |
| Скрыт | Hidden workspace. Direct API access returns HTTP 403. |
| Только чтение | View imports and projects, change the displayed metric or scale and download accessible originals and saved files. |
| Управление | Import files, save views and scales. In the spectra workspace this includes analysis, exports and sending reports. |

New users normally receive read access after their first email login. Administrators
can preconfigure a mailbox name or an address in `PGSS_EMAIL_DOMAIN`.
System administrators have full access across workspaces.

Legacy accounts retain their previous role permissions until edited. An operator
may import spectra, an analyst may process and export, and a GIS user may export.
Saving the row replaces those permissions with explicit levels for all three
sections. Check the scope before granting management rights.

The server checks permissions on every request. Disabling an account revokes
sessions and outstanding login codes. Re-enabling it requires a fresh login.
An administrator cannot disable their own account or remove the last active
administrator. PostgreSQL serializes changes with an advisory lock and the server
rechecks administrator status inside the transaction.

`user_section_access` holds current permissions. `user_access_change` records
the before and after values, actor and time. Stale revisions return HTTP 409.
The user list and administrator-only history use server pagination. Visible clients
refresh permissions once per minute and on HTTP 403.

## Save source files separately from views

1. In **Данные**, load spreadsheets or paste rows. The borehole workspace also
   accepts DOCX in mixed batches. Review file errors, borehole names and group prefixes.
2. Expand **Сохранить исходные данные в БД**. Supply a dataset name and site,
   then optionally a survey date and note.
3. Save the import. The server parses the original bytes again and applies the
   supplied names. An invalid record or exceeded batch limit rolls back the save.
4. Open **Импортированные данные** to filter by year, site and name. If there is
   no survey date, the filter uses the import year. Each page contains 20 entries.
5. Choose a metric, groups, colours and rendering options. Save a separate view
   project for each interpretation of the same import.

`gk_import_batch` stores the kind, metadata, author, date and parsed rows.
`gk_raw_file` stores original bytes, name, size, digest, parser version,
diagnostics and renames. Pasted data retain their UTF-8 source and parsing settings.
Downloads check both workspace access and membership of the file in the batch.

A damaged file stays downloadable with the reason for exclusion. A dataset with
no usable rows can be archived but cannot produce a chart. Missing readings,
zeros and negative values remain distinct. Limits are 100 files, 10 MiB per file,
100 MiB total and 10,000 usable rows. Text diagnostics are bounded at 1,000 per file
and 200 summary notes. The original files remain intact.

A view stores `source_import_id` and a portable row snapshot. The server checks
the snapshot against the import. Filters never delete rows. To change the source
files or their metadata, create another import. Older view projects may contain
only the parsed rows. Reimport the originals to archive their bytes.
Opening a JSON project creates an independent view without claiming a local copy
of the original files.

## API and upgrades

Mutations require the expected origin and CSRF token. `GET /api/auth/me`
reports effective permissions. Use `chartmap` or `roseplot` as `{kind}`.

| Method | Path |
| --- | --- |
| GET, POST | `/api/admin/users` |
| PUT | `/api/admin/users/{user_id}` |
| GET | `/api/admin/access-history` |
| GET, POST | `/api/gk/{kind}/imports` |
| GET | `/api/gk/{kind}/import-options` |
| GET | `/api/gk/{kind}/imports/{batch_id}` |
| GET | `/api/gk/{kind}/imports/{batch_id}/files/{file_id}` |

There are no routes to edit or delete a saved source import. New databases
use the [schema](../db/schema.sql). The API initializes the four access and
import tables and indexes at startup. For managed upgrades, review the
[idempotent migration](../db/migrations/20261103_access_and_gk_imports.sql)
and back up the database before applying changes.

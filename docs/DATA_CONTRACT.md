# Account and access-guide schema (version 1)

Account records live under `policy.json` → `labs[lab_id].users[]`. Runtime keys (`name`, `uid`, `port`, `container`) are distinct from optional `profile` metadata:

- `schema_version`: 1
- `display_name`, `student_id`, `email`, `joined_on`, `expires_on`, `notes`
- Dates use YYYY-MM-DD. End date is a record, not an automatic account suspension.
- Empty metadata is null and guides leave it out. Unknown profile keys survive edits.
- Password plaintext is never stored in metadata or included in guides. Changes update the account shadow hash.

Guide settings live under `web.json`: `document_defaults` merged with `document_labs[lab_id]`. Supported fields are `schema_version`, `access_host`, `environment_ko`, `environment_en`, and `extra_fields`. Saved `permissions_ko` and `permissions_en` are not read: a guide states the permissions of the account policy. An extra field has `id`, `label_ko`, `label_en`, `value_ko`, `value_en` (or fallback `label` and `value`). Up to 12 fields are supported. Future incompatible versions require an explicit migration.

`documents.compose` is the shared preview/PDF contract. GPU, CPU, memory, storage and account connection fields come from the registered lab and current snapshot; the form supplies only lab, accounts, language and additional notes. No request-supplied specifications or passwords are rendered. Configured environment descriptions must be reviewed when environments change outside the portal; image updates through the portal refresh them from observed version output.

The answer of `documents.compose`:

- `schema_version`, `lab_id`, `title`, `language`, `host`, `note`, `shared_memory`
- `product`, `kind`, `issued`, `headings`: words of the head, the footer and the titles, in the language of the guide
- `way` and `steps`: the way in, as `id`, `name`, `lines` (and `icon`)
- `columns`: the columns of the account table. Names are left out when no account has one, ports when all accounts share one.
- `accounts`: `id`, `display_name`, `port`, `command`
- `resources`: `id`, `icon`, `label`, `value` (plain text) and `lines`

`lines` holds the lines of a text as (piece, typed) pairs; typed pieces are entered as they stand. What is not known is an empty string or a missing row, never a placeholder. Amounts are written as in the rest of the portal (`2,016 GB`, `5.0 TB`).

`manual_pdf.sheet` divides this answer into pages. The preview and the PDF both follow it. A letter that the fonts in `app/fonts` lack prints without its accents or as an empty box.

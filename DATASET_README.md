# Steam data snapshot

This directory contains one dated snapshot of Steam store metadata. The scope is the US storefront in English.

`apps` contains one row per app. Relationship tables use `appid` as the key. `tags` and `categories` are reference tables for the ids used in the relationship tables.

Every table is present as CSV and Parquet. Both formats contain the same rows. Dates are ISO 8601 in UTC.

Start with these files:

- `manifest.json` for snapshot scope and row counts
- `validation.json` for validation results
- `DATA_DICTIONARY.md` for table and column definitions
- `DATA_NOTICE.md` for redistribution notes
- `DATA_LICENSE.md` for dataset compilation rights
- `DISCLAIMER.md` for the project disclaimer
- `checksums.sha256` for file checksums

The tables omit long descriptions, review text, images, screenshots, trailers, and asset URLs.

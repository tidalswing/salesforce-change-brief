# Changelog

## 0.1.0 - Release candidate (2026-12-14)

First public starter from Tidal Swing.

- `sf_change_brief.py`: read-only CLI, Python 3.10+, standard library only.
- Reads `sfdx-project.json` `packageDirectories` (default `force-app` only when the file is absent).
- Lists custom fields on local custom objects with type, description/help text and evidence path; separates missing descriptions from invalid or unreadable metadata.
- Reports static references in Flow, Apex and permission set files, labelled exact or heuristic.
- Rejects path escapes and symlinks, refuses DTD/entity XML, renders metadata as inert code spans, redacts secret-like text on a best-effort basis.
- Synthetic example project and unittest checks.

Known limits: not a complete dependency finder. Dynamic expressions, org-only metadata, installed packages and external users are not covered. No LICENSE file yet; the maintainer will add verified MIT text.

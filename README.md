<img src=".github/branding/tidal-swing-wave.png" alt="Tidal Swing wave" width="80" height="80">

# Salesforce Change Brief

A small, read-only Python CLI that turns a local Salesforce DX project into a Markdown onboarding brief for a team or an agent. Version 0.1.0, built by [Tidal Swing](https://tidalswing.ai/).

It lists custom fields on supported custom objects, custom metadata types, and platform events, along with their type, existing description/help text and evidence file, then shows known static references to those fields in local Flow, Apex and permission set files. It drafts review placeholders and questions only; it does not infer business meaning, add descriptions or deploy anything.

## Installation

None. Requires Python 3.10+ and the standard library only. Copy `sf_change_brief.py` or run it from a clone.

## Example

```
python3 sf_change_brief.py examples/sample-project --changed-fields examples/changed-fields.txt
```

Usage: `python3 sf_change_brief.py PROJECT_DIR [--changed-fields FILE]`

- `PROJECT_DIR`: a local SFDX project. `sfdx-project.json` `packageDirectories` are used; `force-app` is the default only if that file is absent.
- `--changed-fields`: optional reviewed list, one `Object__c.Field__c` per line (`#` comments allowed). Without it, fields on supported local custom objects, custom metadata types, and platform events are reported. Custom fields on standard objects such as Account are not included. Malformed lines are rejected and shown; duplicates are ignored.

Output goes to stdout. The tool writes no files, runs no subprocesses, uses no network and has no telemetry. Evidence paths are relative to the project root.

## What it covers

Scanned: source-format `*.field-meta.xml` (custom objects `__c`, `__mdt`, `__e`), `*.flow-meta.xml`, `*.permissionset-meta.xml`, `*.cls`, `*.trigger`.

Field status keeps three cases apart: **description missing** (valid metadata), **invalid** (malformed XML, wrong root, name mismatch, missing type, DTD/entity declarations) and **unreadable** (file could not be read).

References are labelled:

- **Exact static match**: the full `Object__c.Field__c` name in Apex code (comments excluded), a Flow `<field>` under an element naming the same object or the full name in a Flow element, or a permission set `fieldPermissions` entry.
- **Heuristic**: only the field name matched (for example `{!$Record.Budget__c}` or `p.Status__c`); the object is unconfirmed. Check by hand.

**This does not find every dependency.** Not covered: dynamic expressions and runtime-built SOQL/strings, org-only metadata, installed packages, and external users or systems. Absence of a reference is not proof of non-use.

## Safety

Rejects `packageDirectories` paths that are absolute or escape the root, and skips symlinks. Filenames and metadata text appear as inert code spans, never links. Secret-like text, emails, record IDs and phone-like numbers are redacted best-effort; review output before sharing. The synthetic example contains no real data.

## Tests

```
python3 -m unittest discover -s tests -v
```

## How it fits with Quotient

Generate the brief locally without Quotient. Teams using the optional paid [Quotient](https://quotient.technology/) harness can use the Markdown as a read-only handoff for developers and agents before deploying Salesforce changes. No integration is bundled.

## Credit and license

[MIT License](LICENSE). Keep actual org metadata and generated briefs private unless approved for sharing.

Explore the [Tidal Swing open-source library](https://github.com/tidalswing).

#!/usr/bin/env python3
"""Salesforce Change Brief: a read-only onboarding brief for a local SFDX project.

Standard library only. Reads local files, writes Markdown to stdout, runs no
subprocesses, opens no network connections and writes no files.

It reports static, best-effort evidence. It does NOT find every dependency.
Built by Tidal Swing. Version 0.1.0.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass

__version__ = "0.1.0"

MAX_BYTES = 2_000_000
MAX_FILES = 5000
MAX_WARNINGS = 60
MAX_DETAILS = 8
SKIP_DIRS = {".git", ".sfdx", ".sf", "node_modules", ".localdevserver", "__pycache__"}
CUSTOM_OBJECT_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*__(?:c|mdt|e)$")
CUSTOM_FIELD_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*__c$")
CHANGED_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_]*__(?:c|mdt|e))\.([A-Za-z][A-Za-z0-9_]*__c)$")
SUFFIXES = {
    ".field-meta.xml": "field",
    ".flow-meta.xml": "flow",
    ".permissionset-meta.xml": "permset",
    ".cls": "apex",
    ".trigger": "apex",
}
SOURCE_LABEL = {"flow": "Flow", "permset": "Permission set", "apex": "Apex"}


class BriefError(Exception):
    """Fatal, user-facing error (exit code 2)."""


# ---------------------------------------------------------------- text safety

_CTRL = re.compile(r"[\x00-\x1f\x7f-\x9f​-‏  ‪-‮⁠-⁩﻿]")
_REDACT = [
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[redacted-email]"),
    (re.compile(r"(?i)\b(?:pass(?:word|wd)?|secret|token|api[_-]?key|authorization|bearer)\b\s*[:=]?\s*\S+"),
     "[redacted-secret]"),
    (re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|\bsk-[A-Za-z0-9_-]{16,}|\bgh[pousr]_[A-Za-z0-9]{20,}"),
     "[redacted-secret]"),
    (re.compile(r"[A-Za-z0-9+/_-]{40,}={0,2}"), "[redacted-secret]"),
    (re.compile(r"\b(?:00D|001|003|005|006|00Q|500)[A-Za-z0-9]{12}(?:[A-Za-z0-9]{3})?\b"), "[redacted-record-id]"),
    (re.compile(r"(?<!\w)\+?\d[\d\s().-]{8,}\d"), "[redacted-number]"),
]


def clean(text, limit=200, redact=True):
    """Flatten control/bidi characters and whitespace; best-effort redaction; truncate."""
    t = " ".join(_CTRL.sub(" ", str(text)).split())
    if redact:
        for pattern, repl in _REDACT:
            t = pattern.sub(repl, t)
    if len(t) > limit:
        t = t[: limit - 1] + "…"
    return t


def code(text):
    """Render text as an inline code span so Markdown/HTML in it stays inert."""
    t = str(text) or "(empty)"
    longest = max((len(r) for r in re.findall(r"`+", t)), default=0)
    fence = "`" * (longest + 1)
    pad = " " if t.startswith("`") or t.endswith("`") else ""
    return f"{fence}{pad}{t}{pad}{fence}"


def path_code(rel):
    return code(clean(rel, 300, redact=False))


def local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


# ------------------------------------------------------------------ file I/O

def read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read(MAX_BYTES + 1)


def safe_rel_dir(value):
    """Return a normalized relative posix path, or None if it could escape the root."""
    if not isinstance(value, str) or not value.strip() or "\0" in value or "\\" in value:
        return None
    if os.path.isabs(value) or value.startswith("/") or ":" in value:
        return None
    parts = [p for p in value.split("/") if p not in ("", ".")]
    if not parts or ".." in parts:
        return None
    return "/".join(parts)


def resolve_package_dirs(root, warnings):
    cfg = os.path.join(root, "sfdx-project.json")
    if os.path.islink(cfg):
        raise BriefError("sfdx-project.json is a symlink; refusing to read it")
    if not os.path.exists(cfg):
        return ["force-app"], "default `force-app` (no sfdx-project.json found)"
    try:
        raw = read_bytes(cfg)
        if len(raw) > MAX_BYTES:
            raise BriefError("sfdx-project.json is too large")
        data = json.loads(raw.decode("utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise BriefError(f"cannot read sfdx-project.json ({type(exc).__name__})")
    entries = data.get("packageDirectories") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not entries:
        raise BriefError("sfdx-project.json has no packageDirectories list")
    good = []
    for entry in entries:
        rel = safe_rel_dir(entry.get("path") if isinstance(entry, dict) else None)
        if rel is None:
            warnings.append("Rejected a packageDirectories path (absolute, escaping, or malformed).")
            continue
        cur, bad = root, False
        for part in rel.split("/"):
            cur = os.path.join(cur, part)
            if os.path.islink(cur):
                bad = True
                break
        if bad:
            warnings.append(f"Rejected package directory {path_code(rel)}: contains a symlink.")
        elif not os.path.isdir(cur):
            warnings.append(f"Package directory {path_code(rel)} does not exist locally.")
        elif rel not in good:
            good.append(rel)
    if not good:
        raise BriefError("no usable packageDirectories (all rejected or missing)")
    return good, "sfdx-project.json packageDirectories"


def collect_files(root, pkg_dirs, warnings):
    files, seen = [], set()
    for pkg in pkg_dirs:
        base = os.path.join(root, *pkg.split("/"))
        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            keep = []
            for d in sorted(dirnames):
                full = os.path.join(dirpath, d)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                if os.path.islink(full):
                    warnings.append(f"Skipped symlinked directory {path_code(rel)}.")
                elif d not in SKIP_DIRS:
                    keep.append(d)
            dirnames[:] = keep
            for name in sorted(filenames):
                category = next((c for s, c in SUFFIXES.items() if name.endswith(s)), None)
                if category is None:
                    continue
                full = os.path.join(dirpath, name)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                if os.path.islink(full):
                    warnings.append(f"Skipped symlinked file {path_code(rel)}.")
                    continue
                if full in seen:
                    continue
                try:
                    if os.path.getsize(full) > MAX_BYTES:
                        warnings.append(f"Skipped oversized file {path_code(rel)}.")
                        continue
                except OSError:
                    warnings.append(f"Unreadable file {path_code(rel)}.")
                    continue
                if len(files) >= MAX_FILES:
                    warnings.append(f"Stopped after {MAX_FILES} files; results are incomplete.")
                    return files
                seen.add(full)
                files.append((full, rel, category))
    return files


# ------------------------------------------------------------ field metadata

@dataclass
class FieldInfo:
    obj: str
    name: str
    rel: str
    status: str  # described | missing_description | invalid | unreadable
    ftype: str = "unknown"
    description: str = ""
    help_text: str = ""
    detail: str = ""

    @property
    def api(self):
        return f"{self.obj}.{self.name}"


def parse_xml(data):
    probe = data.replace(b"\x00", b"").lower()
    if b"<!doctype" in probe or b"<!entity" in probe:
        raise ValueError("DTD or entity declarations are not allowed")
    try:
        return ET.fromstring(data)
    except (ET.ParseError, RecursionError) as exc:
        raise ValueError(f"XML parse error ({type(exc).__name__})")


def child_text(el, name):
    for c in el:
        if local(c.tag) == name:
            return "".join(c.itertext()).strip()
    return ""


def parse_field(path, rel, obj, stem):
    info = FieldInfo(obj, stem, rel, "invalid")
    try:
        data = read_bytes(path)
    except OSError as exc:
        info.status, info.detail = "unreadable", f"could not read file ({type(exc).__name__})"
        return info
    try:
        root = parse_xml(data)
    except ValueError as exc:
        info.detail = str(exc)
        return info
    if local(root.tag) != "CustomField":
        info.detail = "root element is not CustomField"
        return info
    full = child_text(root, "fullName")
    if full and full != stem:
        info.detail = "fullName does not match the file name"
        return info
    ftype = child_text(root, "type")
    if not ftype:
        info.detail = "missing <type> element"
        return info
    info.ftype = clean(ftype, 60, redact=False)
    info.description = child_text(root, "description")
    info.help_text = child_text(root, "inlineHelpText")
    info.status = "described" if info.description else "missing_description"
    return info


def discover_fields(files, warnings):
    fields, ignored = {}, 0
    for path, rel, category in files:
        if category != "field":
            continue
        parts = rel.split("/")
        stem = parts[-1][: -len(".field-meta.xml")]
        if len(parts) < 4 or parts[-4] != "objects" or parts[-2] != "fields":
            ignored += 1
            continue
        obj = parts[-3]
        if not (CUSTOM_OBJECT_RE.match(obj) and CUSTOM_FIELD_RE.match(stem)):
            ignored += 1
            continue
        info = parse_field(path, rel, obj, stem)
        key = info.api.lower()
        if key in fields:
            warnings.append(
                f"Duplicate definition of {code(info.api)}: using {path_code(fields[key].rel)}, "
                f"ignoring {path_code(rel)}."
            )
        else:
            fields[key] = info
    return fields, ignored


def read_changed_fields(path):
    if os.path.islink(path):
        raise BriefError("--changed-fields is a symlink; refusing to read it")
    try:
        raw = read_bytes(path)
        if len(raw) > MAX_BYTES:
            raise BriefError("--changed-fields file is too large")
        text = raw.decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise BriefError(f"cannot read --changed-fields ({type(exc).__name__})")
    valid, rejected, dupes, seen = [], [], 0, set()
    for n, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        m = CHANGED_RE.match(s)
        if not m:
            rejected.append((n, clean(s, 60)))
        elif s.lower() in seen:
            dupes += 1
        else:
            seen.add(s.lower())
            valid.append((m.group(1), m.group(2)))
    return valid, rejected, dupes


# ---------------------------------------------------------------- references

class Target:
    def __init__(self, info):
        self.obj, self.name, self.api, self.key = info.obj, info.name, info.api, info.api.lower()
        self.qual = re.compile(
            r"(?<![A-Za-z0-9_])" + re.escape(self.obj) + r"\." + re.escape(self.name) + r"(?![A-Za-z0-9_])", re.I)
        self.bare = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(self.name) + r"(?![A-Za-z0-9_])", re.I)


def strip_apex_comments(text):
    blank = lambda m: re.sub(r"[^\n]", " ", m.group(0))
    return re.sub(r"//[^\n]*|/\*.*?\*/", blank, text, flags=re.S)


def text_lines_scan(text, tgt, add, source, rel, note):
    for n, line in enumerate(text.split("\n"), 1):
        spans = [m.span() for m in tgt.qual.finditer(line)]
        if spans:
            add(tgt, source, "exact" if source == "apex" else "heuristic", rel, f"line {n}{note}")
        for m in tgt.bare.finditer(line):
            if not any(a <= m.start() < b for a, b in spans):
                add(tgt, source, "heuristic", rel, f"line {n}, name only, object not confirmed{note}")


def flow_scan(root, tgt, add, rel):
    stack = [(root, ())]
    while stack:
        el, anc = stack.pop()
        tag, t = local(el.tag), (el.text or "").strip()
        if t:
            if tgt.qual.search(t):
                add(tgt, "flow", "exact", rel, f"full API name in <{tag}>")
            elif tag == "field" and t.lower() == tgt.name.lower() and any(
                local(c.tag) == "object" and (c.text or "").strip().lower() == tgt.obj.lower()
                for a in anc for c in a
            ):
                parent = local(anc[-1].tag) if anc else "?"
                add(tgt, "flow", "exact", rel, f"<field> inside <{parent}> on object {tgt.obj}")
            elif tgt.bare.search(t):
                add(tgt, "flow", "heuristic", rel, f"name only in <{tag}>, object not confirmed")
        stack.extend((c, anc + (el,)) for c in el)


def permset_scan(root, tgt, add, rel):
    entries = []
    for el in root.iter():
        if local(el.tag) == "fieldPermissions" and child_text(el, "field").lower() == tgt.key:
            entries.append((child_text(el, "readable") or "unset", child_text(el, "editable") or "unset"))
    for r, e in sorted(set(entries)):
        add(tgt, "permset", "exact", rel, f"readable={clean(r, 10)}, editable={clean(e, 10)}")
    if len(entries) > 1:
        add(tgt, "permset", "exact", rel, f"{len(entries)} duplicate fieldPermissions entries")


def scan_references(files, targets, warnings):
    refs = {t.key: {} for t in targets}

    def add(tgt, source, kind, rel, detail):
        lst = refs[tgt.key].setdefault((source, kind, rel), [])
        if detail not in lst:
            lst.append(detail)

    for path, rel, category in files:
        if category == "field" or not targets:
            continue
        try:
            data = read_bytes(path)
        except OSError:
            warnings.append(f"Unreadable file {path_code(rel)}; not scanned.")
            continue
        if category == "apex":
            text = strip_apex_comments(data.decode("utf-8", errors="replace"))
            for t in targets:
                text_lines_scan(text, t, add, "apex", rel, "")
            continue
        try:
            root = parse_xml(data)
        except ValueError:
            warnings.append(f"Malformed XML in {path_code(rel)}; fell back to plain-text heuristic matching.")
            text = data.decode("utf-8", errors="replace")
            for t in targets:
                text_lines_scan(text, t, add, category, rel, " (XML did not parse)")
            continue
        for t in targets:
            (flow_scan if category == "flow" else permset_scan)(root, t, add, rel)
    return refs


def render_refs(table):
    if not table:
        return ["  - None found in scanned local files (this is not proof of no usage)."]
    out = []
    for (source, kind, rel), details in sorted(table.items(), key=lambda kv: (kv[0][1] != "exact", kv[0][0], kv[0][2])):
        shown = [code(clean(d, 120, redact=False)) for d in details[:MAX_DETAILS]]
        if len(details) > MAX_DETAILS:
            shown.append(f"+{len(details) - MAX_DETAILS} more")
        label = "Exact static match" if kind == "exact" else "Heuristic match (verify by hand)"
        out.append(f"  - {label}, {SOURCE_LABEL[source]}: {path_code(rel)}: {', '.join(shown)}")
    return out


# ------------------------------------------------------------------- output

STATUS_TEXT = {
    "described": "description present",
    "missing_description": "valid metadata, description missing or blank",
    "invalid": "INVALID metadata (not the same as a missing description)",
    "unreadable": "UNREADABLE file (not the same as a missing description)",
}


def build_brief(project_dir, changed_path=None):
    root = os.path.abspath(project_dir)
    if os.path.islink(root):
        raise BriefError("project path is a symlink; refusing to read it")
    if not os.path.isdir(root):
        raise BriefError("project path is not a directory")
    warnings = []
    pkg_dirs, pkg_source = resolve_package_dirs(root, warnings)
    files = collect_files(root, pkg_dirs, warnings)
    fields, ignored = discover_fields(files, warnings)

    rejected, dupes, not_found = [], 0, []
    if changed_path:
        wanted, rejected, dupes = read_changed_fields(changed_path)
        chosen = []
        for obj, name in wanted:
            info = fields.get(f"{obj}.{name}".lower())
            if info:
                chosen.append(info)
            else:
                not_found.append(f"{obj}.{name}")
    else:
        chosen = sorted(fields.values(), key=lambda f: f.api.lower())

    # Invalid/unreadable field files carry no trustworthy type, but are still listed.
    targets = [Target(f) for f in chosen]
    refs = scan_references(files, targets, warnings)

    o = ["# Salesforce Change Brief", ""]
    o += ["Onboarding notes for a human or agent reviewer. Static, best-effort, read-only.",
          "This brief does not find every dependency and infers no business meaning.", ""]
    o += ["## Scope", "",
          f"- Project: {code(clean(os.path.basename(root) or '.', 80, redact=False))}",
          f"- Package directories ({pkg_source}): " + ", ".join(path_code(p) for p in pkg_dirs),
          f"- Field selection: " + (f"reviewed list from `--changed-fields` ({len(chosen)} matched)"
                                   if changed_path else "all custom fields found locally (no `--changed-fields` given)"),
          f"- Custom fields found locally: {len(fields)}; field files ignored (standard objects or non-custom fields): {ignored}",
          f"- Source files scanned: {len(files)}", ""]
    o += ["## Coverage and limits", "",
          "- Scanned: local source-format `*.field-meta.xml`, `*.flow-meta.xml`, `*.permissionset-meta.xml`, `*.cls`, `*.trigger` under the package directories.",
          "- Exact static match: the full `Object__c.Field__c` name in code, a Flow `<field>` element under an element naming the same object, or a permission set `fieldPermissions` entry.",
          "- Heuristic match: only the field name was found; the object is not confirmed. Open the file and check.",
          "- Not covered: dynamic expressions and dynamic SOQL/strings built at runtime, org-only metadata not in this repo, installed/managed packages, reports, layouts, profiles, integrations, and external users or systems.",
          "- Apex comment stripping is naive; a `//` inside a string can hide later text on that line.",
          "- Free text is redacted on a best-effort basis (emails, secret-like words, long tokens, record IDs, phone-like numbers). Review before sharing.", ""]

    o += ["## Fields", ""]
    if not chosen:
        o += ["No matching custom fields to report.", ""]
    for f in chosen:
        o += [f"### {code(f.api)}", "",
              f"- Field type: {code(f.ftype)}",
              f"- Evidence (relative to project root): {path_code(f.rel)}",
              f"- Metadata status: {STATUS_TEXT[f.status]}"]
        if f.detail:
            o.append(f"- Problem: {code(clean(f.detail, 120, redact=False))}")
        if f.status in ("described", "missing_description"):
            o.append("- Existing description (quoted as plain text): " + (code(clean(f.description)) if f.description else "none"))
            o.append("- Existing help text (quoted as plain text): " + (code(clean(f.help_text)) if f.help_text else "none"))
        o.append("- Static references:")
        o += render_refs(refs[f.api.lower()])
        if f.status == "described":
            o.append("- Review placeholder: `[TODO reviewer: confirm the existing description is still accurate for this change]`")
        elif f.status == "missing_description":
            o.append("- Review placeholder: `[TODO reviewer: description to be written by the field owner]`")
        else:
            o.append("- Review placeholder: `[TODO reviewer: fix this metadata file before describing the field]`")
        o.append("")

    o += ["### Questions for the reviewer", "",
          "- Who owns each field and approves its description wording?",
          "- Does the change affect data, access, or automation? What evidence supports that?",
          "- Which references listed above were opened and confirmed by a person?",
          "- What lives outside this repo (org-only metadata, packages, external users) that must be checked separately?", ""]

    if not_found or rejected or dupes:
        o += ["## Input notes", ""]
        for api in not_found:
            o.append(f"- Not found locally as a custom field: {code(api)}")
        for n, text in rejected:
            o.append(f"- Rejected line {n} of the changed-fields file (expected `Object__c.Field__c`): {code(text)}")
        if dupes:
            o.append(f"- Ignored {dupes} duplicate changed-field line(s).")
        o.append("")
    if warnings:
        o += ["## Warnings", ""]
        o += [f"- {w}" for w in warnings[:MAX_WARNINGS]]
        if len(warnings) > MAX_WARNINGS:
            o.append(f"- ...and {len(warnings) - MAX_WARNINGS} more.")
        o.append("")

    o += ["## Validation checklist", "",
          "- [ ] Field API names match the reviewed change list.",
          "- [ ] Every invalid or unreadable metadata file is fixed or explained.",
          "- [ ] Every heuristic reference was opened and judged by a person.",
          "- [ ] Dynamic, org-only, packaged, and external usage was checked by other means.",
          "- [ ] Any new field descriptions were written and reviewed by people, outside this tool.",
          "- [ ] Your team's own validation was run in an environment you are authorized to use. This tool ran no deploy commands.",
          "", "---", "",
          f"Generated by Salesforce Change Brief {__version__}, built by Tidal Swing. Read-only; no telemetry.", ""]
    return "\n".join(o)


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="sf_change_brief.py",
        description="Print a Markdown onboarding brief for custom fields in a local Salesforce DX project.")
    ap.add_argument("project", help="path to a local Salesforce DX project directory")
    ap.add_argument("--changed-fields", metavar="FILE",
                    help="reviewed field API names (Object__c.Field__c), one per line; # comments allowed")
    ap.add_argument("--version", action="version", version=__version__)
    args = ap.parse_args(argv)
    try:
        brief = build_brief(args.project, args.changed_fields)
    except BriefError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    sys.stdout.write(brief)
    return 0


if __name__ == "__main__":
    sys.exit(main())

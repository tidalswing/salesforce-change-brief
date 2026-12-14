import contextlib
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import sf_change_brief as sf  # noqa: E402

SAMPLE = os.path.join(ROOT, "examples", "sample-project")
CHANGED = os.path.join(ROOT, "examples", "changed-fields.txt")
NS = 'xmlns="http://soap.sfdc.com/2006/04/metadata"'


def write(base, rel, text):
    path = os.path.join(base, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def field_xml(name, extra="", ftype="Text"):
    return f'<?xml version="1.0"?><CustomField {NS}><fullName>{name}</fullName>{extra}<type>{ftype}</type></CustomField>'


FIELD_DIR = "force-app/objects/Thing__c/fields/"


class BriefTests(unittest.TestCase):
    def test_example_end_to_end(self):
        out = sf.build_brief(SAMPLE, CHANGED)
        self.assertIn("Exact static match, Flow", out)
        self.assertIn("Exact static match, Apex", out)
        self.assertIn("Exact static match, Permission set", out)
        self.assertIn("Heuristic match", out)  # Budget__c in a Flow formula
        self.assertIn("valid metadata, description missing", out)  # Budget__c
        self.assertNotIn("Start_Date__c", out)  # not in reviewed list
        self.assertNotIn("](", out)  # no Markdown links

    def test_cli_main_stdout(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = sf.main([SAMPLE, "--changed-fields", CHANGED])
        self.assertEqual(code, 0)
        self.assertTrue(buf.getvalue().startswith("# Salesforce Change Brief"))

    def test_missing_vs_invalid_vs_unreadable(self):
        with tempfile.TemporaryDirectory() as d:
            write(d, FIELD_DIR + "Blank__c.field-meta.xml", field_xml("Blank__c", "<description>  </description>"))
            write(d, FIELD_DIR + "Broken__c.field-meta.xml", "<CustomField><oops></CustomField>")
            write(d, FIELD_DIR + "Evil__c.field-meta.xml", '<!DOCTYPE x [<!ENTITY a "b">]><CustomField/>')
            write(d, FIELD_DIR + "Gone__c.field-meta.xml", field_xml("Gone__c"))
            real = sf.read_bytes

            def flaky(path):
                if path.endswith("Gone__c.field-meta.xml"):
                    raise OSError("denied")
                return real(path)

            with mock.patch.object(sf, "read_bytes", flaky):
                out = sf.build_brief(d)
        self.assertIn("valid metadata, description missing or blank", out)
        self.assertEqual(out.count("INVALID metadata"), 2)
        self.assertEqual(out.count("UNREADABLE file"), 1)

    def test_path_escape_and_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as outside:
            write(outside, "secret.cls", "class S { Thing__c.A__c }")
            write(d, "sfdx-project.json",
                  '{"packageDirectories":[{"path":"../x"},{"path":"/etc"},{"path":"force-app"}]}')
            write(d, FIELD_DIR + "A__c.field-meta.xml", field_xml("A__c", "<description>d</description>"))
            try:
                os.symlink(os.path.join(outside, "secret.cls"), os.path.join(d, "force-app", "Leak.cls"))
                linked = True
            except (OSError, NotImplementedError):
                linked = False
            out = sf.build_brief(d)
            self.assertEqual(out.count("Rejected a packageDirectories path"), 2)
            if linked:
                self.assertIn("Skipped symlinked file", out)
                self.assertNotIn("Leak.cls`: ", out.split("Warnings")[0])
            write(d, "sfdx-project.json", '{"packageDirectories":[{"path":"../x"}]}')
            with self.assertRaises(sf.BriefError):
                sf.build_brief(d)

    def test_markdown_inert_and_redacted(self):
        desc = "[click](javascript:alert(1)) `x` <b>hi</b>\n# heading mail me@example.com"
        with tempfile.TemporaryDirectory() as d:
            write(d, FIELD_DIR + "A__c.field-meta.xml", field_xml("A__c", f"<description>{desc}</description>"))
            out = sf.build_brief(d)
        self.assertNotIn("me@example.com", out)
        self.assertIn("[redacted-email]", out)
        line = next(l for l in out.splitlines() if l.startswith("- Existing description"))
        self.assertTrue(line.split(": ", 1)[1].startswith("``"))  # fenced as code
        self.assertNotIn("\n# heading", out)

    def test_changed_fields_malformed_and_duplicates(self):
        with tempfile.TemporaryDirectory() as d:
            write(d, FIELD_DIR + "A__c.field-meta.xml", field_xml("A__c", "<description>d</description>"))
            cf = write(d, "changed.txt", "# c\nThing__c.A__c\nthing__c.a__c\n../../etc/passwd\nThing__c.Nope__c\n")
            out = sf.build_brief(d, cf)
        self.assertIn("Ignored 1 duplicate", out)
        self.assertIn("Rejected line 4", out)
        self.assertIn("Not found locally", out)

    def test_malformed_flow_falls_back_to_heuristic(self):
        with tempfile.TemporaryDirectory() as d:
            write(d, FIELD_DIR + "A__c.field-meta.xml", field_xml("A__c", "<description>d</description>"))
            write(d, "force-app/flows/Bad.flow-meta.xml", "<Flow><field>A__c</field>")
            out = sf.build_brief(d)
        self.assertIn("Malformed XML", out)
        self.assertIn("Heuristic match", out)


if __name__ == "__main__":
    unittest.main()

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path


SPEC = importlib.util.spec_from_file_location("check_docs", Path(__file__).parents[1] / "check_docs.py")
check_docs = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = check_docs
SPEC.loader.exec_module(check_docs)


class DocumentationCheckerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_broken_paths_fragments_and_unicode_duplicate_slugs(self):
        self.write("README.md", "# 한글 제목\n# 한글 제목\n[ok](page.md#한글-제목-1) [bad](page.md#없음) [missing](no.md)\n")
        self.write("page.md", "# 한글 제목\n# 한글 제목\n")
        errors = check_docs.check(self.root)
        self.assertEqual(len(errors), 2)
        self.assertTrue(any("no.md" in e for e in errors))
        self.assertTrue(any("없음" in e for e in errors))

    def test_code_fences_and_inline_code_are_ignored(self):
        self.write("README.md", "`[bad](missing.md)`\n```md\n[bad](missing2.md)\n```\n[ok](page.md)\n")
        self.write("page.md", "# Page\n")
        self.assertEqual(check_docs.check(self.root), [])

    def test_reference_definition_parentheses_and_images(self):
        self.write("README.md", "![image](assets/(v1).png)\n[page][ref]\n[ref]: <page (draft).md#draft>\n")
        self.write("assets/(v1).png", "x")
        self.write("page (draft).md", "# Draft\n")
        self.assertEqual(check_docs.check(self.root), [])

    def test_outside_symlink_is_rejected(self):
        self.write("README.md", "[escape](outside.md)\n")
        outside = Path(self.tmp.name).parent / (self.root.name + "-outside.md")
        outside.write_text("# outside", encoding="utf-8")
        try:
            (self.root / "outside.md").symlink_to(outside)
        except (OSError, NotImplementedError):
            outside.unlink(missing_ok=True)
            self.skipTest("symlinks unavailable")
        errors = check_docs.check(self.root)
        self.assertTrue(any("outside workspace" in e for e in errors))
        outside.unlink(missing_ok=True)

    def test_inventory_and_orphans(self):
        self.write("README.md", "[Guide](guide/)\n")
        self.write("guide/README.md", "[Child](child.md)\n")
        self.write("guide/child.md", "# Child\n")
        self.write("orphan.md", "# Orphan\n")
        self.assertIn("guide/child.md\t1", check_docs.inventory(self.root))
        self.assertEqual(check_docs.orphans(self.root), ["orphan.md"])


    def test_github_slug_preserves_hyphens_underscores_and_inline_code(self):
        self.write("README.md", "[x](page.md#adr-gv-001--graph-renderer) [y](page.md#foo_bar)\n")
        self.write("page.md", "# ADR-GV-001 — Graph renderer\n# Foo_bar\n# `Inline` code\n")
        self.assertEqual(check_docs.check(self.root), [])
        self.assertIn("inline-code", check_docs.anchors((self.root / "page.md").read_text(encoding="utf-8")))

    def test_missing_reference_and_line_number(self):
        self.write("README.md", "\n\n[broken][unknown]\n")
        errors = check_docs.check(self.root)
        self.assertEqual(len(errors), 1)
        self.assertTrue(errors[0].startswith("README.md:3:"))
        self.assertIn("missing reference definition", errors[0])

    def test_analysis_is_scanned(self):
        self.write("analysis/model.md", "[broken](missing.md)\n")
        errors = check_docs.check(self.root)
        self.assertTrue(any("analysis" in e for e in errors))
    def test_link_line_after_fence_and_parent_navigation(self):
        self.write("README.md", "```text\nvery long ignored content\n```\n[page](guide/page.md)\n[bad](missing.md)\n")
        self.write("guide/page.md", "[other](../other.md)\n")
        self.write("other.md", "# Other\n")
        errors = check_docs.check(self.root)
        self.assertEqual(len(errors), 1)
        self.assertTrue(errors[0].startswith("README.md:5:"))
        self.assertEqual(check_docs.orphans(self.root), [])

    def test_outside_path_rejected_without_symlink(self):
        self.write("README.md", "[escape](../outside.md)\n")
        self.assertIn("outside workspace", check_docs.check(self.root)[0])

    def test_explicit_exclude(self):
        page = self.write("unrelated.md", "[missing](missing.md)\n")
        self.write("README.md", "# Main\n")
        self.assertEqual(check_docs.check(self.root, {page.resolve()}), [])
        self.assertEqual(len(check_docs.check(self.root)), 1)

if __name__ == "__main__":
    unittest.main()

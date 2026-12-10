import unittest

import pymupdf

from tutor.preparsed_pdf import page_text, prepare
from tutor.storage import digest


class ParsedPdf(unittest.TestCase):
    def test_source_identity_and_physical_page_count_are_required(self):
        with pymupdf.open() as pdf:
            pdf.new_page()
            pdf.new_page()
            source = pdf.tobytes()
        with self.assertRaisesRegex(ValueError, "exact original PDF"):
            prepare({"format": 1, "sha256": "different"}, source)
        with self.assertRaisesRegex(ValueError, "every PDF page"):
            prepare({"format": 1, "sha256": digest(source), "pages": [{"page": 1}]}, source)

    def test_unreliable_formula_layout_falls_back_to_native_prose(self):
        prose = "A valid elementary row operation can add a scalar multiple of one row to another."
        page = {"native": prose + "\n\uf8ee1 2", "native_bad_glyphs": 1,
                "native_blocks": [{"text": prose}, {"text": "\uf8ee1 2"}],
                "markdown": "Some unrelated content on a different page. $xyz$.", "formulas": 1}
        copy, method = page_text(page)
        self.assertEqual(method, "prose")
        self.assertIn(prose, copy)
        self.assertNotIn("\uf8ee", copy)
        self.assertNotIn("unrelated", copy)

    def test_malformed_formula_uses_prose_even_when_layout_matches_native_text(self):
        prose = "A valid elementary row operation can add a scalar multiple of one row to another."
        page = {"native": prose + "\n\uf8ee1 2", "native_bad_glyphs": 1,
                "native_blocks": [{"text": prose}, {"text": "\uf8ee1 2"}], "formulas": 1}
        for math in (r"\frac{1}{2", r"\begin{array}{cc} x & y \end{matrix}"):
            with self.subTest(math=math):
                page["markdown"] = f"{prose}\n\n$${math}$$"
                self.assertEqual(page_text(page)[1], "prose")
        page["markdown"] = prose + r" $$\frac{1}{2}$$"
        self.assertEqual(page_text(page)[1], "layout")

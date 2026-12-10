import unittest
from io import BytesIO

from docx import Document
from pptx import Presentation
from pptx.util import Inches

from tutor.importer import extract, outline_from
from tutor.office_source import OfficeSourceError


def bytes_of(document):
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


class OfficeSource(unittest.TestCase):
    def test_word_headings_create_ordered_sections_with_table_text(self):
        word = Document()
        word.add_heading("Data distributions", level=1)
        word.add_heading("Histogram area", level=2)
        word.add_paragraph("आवृत्ति को क्षेत्रफल से समझें।")
        row = word.add_table(rows=1, cols=2).rows[0]
        row.cells[0].text = "Width"
        row.cells[1].text = "Frequency density"
        records = list(extract("outline.docx", bytes_of(word), [], outline=True))
        self.assertEqual([locator for locator, _ in records], ["Data distributions", "Histogram area"])
        self.assertIn("आवृत्ति को क्षेत्रफल से समझें।", records[1][1])
        self.assertIn("Width | Frequency density", records[1][1])
        topics = outline_from("\n".join(text for _, text in records))
        self.assertEqual(topics[1]["parent"], topics[0]["id"])

    def test_powerpoint_preserves_slide_numbers_and_excludes_speaker_notes(self):
        presentation = Presentation()
        opening = presentation.slides.add_slide(presentation.slide_layouts[5])
        opening.shapes.title.text = "Frequency density"
        presentation.slides.add_slide(presentation.slide_layouts[6])
        worked = presentation.slides.add_slide(presentation.slide_layouts[5])
        worked.shapes.title.text = "Worked example"
        worked.notes_slide.notes_text_frame.text = "Speaker notes are omitted from extracted passages."
        table = worked.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(5), Inches(2)).table
        for row, values in enumerate((("Width", "Count"), ("4", "12"))):
            for column, text in enumerate(values):
                table.cell(row, column).text = text
        records = list(extract("reading.pptx", bytes_of(presentation), []))
        self.assertEqual([locator for locator, _ in records], ["Slide 1", "Slide 2", "Slide 3"])
        self.assertEqual(records[1][1], "")
        self.assertIn("Width | Count\n4 | 12", records[2][1])
        self.assertNotIn("Speaker notes", records[2][1])

    def test_corrupt_office_file_has_an_actionable_error(self):
        with self.assertRaisesRegex(OfficeSourceError, "Open the file in Word or PowerPoint"):
            list(extract("broken.docx", b"not an Office file", []))

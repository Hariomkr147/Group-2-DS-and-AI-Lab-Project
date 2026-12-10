import unittest

from tutor.importer import extract, outline_from


class HTMLSource(unittest.TestCase):
    def test_schedule_topics_use_main_and_preserve_table_headers(self):
        html = b"""
            <div><h1>Sidebar navigation</h1></div>
            <main><h1>Geology</h1><table><caption>Lecture sequence</caption>
            <tr><th>Week</th><th>Lecture topics</th><th>Reading</th></tr>
            <tr><td>1</td><td>Plate <em>tectonics</em></td><td>Chapter 3</td></tr>
            <tr><td>2</td><td>Volcanoes</td><td>Chapter 4</td></tr>
            <tr><td>3</td><td>Volcanoes</td><td>Chapter 5</td></tr></table></main>
        """
        notes = []
        records = list(extract("schedule.html", html, notes, outline=True))
        outline = outline_from("\n".join(body for _, body in records))
        self.assertEqual([row["title"] for row in outline], ["Geology", "Lecture sequence", "Plate tectonics", "Volcanoes"])
        self.assertEqual(outline[2]["parent"], outline[1]["id"])
        self.assertIn("Week: 1 | Lecture topics: Plate tectonics | Reading: Chapter 3", records[-1][1])
        self.assertEqual(notes, [])

    def test_complex_reading_table_keeps_text_and_warns(self):
        html = b"""
            <h1>Sample sizes</h1><table><caption>Notes for Review</caption>
            <tr><th>Year</th><th>Count</th></tr><tr><td colspan="2">Pending measurements</td></tr></table>
        """
        notes = []
        [(locator, passage)] = list(extract("reading.html", html, notes))
        self.assertEqual(locator, "Sample sizes")
        self.assertIn("Notes for Review", passage)
        self.assertIn("Pending measurements", passage)
        self.assertTrue(any("could not be aligned" in note for note in notes))

import unittest

from tutor.edition_changes import compare_editions


class EditionChanges(unittest.TestCase):
    def test_same_file_and_text_with_changed_topic_assignment(self):
        source = {"id": "a", "filename": "field.md", "title": "Field guide", "scope": "reading", "sha": "same",
                  "effective": None, "expires": None, "url": None, "missing_pages": []}
        old = {"id": "one", "source": "a", "locator": "Methods", "body_hash": "same-text", "topics": ["notes"]}
        new = {**old, "id": "two", "source": "b", "topics": ["measurements"]}
        outline = [{"id": "notes", "title": "Field notes"}, {"id": "measurements", "title": "Measurements"}]
        items = [{"id": "p1", "skill": "notes", "prompt": "What belongs in the notes?", "essay_rubric": None}]
        changes = compare_editions([source], [{**source, "id": "b"}], [old], [new], outline, outline, items)
        self.assertEqual(changes["topics"], [])
        compared = changes["sources"][0]
        self.assertFalse(compared["file_changed"])
        self.assertEqual(compared["locators"], [{"locator": "Methods", "status": "changed",
                                                 "text_changed": False, "topics_changed": True}])
        self.assertEqual(changes["items"][0]["reasons"], ["topic_or_reading"])

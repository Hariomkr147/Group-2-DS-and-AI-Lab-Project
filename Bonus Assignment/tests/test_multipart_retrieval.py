import unittest
from unittest.mock import patch

import numpy as np

from tutor.retrieval import fallback_keywords, search


class MultipartRetrieval(unittest.TestCase):
    def test_fallback_keeps_combining_marks_and_removes_english_stop_words(self):
        self.assertEqual(fallback_keywords("What is ‘संविधान सभा’?"), "संविधान सभा")
        self.assertEqual(fallback_keywords("Explain cafe\u0301?"), "Explain cafe\u0301")

    def test_uses_one_embedding_batch_and_interleaves_results(self):
        question = "Explain a convergent plate boundary and why thick magma traps gas."
        context = "\nSelected topic: Plate tectonics"
        vectors = np.array([[1.0], [2.0], [3.0]])
        broad = [{"id": "trench", "dense_hit": True}, {"id": "ridge"}]
        first = [{"id": "trench", "lexical_hit": True}]
        second = [{"id": "eruption", "dense_hit": True}]
        with patch("tutor.retrieval.embed", return_value=vectors) as embedder, \
             patch("tutor.retrieval.ranked_search", side_effect=[broad, first, second]) as retriever:
            results = search("edition", question + context, limit=3, topic="tectonics", as_of="2020-01-01")
        embedder.assert_called_once_with([
            question + context, "Explain a convergent plate boundary" + context, "why thick magma traps gas." + context,
        ], query=True)
        self.assertEqual([row["id"] for row in results], ["trench", "eruption", "ridge"])
        self.assertTrue(results[0]["dense_hit"] and results[0]["lexical_hit"])
        self.assertTrue(all(call.args[-2:] == ("tectonics", "2020-01-01") for call in retriever.call_args_list))

import unittest
from unittest.mock import patch
from uuid import uuid4

from tutor.answers import answer
from tutor.linear_exam import checked_step, outside_topic


class LinearExam(unittest.TestCase):
    def test_exam_templates_cover_paraphrases_and_keep_choices_separate(self):
        cases = [
            ("Consider the subspace of matrices [[a,b],[c,d]] defined by a=b and c+d=0. Find the dimension of W.",
             "Dimension of a vector space", "free parameter"),
            ("The matrix A has determinant 6. Which operations transform it?\nA. Swap two rows\nB. Multiply A by −2",
             "Effect of elementary row operations on the determinant of a matrix", "each row"),
            ("Let A = [[k,2],[3,4]]. For what k does Ax = 0 have infinitely many solutions?",
             "The rank-nullity theorem", "free variable"),
            ("Let T have standard matrix A = [[2,0],[3,1]]. Let B represent T in the ordered "
             "basis {(1,2),(2,3)} for both the domain and codomain. Compute the determinant of B.",
             "Properties of similar matrices", "from the original matrix"),
            ("Suppose P_W is orthogonal projection onto the plane W = {(x,y,z): x+y+z=0}. "
             "If (a,b,c) is in the kernel of P_W, find a+b+c.",
             "Exercises", "multiple of that normal"),
            ("A generic point on the graph is (x,y,x²). Which expression gives the squared distance to (1,2,3)?",
             "Dot product in Euclidean space of dimension n: length and angle", "coordinate differences"),
        ]
        for question, section, phrase in cases:
            with self.subTest(section=section):
                step = checked_step(question)
                self.assertIsNotNone(step)
                self.assertEqual(step.section, section)
                self.assertIn(phrase, step.question)

    def test_ineligible_prompts_still_use_normal_scope_handling(self):
        self.assertIsNone(checked_step("Let B represent a linear map in different bases for the domain and codomain. "
                                       "Find the determinant of B."))
        self.assertIsNone(checked_step("Use the determinant to choose a row operation. Also tell me a cricket score."))
        self.assertIsNone(outside_topic("Is the operator taking partial derivatives linear?"))
        self.assertIsNotNone(outside_topic("For f(x,y)=x²+y², what does the Hessian test say at (0,0)?"))

    def test_checked_hint_works_without_requesting_verification(self):
        version = {"id": uuid4(), "index_key": "test", "outline": [], "pack_title": "IITM BS · Linear Algebra"}
        row = {"id": uuid4(), "title": "Linear Algebra", "locator": "Page 149", "scope": "reading",
               "body": "Checked rule", "topics": [], "effective": None, "expires": None}
        question = "Let A = [[k,2],[3,4]]. For what k does Ax = 0 have infinitely many solutions?"
        with (patch("tutor.answers.index_for", return_value=None),
              patch("tutor.reading_steps.find_reading", return_value=row),
              patch("tutor.answers.generate") as generate,
              patch("tutor.answers.check_cooldown") as quota_check):
            response = answer(version, question, [], "ask")
        self.assertEqual(response["status"], "answered")
        self.assertIn("free variable", response["paragraphs"][0]["text"])
        self.assertEqual(response["citations"][0]["id"], str(row["id"]))
        self.assertEqual(response["models"]["guard_strategy"], "reviewed-reading")
        generate.assert_not_called()
        quota_check.assert_not_called()

import json
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from tutor.answers import Draft, Paragraph, Verdict, checked_draft
from tutor.arithmetic import arithmetic_issue


class ArithmeticChecks(unittest.TestCase):
    def test_exact_decimal_fraction_percent_and_rounded_values(self):
        for worked in (
            r"$0.1 + 0.2 = 0.3$",
            r"$P(A\mid B) = \frac{0.12}{0.30} = 2/5 = 40\%$",
            r"$\frac{1}{1 + \tfrac{1}{2}}=2/3$",
            r"$(-2)^2 = 4$",
            r"$1/3 \approx 0.333$",
            r"$\sin(0)=0$",
            "The calculation is 12 / 30 = 0.4.",
            "The calculation is .4 = 40%.",
            "The stored variable is x1 = 3. It was recorded on 2024-10-20 = 2024-10-20.",
            "$$$$",
        ):
            with self.subTest(worked=worked):
                self.assertIsNone(arithmetic_issue([worked]))

    def test_incorrect_equality_identifies_paragraph_and_recomputes_values(self):
        worked = r"$$\begin{aligned} 1+2&=3 \\ 3\times 9&=21 \end{aligned}$$"
        problem = arithmetic_issue(["Let us work in two steps.", worked])
        self.assertIn("paragraph 2", problem)
        self.assertIn("27 on the left and 21 on the right", problem)
        self.assertIn("divides by zero", arithmetic_issue([r"$\frac{1}{0}=0$"]))
        self.assertIsNotNone(arithmetic_issue([r"$1/3=0.333$"]))
        self.assertIsNotNone(arithmetic_issue(["The calculation is 12 / 30 = 0.3 [reading]."]))

    def test_bad_arithmetic_uses_one_repair_and_cannot_skip_verification(self):
        bad = Draft(paragraphs=[Paragraph(text=r"If $\frac{0.12}{0.30}=0.3$, which value would you compare it with?", passage_ids=["p1"])])
        good = Draft(paragraphs=[Paragraph(text="If 0.12 / 0.30 = 0.4, which value would you compare it with?", passage_ids=["p1"])])
        packet = {"evidence": [{"id": "p1"}]}
        for repaired in (False, True):
            with self.subTest(repaired=repaired):
                stages = []
                packets = []

                def step(stage, operation, *args):
                    stages.append(stage)
                    if stage == "generate":
                        packets.append(dict(args[-1]))
                    return operation(*args)

                with patch("tutor.answers.generate", side_effect=[bad, good if repaired else bad,
                                                                    Verdict(supported=True, reason="Verified")]) as model:
                    result = checked_draft(packet, "writer", step)
                self.assertEqual(result, good if repaired else None)
                self.assertIn("2/5 on the left and 3/10 on the right", packets[1]["repair"])
                self.assertEqual(stages, ["generate", "check_arithmetic", "generate", "check_arithmetic"] +
                                 (["verify"] if repaired else []))
                self.assertEqual(model.call_count, 3 if repaired else 2)

    def test_invalid_writer_json_gets_the_same_single_repair(self):
        malformed = json.dumps({"paragraphs": [{"text": "2 × 6 = 12", "passage_ids": ["p1"]}]})
        malformed = malformed.replace(r"\u00d7", "\times")
        with self.assertRaises(ValidationError) as invalid:
            Draft.model_validate_json(malformed)
        good = Draft(paragraphs=[Paragraph(text="What units belong with the area $2 × 6 = 12$?", passage_ids=["p1"])])
        with patch("tutor.answers.generate", side_effect=[invalid.exception, good, Verdict(supported=True, reason="Verified")]) as model:
            result = checked_draft({"evidence": [{"id": "p1"}]}, "writer",
                                   lambda _stage, operation, *args: operation(*args))
        self.assertEqual(result, good)
        self.assertIn("complete JSON draft", model.call_args_list[1].args[-1]["repair"])
        self.assertIn("Unicode math symbols", model.call_args_list[1].args[-1]["repair"])
        self.assertNotIn("repair", model.call_args_list[2].args[-1])

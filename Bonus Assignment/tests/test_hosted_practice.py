import unittest
from collections import Counter, defaultdict
from fractions import Fraction
from math import acos, degrees, isqrt

import numpy as np

from cloud.seed_hosted_practice import expanded_editions


class HostedPractice(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        banks = expanded_editions()
        cls.linear = banks["IITM BS · Linear Algebra"][1]
        cls.polity = banks["UPSC · Indian Polity (M. Laxmikanth)"][1]

    def test_every_numeric_key_against_an_independent_calculation(self):
        def det(rows):
            return round(np.linalg.det(rows))

        def rank(rows):
            return int(np.linalg.matrix_rank(rows))

        def norm(values):
            return isqrt(int(np.dot(values, values)))

        def projection(u, v):
            return Fraction(int(np.dot(u, v)), int(np.dot(v, v))) * v[0]

        def solve(rows, constants, position):
            return round(np.linalg.solve(rows, constants)[position])

        inconsistent = [[1, 1], [2, 2]]
        augmentation = [[1, 1, 4], [2, 2, 9]]
        similar = np.diag([-3, 1])
        basis_change = np.array([[1, 2], [0, 1]])
        expected = {
            5: [np.add((3, -2), (-7, 5))[0], np.add((-3, 2), (5, -4))[1]],
            6: [norm(np.add((8, 0), (-8, 0)))],
            9: [np.zeros((2, 5)).size],
            11: [np.add(-3, 8)],
            12: [np.multiply(-3, -4)],
            13: [(np.zeros((3, 4)) @ np.zeros((4, 2))).shape[1], np.dot((2, -1, 4), (3, 5, 2)),
                 (np.array([[1, 2], [0, -1]]) @ np.array([[3, 4], [2, 5]]))[0, 1]],
            17: [int(rank(inconsistent) == rank(augmentation)), 2 - rank(inconsistent), solve([[1, 1], [1, -1]], [7, 1], 0)],
            20: [det([[-7]])],
            21: [det([[2, 5], [3, 7]]), det([[-1, 4], [2, 3]]),
                 next(k for k in range(-10, 11) if det([[k, 6], [2, 3]]) == 0)],
            22: [det([[2, 1, 4], [0, -3, 2], [0, 0, 5]])],
            23: [det(np.diag([1, 7]) @ np.array([[1, 4], [0, 1]]))],
            24: [(-1) ** (2 + 3)],
            29: [np.array([[1, 2], [-3, 4]])[1, 0]],
            33: [solve([[1, 2], [3, -1]], [5, 1], 0)],
            34: [solve(np.diag([2, 3, -4]), [6, 12, 8], 2)],
            47: [det(np.diag([-4, 1])[[1, 0]])],
            49: [np.column_stack((np.zeros((4, 3)), np.zeros(4))).shape[1]],
            61: [solve([[2]], [-2], 0)],
            68: [solve([[1, 1], [1, -1]], [6, 2], 0)],
            70: [rank(np.vander([0, 1, 2, 3])), rank([[1, 1, 0]]), np.zeros((2, 3)).size],
            74: [rank(np.vstack((np.eye(3), np.zeros((2, 3)))))],
            76: [4 - rank(np.eye(4)[[0, 2]])],
            86: [(np.array([[2, -1], [3, 4]]) @ np.array([3, 2]))[0]],
            88: [rank(np.eye(3))],
            90: [len(np.array([[4, -2], [1, 1], [3, 0]]) @ np.ones(2)), (np.array([[2, 0], [1, -1]]) @ [3, 2])[1]],
            93: [rank(np.diag([1, 1, 1, 0, 0, 0, 0]))],
            98: [det(np.linalg.inv(basis_change) @ similar @ basis_change)],
            102: [rank([[1, 0, 0], [0, 1, 0]])],
            103: [rank(np.eye(4)[:3])],
            112: [norm((-6, 8))],
            113: [np.dot((2, 1), (3, -2))],
            114: [round(degrees(acos(np.dot([1, 0], [0, 1]))))],
            116: [norm((2, -3, 6))],
            117: [np.dot([1, 2, -4], [1, 2, -4])],
            119: [np.dot((1, 2, 3, 4), (-1, 0, 2, -1))],
            121: [int(np.linalg.norm([-5, 2], ord=1))],
            122: [norm(np.diag([2, 1]) @ [1, 0])],
            127: [projection((4, 7), (1, 0)), projection((5, 1), (1, 1)),
                  Fraction(int(np.dot((1, -4), (0, 2))), int(np.dot((0, 2), (0, 2))))],
        }
        actual = defaultdict(list)
        for item in self.linear:
            if item.numeric:
                actual[int(item.skill.removeprefix("topic-"))].append(Fraction(item.numeric.value))
        self.assertEqual(dict(actual), expected)

    def test_each_polity_topic_set_has_distinct_answers_and_distractors(self):
        topics = Counter(item.skill for item in self.polity)
        self.assertGreaterEqual(sum(count >= 3 for count in topics.values()), 80)
        for item in self.polity:
            with self.subTest(prompt=item.prompt):
                self.assertEqual(len(set(item.choices)), 3)
                self.assertIn(item.answer, range(3))
                self.assertNotEqual(item.hint, item.explanation)

    def test_selected_polity_keys_against_the_constitution_and_statutes(self):
        # Articles 23(2), 123(1), 324(5), 338B, 352(3), 359(1) and 371J.
        expected = {
            "Does Article 23 permit the state to impose compulsory service for public purposes without discrimination on the grounds it lists?":
                "Yes. Clause (2) contains that provision.",
            "When can the President use the ordinary Article 123 ordinance power, assuming immediate action is necessary?":
                "When both Houses of Parliament are not simultaneously in session",
            "Which office enjoys constitutional removal protection comparable to that of a Supreme Court judge under Article 324(5)?":
                "Chief Election Commissioner",
            "Which article provides for the National Commission for Backward Classes?": "Article 338B",
            "What form of Union Cabinet decision does Article 352 require before the President issues a national emergency proclamation?":
                "Its decision must be communicated in writing.",
            "Under Article 359, which rights cannot be included in an order suspending the right to move a court for enforcement?":
                "Articles 20 and 21",
            "Which article makes special provisions with respect to Karnataka?": "Article 371J",
            # Representation of the People Act, 1951, sections 80A and 81.
            "Which court has jurisdiction to try an election petition under Section 80A of the 1951 Act?": "The relevant High Court",
            "What is the ordinary deadline under Section 81 to present an election petition from the returned candidate’s date of election?":
                "Forty-five days",
        }
        choices = {item.prompt: item.choices[item.answer] for item in self.polity}
        for prompt, answer in expected.items():
            with self.subTest(prompt=prompt):
                self.assertEqual(choices[prompt], answer)

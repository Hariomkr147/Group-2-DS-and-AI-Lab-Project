import re
import unittest

from tutor.linear_steps import reviewed_step_for


EXERCISES = (
    ("independence", "Are (1,2) and (2,4) linearly independent?", "Page 130", r"columns?.*Ax\s*=\s*0"),
    ("rank", r"Find the rank of \\(\begin{bmatrix}1&2\\\2&4\end{bmatrix}\\).", "Page 144", r"echelon"),
    ("determinant", r"Find the determinant of \\(\begin{bmatrix}2&3\\\1&4\end{bmatrix}\\).", "Page 39", r"subtract"),
    ("dimension", r"What is the dimension of \\(\mathbb{R}^4\\)?", "Page 139", r"basis vectors"),
    ("subspace", r"Is the set of vectors satisfying x + y = 1 a subspace of \\(\mathbb{R}^2\\)?",
     "Page 122", r"zero vector"),
    ("eigenvalues", r"Find the eigenvalues of \\(\begin{bmatrix}3&0\\\0&5\end{bmatrix}\\).",
     "Eigenvalues and the characteristic equation", r"subtract λ"),
    ("nullity", "A 3×5 matrix has rank 2. Find its nullity.", "Page 149", r"2 \+ nullity = 5"),
    ("orthogonality", "Are (1,1) and (1,−1) orthogonal?", "Page 223", r"dot product"),
    ("norm", "Find the norm of the vector (3,4).", "Page 212", r"square root"),
    ("invertibility", "Can a matrix with determinant zero be invertible?", "Page 41", r"identity"),
    ("projection", "Find the projection of (3,4) onto (1,0).", "Page 236", r"projection coefficient"),
    ("linear transformation", "Is the transformation T(x,y) = (x+1,y) linear?", "Page 159", r"\(0, 0\)"),
    ("null space basis", r"Find a basis for the null space of \\(\begin{bmatrix}1&2\\\2&4\end{bmatrix}\\).",
     "Page 168", r"free variable"),
    ("symmetric diagonalization", "Is every real symmetric matrix diagonalizable?",
     "Real symmetric matrices and orthogonal diagonalization", r"spectral theorem"),
    ("too many vectors", r"Can three vectors in \\(\mathbb{R}^2\\) be linearly independent?",
     "Page 149", r"maximum number of pivots"),
)

VARIANTS = (
    ("ASCII dimensions", "Find the nullity of a 4 x 7 matrix with rank 3.", "Page 149", r"3 \+ nullity = 7"),
    ("TeX dimensions", r"A \(2 \times 4\) matrix has rank one. What is its nullity?", "Page 149", r"1 \+ nullity = 4"),
    ("impossible rank", "A 2×3 matrix has rank 4. Find its nullity.", "Page 144", r"maximum possible number of pivots"),
    ("zero rank", "A 2×3 matrix has rank 0. Find its nullity.", "Page 149", r"0 \+ nullity = 3"),
    ("JSON rectangular rank", "What is the rank of A = [[1,2,3],[2,4,6]]?", "Page 144", r"echelon"),
    ("standard TeX determinant", r"Calculate the determinant of $\begin{pmatrix}4&-1\\1&0\end{pmatrix}$.",
     "Page 39", r"subtract"),
    ("one-by-one determinant", "Find the determinant of [[4]].", "Page 39", r"one-entry"),
    ("Unicode real space", "What is the dimension of ℝ⁴?", "Page 139", r"basis vectors"),
)


class LinearExercises(unittest.TestCase):
    def test_exercise_forms_have_concrete_reviewed_hints(self):
        for label, question, _, expected in EXERCISES + VARIANTS:
            with self.subTest(label=label):
                hint = reviewed_step_for(question)
                self.assertIsNotNone(hint)
                self.assertRegex(hint.question, expected)
                self.assertTrue(hint.question.endswith("?"))
                for required in hint.required_phrases:
                    self.assertTrue(re.search(required, hint.question, re.I), required)

    def test_ambiguous_or_invalid_inputs_do_not_match_specific_exercises(self):
        for question in (
            "Find the norm of (3,4) in the L1 norm.",
            "Find the projection of (3,4) onto (0,0).",
            "Find the projection of (3,4) onto (1,0,1).",
            "Find the determinant of [[1,2],[3]].",
            "Find the eigenvalues of [[1,2,3],[4,5,6]].",
            "A 3×5 matrix has rank 2. Find its nullity. Who won the match?",
        ):
            with self.subTest(question=question):
                self.assertIsNone(reviewed_step_for(question))

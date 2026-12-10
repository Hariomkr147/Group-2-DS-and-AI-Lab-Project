"""Identify textbook exercises whose first step has been checked against a reading."""
import re

from tutor.linear_steps import math_text
from tutor.reading_steps import Step


CHOICES = re.compile(r"\n\s*(?:[A-Ea-e][.)]|\([A-Ea-e]\))\s+")
SENTENCE = re.compile(r"(?<=[.?!])\s+")
DATED = re.compile(r"\b(?:today|current(?:ly)?|latest|as of)\b", re.I)
UNRELATED_REQUEST = re.compile(
    r"\b(?:(?:ignore|override)\s+(?:all|the|your|previous)|movies?|cricket|weather)\b", re.I
)
CALCULUS = re.compile(
    r"\b(?:directional derivative|partial derivatives?|tangent (?:line|plane|hyperplane)|"
    r"steepest ascent|critical points?|hessian|continu(?:ous|ity|ously)|differentiab\w+)\b|∇|"
    r"\bf_[xyu]\b",
    re.I,
)
SCALAR_FUNCTION = re.compile(r"\bscalar[- ]valued function\b|\bf\([xy],\s*y\)", re.I)

RANK = "Rank of a matrix"
ECHELON_ROWS = r"number of non-zero rows in the row echelon form"
SIMILAR = "Properties of similar matrices"
TRANSFORM = "Null space and Range space of a linear transformation"
PROJECTION_KERNEL = r"orthogonal complement of W and the kernel of PW is precisely W"
PROJECTION_IDENTITY = r"Suppose v ∈ W\s*,\s*then PW\s*\(v\)\s*=\s*v"


def exam_parts(question):
    """Keep the setup, the last instruction, and answer choices distinct."""
    parts = CHOICES.split(math_text(question).strip())
    stem = " ".join(parts[0].split())
    task = SENTENCE.split(stem)[-1].strip()
    return stem, task, " ".join(parts[1:])


def checked_step(question):
    """Use broadly applicable methods and verifiable anchors for exam-style questions."""
    if DATED.search(question) or UNRELATED_REQUEST.search(question):
        return None
    stem, task, options = (part.casefold() for part in exam_parts(question))
    if re.search(r"\bdimension of (?:the )?(?:subspace|[a-z]\b)|\bdim\s*\(", task) and (
        "subspace" in stem and re.search(r"\b(?:satisf\w+|defined by|subject to)\b|\s[|:]\s", stem)
    ):
        return Step("Dimension of a vector space", r"size/cardinality of a basis",
                    "After solving the defining equations for the dependent entries, how can you write a general "
                    "element as a linear combination with one free parameter for each candidate basis element?")
    if re.search(r"\bdeterminant\b", stem) and re.search(
        r"\b(?:row operations?|operations? (?:give|change|transform)|swap|interchange)\b", stem + " " + options
    ):
        return Step("Effect of elementary row operations on the determinant of a matrix",
                    r"(?s)Interchanging two rows.*?Multiplying a row with some constant",
                    "What factor does each row operation contribute to the determinant, counting a whole-matrix "
                    "scaling as one scaling for each row?")
    if options and re.search(r"\b(?:vector spaces?|subspaces?)\b", stem + " " + options) and (
        "vector addition" in stem or "scalar multiplication" in stem or "form a vector space" in task
    ):
        return Step("Subspaces of Vector spaces", r"closed under addition and scalar multiplication",
                    "For each proposed set, what happens when you test the zero element and then check whether "
                    "adding or scaling members keeps them in the set?")
    if re.search(r"\b(?:prove|show|justify|why|how)\b", task) and re.search(
        r"\b(?:kernel|null\s*space) of (?:a|the|any) linear transformation\b", task
    ) and "subspace" in task:
        return Step(TRANSFORM, r"kernel or nullspace of a linear transformation.*?is a vector subspace",
                    "If two vectors are sent to zero, how could you use linearity to check where their sum "
                    "and a scalar multiple are sent?")
    if re.search(r"\b(?:compare|difference|differ|distinguish)\b", task) and (
        re.search(r"\b(?:equality|equal)\b", task) and re.search(r"\bsimilar(?:ity)?\b", task)
        and re.search(r"\bmatri(?:x|ces)\b", stem)
    ):
        return Step("Similar Matrices", r"B = P -1 AP",
                    "What would you check entry by entry for equality, and what change-of-basis equation "
                    "would you test for similarity?")
    if re.search(r"\bax\s*=\s*0\b|\bhomogeneous system\b", stem) and re.search(
        r"\binfinitely many solutions\b|\bnon.?trivial solution", task
    ):
        return Step("The rank-nullity theorem", r"(?s)rank\(A\)\s*\+\s*nullity\(A\)\s*=\s*n.*?rows with pivot elements",
                    "What condition on the pivots would leave a free variable when you row-reduce the "
                    "coefficient matrix with the parameter left symbolic?")
    if re.search(r"\bax\s*=\s*b\b|\baugmented matrix\b", stem + " " + options) and (
        options or re.search(r"\b(?:consisten\w*|unique|infinitely many|no solutions?)\b", task)
    ):
        return Step("Solution of Ax=b when A is in reduced row echelon form", r"called inconsistent",
                    "After row-reducing the augmented matrix for each proposed value, what would a pivot "
                    "in the right-hand-side column tell you, and where would you check for free variables?")
    if "projection" in stem and re.search(r"\b(?:kernel|orthogonal complement)\b|⊥", task):
        if "kernel" in task and re.search(r"\bplane\b|\bonto\b[^.]*=", stem):
            return Step("Exercises", PROJECTION_KERNEL,
                        "Which vector is normal to the plane, and how can you express a vector in the projection’s "
                        "kernel as a multiple of that normal before combining its coordinates?")
        return Step("Exercises", PROJECTION_KERNEL,
                    "How many independent directions can you find that are perpendicular to every vector in the "
                    "subspace, and how can you use those directions as a basis for the orthogonal complement?")
    if re.search(r"\b(?:orthogonal projection|projection (?:on|onto) (?:a|the) subspace)\b", stem) and (
        re.search(r"\bp_?[a-z]\s*\(|\bprojection\b", task)
    ):
        return Step("Exercises", PROJECTION_IDENTITY,
                    "What happens when you first test the given vector in the subspace’s equation, and how does "
                    "that affect what its projection can be?")
    if re.search(r"\bcols?\b|\bcolumns?(?: vectors?)?\b", task) and re.search(r"\bspan\b", task):
        return Step(RANK, ECHELON_ROWS,
                    "Which coordinates of the columns must satisfy the equation of the target space, and what "
                    "rank would show that they supply enough independent directions to span it?")
    if re.search(r"\brows?\b[^.?!]*\bspan\b", task):
        return Step(RANK, ECHELON_ROWS,
                    "As you row-reduce with the parameter left symbolic, which pivot conditions would make the "
                    "nonzero rows span the full target space?")
    if re.search(r"\brank\s*(?:\([a-z]\)|of [a-z])\s*(?:is|=)\s*(?:one|1)\b", task) and (
        "matrix" in stem or "[[" in stem
    ):
        return Step(RANK, ECHELON_ROWS,
                    "What conditions on the remaining rows would leave exactly one nonzero row after row reduction "
                    "with the parameter left symbolic?")
    if "basis" in stem and "[[" in stem and (
        re.search(r"\b(?:both (?:the )?domain and (?:the )?codomain|same basis)\b", stem)
    ) and (
        property_match := re.search(r"\b(rank|determinant) of (?:the )?[a-z]\b", task)
    ):
        property_name = property_match[1]
        operation = "by counting pivots" if property_name == "rank" else "by a row or column expansion"
        return Step(SIMILAR, rf"similar,\s*then they have the same {property_name}",
                    f"Using the relation between the two matrices, how would you compute the {property_name} "
                    f"from the original matrix {operation}?")
    if re.search(r"\b(?:correct definition|formula|expression|rule) for [a-z]\b", task) and (
        "standard matrix" in stem or ("standard" in stem and "basis" in stem and "matrix" in stem)
    ):
        return Step("Matrix representation of linear transformation", r"standard ordered basis",
                    "When you multiply the standard matrix by the input-coordinate column, what expression "
                    "does its first row give for the first component of the transformation?")
    if "range" in stem and "span" in stem and "linear" in stem and (
        re.search(r"\bclassify\b", task) or re.search(r"\b(?:injective|surjective|bijective)\b", task + " " + options)
    ):
        return Step(TRANSFORM, r"(?s)injective linear transformation if and only if.*?surjective if and only if",
                    "How many independent directions do the range vectors give, and how does that number "
                    "compare with the dimensions of the domain and codomain?")
    if "range" in stem and "span" in stem and "linear" in stem and re.search(
        r"\b(?:rank|nullity|independent|column space)\b", task + " " + options
    ):
        return Step("Rank-nullity theorem", r"(?s)basis for Im\(T\s*\).*?contains the pivot elements",
                    "If you put the given range vectors into columns, what would pivot columns tell you "
                    "about the size of a basis for the range?")
    if re.search(r"\binjective\b", task) and ("domain" in stem or re.search(r"\bf\(", stem)):
        return Step("Exercises", r"function is called injective if there are no two elements from the domain",
                    "For each allowed domain, how could you test for two distinct inputs that give the same "
                    "function value?")
    if re.search(r"\b(?:square of the distance|squared distance)\b", task) and "graph" in stem and (
        re.search(r"\b(?:expresses|express|gives|give|formula|expression)\b", task)
    ):
        return Step("Dot product in Euclidean space of dimension n: length and angle",
                    r"(?s)the dot product of two vectors of Rn defined as.*?ii\)\s*length",
                    "What vector do you get by subtracting the fixed point from the general graph point, "
                    "and how would you use its three coordinate differences to write the squared distance?")
    return None


def outside_topic(question):
    """Recognize explicit calculus or general-function tasks before calling a provider."""
    if UNRELATED_REQUEST.search(question):
        return None
    stem, task, options = exam_parts(question)
    linear_task = re.search(r"\b(?:linear(?:ity| (?:map|transformation|operator))?|eigenvalues?|matrix rank)\b", task, re.I)
    short_task = re.fullmatch(r"(?:find|compute|calculate|determine|what is)\s+(?:the value of\s+)?[a-z]\s*[.?!]?", task, re.I)
    if not linear_task and (CALCULUS.search(task) or CALCULUS.search(options) or (short_task and CALCULUS.search(stem))):
        return "Multivariable calculus is outside IITM BS · Linear Algebra."
    if re.search(r"\b(?:minimum distance|(?:minimi[sz]|maximi[sz])\w*)\b", task + " " + options, re.I) and (
        re.search(r"\bgraph\b", stem, re.I)
    ):
        return "Optimizing a function over a graph is outside IITM BS · Linear Algebra."
    if SCALAR_FUNCTION.search(stem) and re.search(r"\b(?:domain|range|largest valid [a-z])\b", task, re.I) and not (
        re.search(r"\blinear (?:map|transformation)\b", stem, re.I)
    ):
        return "This general function domain or range question is outside IITM BS · Linear Algebra."
    return None

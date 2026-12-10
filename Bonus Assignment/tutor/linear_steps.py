"""Choose a concrete next step from a checked Linear Algebra reading."""
from dataclasses import dataclass
import json
import re
import unicodedata

from tutor.reading_steps import Step


NUMBERS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
           "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen",
           "nineteen", "twenty")
NUMBER = r"(?:[0-9]{1,6}|" + "|".join(NUMBERS) + r")\b"
RANK = re.compile(rf"\brank\s*(?:of\s+|is\s+|[=:]\s*)?({NUMBER})", re.I)
COLUMNS = re.compile(rf"\b({NUMBER})\s+(?:matrix\s+)?columns\b", re.I)
COORDINATES = re.compile(r"[\[(]\s*[-+]?\d+(?:\.\d+)?(?:\s*,\s*[-+]?\d+(?:\.\d+)?)+\s*[\])]")
FIND = r"(?:find|calculate|compute|determine|work out|help me find)"
MATRIX_EXERCISE = re.compile(
    rf"(?:{FIND}|what (?:is|are))\s+(?:the\s+|a\s+)?"
    r"(?P<task>rank|determinant|eigenvalues|basis (?:of|for) the (?:null\s*space|kernel))\s+"
    r"(?:of|for)\s+(?:the\s+)?(?:matrix\s+)?(?:[a-z]\s*=\s*)?(?P<matrix>.+?)\s*[.?!]?", re.I,
)
MATRIX_TEX = re.compile(r"\\begin\{(?P<env>[pbvBV]?matrix)\}(?P<rows>[^{}]+)\\end\{(?P=env)\}")
SCALAR = r"[+-]?(?:\d{1,12}(?:\.\d{1,12})?|\.\d{1,12})(?:[eE][+-]?\d{1,3})?"
NUMBER_CELL = re.compile(SCALAR)
VECTOR = rf"(?:\(\s*{SCALAR}(?:\s*,\s*{SCALAR})+\s*\)|\[\s*{SCALAR}(?:\s*,\s*{SCALAR})+\s*\])"
REAL_SPACE = r"R(?:\s*\^\s*(?:\{\s*(?:\d+|n)\s*\}|\d+|n)|\d+|n)"
LINEAR_EXPRESSION = r"(?:[+-]?\s*(?:\d+\s*)?[xy](?:\s*[+-]\s*(?:\d+\s*)?[xy])?(?:\s*[+-]\s*\d+)?|[+-]?\d+)"
SIZED_MATRIX = r"(?:a|an|the)\s+(\d{1,6})\s*(?:×|x|\*)\s*(\d{1,6})\s+matrix"
GIVEN_RANK = rf"(?:a\s+)?rank\s*(?:of\s+|[=:]\s*)?({NUMBER})"
RANK_NULLITY_EXERCISES = (
    re.compile(rf"{SIZED_MATRIX}\s+(?:has|with)\s+{GIVEN_RANK}"
               rf"(?:[.,;]\s*|\s+)(?:{FIND}|what is|how (?:do|can) i find)\s+(?:its|the)\s+nullity", re.I),
    re.compile(rf"(?:{FIND}|what is)\s+(?:the\s+)?nullity of {SIZED_MATRIX}\s+(?:of|with|having)\s+{GIVEN_RANK}", re.I),
)
RANK_NULLITY_ANCHOR = r"rank\s*\(\s*A\s*\)\s*\+\s*nullity\s*\(\s*A\s*\)\s*=\s*n\b"
VECTOR_TASKS = ('magnitude|norm|length', 'dot product', 'angle', 'scalar projection', 'vector projection')


@dataclass(frozen=True)
class ReviewedStep(Step):
    partial: bool = False
    required_phrases: tuple[str, ...] = ()


def math_text(text):
    text = unicodedata.normalize("NFKC", text).replace("−", "-")
    text = re.sub(r"\\{1,2}mathbb\s*\{\s*R\s*\}", "R", text)
    text = re.sub(r"\\{1,2}(?:times|cdot)\b", "×", text)
    text = re.sub(r"\\{1,2}[()[\]]|\${1,2}", "", text)
    return re.sub(r"\\{2}(?=begin\{|end\{)", lambda _: "\\", text)


def matrix_shape(text):
    if match := MATRIX_TEX.fullmatch(text):
        rows = [[cell.strip() for cell in row.split('&')] for row in re.split(r"\\{2,3}", match['rows'])]
    elif re.fullmatch(rf"\[\s*{VECTOR}(?:\s*,\s*{VECTOR})*\s*\]", text):
        rows = [re.findall(SCALAR, row) for row in re.findall(VECTOR, text)]
    else:
        try:
            rows = json.loads(text)
        except (ValueError, RecursionError):
            return None
        if not isinstance(rows, list) or not all(isinstance(row, list) for row in rows):
            return None
        if any(type(cell) not in (int, float) for row in rows for cell in row):
            return None
    if rows and rows[0] and all(len(row) == len(rows[0])
                                 and all(NUMBER_CELL.fullmatch(str(cell)) for cell in row) for row in rows):
        return len(rows), len(rows[0])
    return None


def matrix_step(task, shape):
    if task == "rank":
        return ReviewedStep("Rank of a matrix", r"number of non-zero rows in the row echelon form",
                            "After using row operations to put the matrix in echelon form, how many nonzero rows "
                            "would you count?", required_phrases=(r"echelon", r"non.?zero rows"))
    if task.startswith("basis"):
        return ReviewedStep("Finding basis for null space and range space by Row reduced echelon form",
                            r"solution space of Rx\s*=\s*0 is the basis of null space",
                            "After row-reducing the system Ax = 0, how could you turn each free variable into "
                            "a basis vector by setting its parameter to 1 and the other parameters to 0?",
                            required_phrases=(r"row.reduc|echelon", r"free|parameter", r"=\s*0|homogeneous"))
    if shape[0] != shape[1]:
        return None
    if task == "eigenvalues":
        return ReviewedStep("Supplement: Eigenvalues and the characteristic equation", r"det\(A − λI\) = 0",
                            "What determinant equation do you get if you subtract λ from the diagonal entries of A, "
                            "keep the other entries the same, and set the determinant equal to zero?",
                            required_phrases=(r"diagonal", r"determinant", r"zero|=\s*0"))
    if shape[0] == 1:
        return ReviewedStep("Third order determinant", r"1 × 1 matrix then det\(A\) = a",
                            "Which entry does the first-order determinant rule tell you to read from a one-entry matrix?",
                            required_phrases=(r"entry",))
    if shape[0] == 2:
        return ReviewedStep("Third order determinant", r"det\(A\) = ad\s*−\s*bc",
                            "Which product do you get from the top-left and bottom-right entries, and which "
                            "product should you subtract from it?", required_phrases=(r"product", r"subtract|minus"))
    return ReviewedStep("Determinant in terms of minors", r"minor is the determinant",
                        "If you expand along the first row, which smaller determinant would you form by "
                        "deleting the row and column of each entry?",
                        required_phrases=(r"row", r"column", r"minor|smaller determinant"))


REVIEWED_EXERCISES = (
    (rf"(?:are|are the vectors) {VECTOR}\s+(?:and|,)\s+{VECTOR}\s+linearly (?:in)?dependent",
     ReviewedStep("Other ways to check linear independence", r"homogeneous system of equations",
                  "If you put the two vectors into the columns of a matrix A, how can you use the solutions of "
                  "Ax = 0 to test their independence?", required_phrases=(r"column", r"=\s*0|homogeneous"))),
    (rf"(?:what is|{FIND}) (?:the )?dimension of {REAL_SPACE}",
     ReviewedStep("Dimension of a vector space", r"size/cardinality of a basis",
                  "If you put a single 1 in each possible coordinate position, with zeros elsewhere, how many "
                  "standard basis vectors would you count?", required_phrases=(r"basis", r"coordinate|position"))),
    (rf"is (?:the set of vectors satisfying|the set defined by|the solution set of) "
     rf"{LINEAR_EXPRESSION}\s*=\s*[+-]?\d+\s+a subspace of {REAL_SPACE}",
     ReviewedStep("Subspaces of Vector spaces", r"is a subspace of R2 if and only if it passes through",
                  "What happens when you substitute the zero vector into the defining equation?",
                  required_phrases=(r"zero vector|origin|\(0,\s*0\)", r"equation|substitut"))),
    (rf"(?:are|are the vectors) {VECTOR}\s+(?:and|,)\s+{VECTOR}\s+orthogonal",
     ReviewedStep("Orthogonality and linear Independence", r"orthogonal if ⟨u,\s*v⟩\s*=\s*0",
                  "What sum do you get when you multiply matching coordinates and add the products for the dot "
                  "product, and how would you compare it with zero to test orthogonality?",
                  required_phrases=(r"dot product|inner product", r"coordinate|entries|components"))),
    (rf"(?:{FIND}|what is) (?:the )?(?:euclidean )?norm of (?:the vector )?{VECTOR}",
     ReviewedStep("Dot product in Euclidean space of dimension n: length and angle",
                  r"(?s)the dot product of two vectors of Rn defined as.*?ii\)\s*length",
                  "What expression do you get by squaring the coordinates, adding those squares, and taking "
                  "the square root before evaluating?", required_phrases=(r"square root|sqrt|√", r"squar|dot product"))),
    (r"(?:can|could) a (?:square )?matrix with (?:a )?(?:determinant (?:of )?zero|zero determinant) be invertible",
     ReviewedStep("Invariance under elementary row and column operations",
                  r"det\(A\)\.det\(A -1\s*\)\s*=\s*1",
                  "If the matrix had an inverse, how would a zero determinant affect the product of their "
                  "determinants, which has to equal the determinant of the identity?",
                  required_phrases=(r"determinant", r"inverse", r"identity|one|\b1\b"))),
    (rf"is (?:the (?:transformation|map) )?T\s*\(\s*x\s*,\s*y\s*\)\s*=\s*"
     rf"\(\s*{LINEAR_EXPRESSION}\s*,\s*{LINEAR_EXPRESSION}\s*\)\s+linear",
     ReviewedStep("Images of the vectors in the basis of a vector space", r"image of the zero vector of V is the zero vector of W",
                  "What does the transformation give at (0, 0), and what would a linear map have to give at that input?",
                  required_phrases=(r"\(0,\s*0\)|zero vector|origin", r"linear"))),
    (r"(?:(?:is|must) (?:every|any) real symmetric matrix|are (?:all )?real symmetric matrices)"
     r"\s+(?:be )?(?:always )?diagonali[sz]able",
     ReviewedStep("Supplement: Real symmetric matrices and orthogonal diagonalization", r"real spectral theorem",
                  "What kind of eigenvector basis does the real spectral theorem give for a symmetric matrix, "
                  "and what would the matrix look like in that basis?",
                  required_phrases=(r"spectral theorem", r"basis|eigenvector"))),
    (rf"(?:can|could) {NUMBER}\s+vectors in {REAL_SPACE}\s+be linearly independent",
     ReviewedStep("The rank-nullity theorem", RANK_NULLITY_ANCHOR,
                  "If you use the vectors as the columns of a matrix, how does the number of columns compare with "
                  "the maximum number of pivots the rows can support?",
                  required_phrases=(r"columns", r"pivots?|rank"))),
)


def reviewed_step_for(question):
    """Use a checked hint only for clearly identified textbook tasks."""
    text = ' '.join(question.split()).strip()
    normalized = math_text(text).rstrip(".?!").rstrip()
    if match := MATRIX_EXERCISE.fullmatch(normalized):
        if shape := matrix_shape(match['matrix']):
            return matrix_step(match['task'].lower(), shape)
    if match := next((found for rule in RANK_NULLITY_EXERCISES if (found := rule.fullmatch(normalized))), None):
        rows, columns = int(match[1]), int(match[2])
        concrete_rank = match[3].lower()
        rank = NUMBERS.index(concrete_rank) if concrete_rank in NUMBERS else int(concrete_rank)
        if rank > min(rows, columns):
            clue = (f"If the matrix has {rows} rows and {columns} columns, how does the given rank {rank} "
                    "compare with the maximum possible number of pivots?")
            return ReviewedStep("Rank of a matrix", r"number of non-zero rows in the row echelon form", clue,
                                required_phrases=(r"rank", r"pivot|echelon"))
        clue = f"What value for the nullity would make the equation {rank} + nullity = {columns} true?"
        return ReviewedStep("The rank-nullity theorem", RANK_NULLITY_ANCHOR, clue,
                            required_phrases=(r"nullity", rf"\b{rank}\b", rf"\b{columns}\b"))
    if match := re.fullmatch(rf"(?:{FIND}|what is) (?:the )?(?:vector )?projection of (?:the vector )?"
                             rf"({VECTOR})\s+onto (?:the vector )?({VECTOR})", normalized, re.I):
        vector, direction = [re.findall(SCALAR, item) for item in match.groups()]
        if len(vector) == len(direction) and any(float(value) for value in direction):
            return ReviewedStep("Gram-Schmidt orthonormalization", r"P_v1\(u2\) = \(⟨u2,v1⟩ / ⟨v1,v1⟩\) v1",
                                "Which dot product would go in the numerator of the projection coefficient, and "
                                "which dot product of the direction vector with itself would go beneath it?",
                                required_phrases=(r"dot product", r"numerator|divid", r"direction|denominator"))
    for pattern, hint in REVIEWED_EXERCISES:
        if re.fullmatch(pattern, normalized, re.I):
            return hint
    if re.fullmatch(r"(?:what (?:is|does)|define|explain)\s+(?:the\s+|a\s+)?(?:matrix\s+)?row[ -]echelon form(?: mean)?[.?!]?", text, re.I):
        return ReviewedStep("The row echelon form and reduced row echelon form",
                            r"any non-zero rows are always above rows with all zeros",
                            "If you mark the first nonzero entry in each nonzero row, what pattern should those marks "
                            "make as you go down the matrix, and where should any all-zero rows sit?",
                            required_phrases=(r"first non.?zero|leading|pivot", r"zero rows?|rows? of zeros"))
    if re.fullmatch(r"(?:what (?:is|does)|define|explain)\s+(?:the\s+|a\s+)?(?:reduced row[ -]echelon form|rref)(?: mean)?[.?!]?", text, re.I):
        return ReviewedStep("The row echelon form and reduced row echelon form",
                            r"leading entry in each row must be the only non-zero number in its column",
                            "For a leading entry in the matrix, what do you have to check above and below it in "
                            "the same column to tell whether the form is reduced?",
                            required_phrases=(r"above", r"below", r"column"))
    if re.fullmatch(r"when finding a matrix inverse by row reduction, what (?:should|do) i "
                    r"(?:write|put) next to (?:the original matrix|[aA]) before (?:applying any row operations|row reduction)[.?!]?", text, re.I):
        return ReviewedStep("Supplement: Inverse by row reduction", r"\[A \| I\]",
                            "Which same-size matrix could you put beside A so the right-hand block records the "
                            "row operations you use to reduce the left block to the identity?",
                            required_phrases=(r"row operations", r"identity"))
    lines = [line.strip() for line in question.splitlines() if line.strip()]
    numbered = [match[1] for line in lines if (match := re.fullmatch(r"[1-5]\.\s+(.+)", line))]
    if (len(numbered) == len(VECTOR_TASKS) and re.search(r"\beuclidean (?:space|norm)\b", text, re.I)
            and re.search(r"\bvector\s+u\b", numbered[0], re.I)
            and all(re.search(rf"\b(?:{concept})\b", part, re.I) for concept, part in zip(VECTOR_TASKS, numbered, strict=True))):
        return ReviewedStep("Dot product in Euclidean space of dimension n: length and angle",
                            r"(?s)the dot product of two vectors of Rn defined as.*?ii\)\s*length",
                            "What expression gives the norm of u if you take the square root of the dot product of u "
                            "with itself and leave the arithmetic unevaluated?", partial=True,
                            required_phrases=(r"square root|sqrt|√", r"dot product|dot u|[·⋅]"))
    return None


def step_for(question):
    text = question.casefold()
    if re.search(r"\b(?:rank|nullity)\b", text) and "nullity" in text:
        ranks, columns = set(RANK.findall(text)), set(COLUMNS.findall(text))
        if len(ranks) == len(columns) == 1:
            def numeral(values):
                value = next(iter(values))
                return str(NUMBERS.index(value)) if value in NUMBERS else value

            rank, count = numeral(ranks), numeral(columns)
            return Step("The rank-nullity theorem", RANK_NULLITY_ANCHOR,
                        f"What equation do you get when you substitute the known rank {rank} and column count {count} "
                        "into rank + nullity = n?")
    if (re.search(r"\bpivot\b", text) and re.search(r"\b(?:below|lower|clear|cancel|eliminate|zero(?:ing)?)\b", text)
            and not re.search(r"\b(?:above|upper)\b", text)):
        return Step("Row Reduction: (Reduced) Row echelon form", r"illustrates how to clear the entry below a pivot",
                    "After locating the lower entry in the pivot column, what multiple of the pivot entry "
                    "would you subtract from that lower entry to cancel it?")
    if (re.search(r"\b(?:multiply|multiplying|multiplication|product)\b", text)
            and re.search(r"\bmatri(?:x|ces)\b", text)
            and re.search(r"\b(?:entry|entries|element)\b", text)):
        return Step("Multiplication of matrices", r"the \(i,\s*j\)-th entry of AB is defined",
                    "Which products of matching entries from the selected row and column would you add together "
                    "before evaluating the result?")
    if (text.count("=") >= 2 and re.search(r"\b(?:check|verify|confirm)\b", text)
            and re.search(r"\b(?:pair|solution|values|answer)\b", text)):
        return Step("Solution of a system of linear equations", r"satisfies both equations simultaneously",
                    "After substituting your proposed values into the left side of each original equation, what "
                    "would you compare those results with to check the pair?")
    if (re.search(r"\blinear(?:ly)? (?:independen[ct]e?|dependen[ct]e?)\b", text)
            and (re.search(r"\bvectors?\b", text) or len(COORDINATES.findall(text)) >= 2)):
        return Step("Other ways to check linear independence", r"homogeneous system of equations",
                    "If you place the given vectors in separate columns, what homogeneous system could you set up "
                    "to test whether the coefficients in their zero combination must all be zero?")
    if re.search(r"\bdeterminant\b", text) and re.search(r"\bzero(?:s|es)?\b", text) and re.search(r"\b(?:row|column)\b", text):
        return Step("Determinant in terms of minors", r"expanding with respect to that row or column",
                    "When comparing cofactor expansions along different rows or columns, how many terms would "
                    "you still have to evaluate after crossing out the ones with a zero entry?")
    if (re.search(r"\b(?:kernel|null\s*space)\b", text) and re.search(r"\b(?:equation|system)\b", text)
            and re.search(r"\b(?:matrix\b|basis\b|a\s*=)", text)):
        return Step("Finding basis for null space and range space by Row reduced echelon form", r"Rx\s*=\s*0",
                    "How many entries should the unknown column vector have based on the columns of A, "
                    "and which right-hand side does the kernel definition tell you to use with the matrix–vector product?")
    if re.search(r"\b(?:in|to) the span of\b", text):
        return Step("Spanning sets", r"the set of all finite linear combinations of the elements of the set",
                    "What equation do you get when you match just the first coordinate of the weighted sum "
                    "of the given vectors to the first coordinate of the target vector?")
    if re.search(r"\bgram[-\s–]schmidt\b", text) and re.search(r"\b(?:next|second)\b", text):
        return Step("Gram-Schmidt orthonormalization", r"removes the projection of the next vector",
                    "Which two dot products would you leave unevaluated in the projection coefficient "
                    "for the original second vector along the first orthogonal vector?")
    return None

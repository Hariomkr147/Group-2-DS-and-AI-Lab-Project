"""Check exact numeric equalities in the math shown to the learner."""
import ast
import operator
import re
from fractions import Fraction
from itertools import pairwise


MATH = re.compile(r"(?<!\\)(?:\$\$(.*?)\$\$|\$([^$\n]+)\$)", re.DOTALL)
FRACTION = re.compile(r"\\(?:[dt])?frac\s*\{([^{}]+)\}\s*\{([^{}]+)\}")
PERCENT = re.compile(r"(?<![\w.])([0-9]+(?:\.[0-9]*)?|\.[0-9]+)\s*%")
ALIGN_ENVIRONMENT = re.compile(r"\\(?:begin|end)\{(?:aligned|align\*?|gathered)\}")
EXPRESSION = re.compile(r"[0-9.()+*/\- ]+")
PLAIN_EQUATION = re.compile(r"[0-9.()+*/^%−×⋅÷=\- \t]{3,}")
ISO_DATE = re.compile(r"\b[0-9]{4}-[0-9]{2}-[0-9]{2}\b")
BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
SYMBOLS = str.maketrans({"−": "-", "×": "*", "⋅": "*", "÷": "/", "^": "**", "{": "(", "}": ")", "&": ""})


def evaluate(node, text):
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        value = Fraction(ast.get_source_segment(text, node))
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        operand = evaluate(node.operand, text)
        value = -operand if isinstance(node.op, ast.USub) else operand
    elif isinstance(node, ast.BinOp):
        left, right = evaluate(node.left, text), evaluate(node.right, text)
        if operation := BINARY.get(type(node.op)):
            value = operation(left, right)
        elif isinstance(node.op, ast.Pow) and right.denominator == 1 and abs(right) <= 8 and (left or right):
            value = left ** int(right)
        else:
            raise ValueError("Unsupported operation")
    else:
        raise ValueError("Unsupported expression")
    if max(value.numerator.bit_length(), value.denominator.bit_length()) > 256:
        raise ValueError("Arithmetic exceeds checkable range")
    return value


def numeric_expression(raw):
    if len(raw) > 160:
        return None
    text = re.sub(r"\\(?:left|right|,|;|!|quad\b|qquad\b)", "", raw)
    text = text.replace(r"\times", "*").replace(r"\cdot", "*").replace(r"\div", "/").replace(r"\%", "%")
    while True:
        text, expansions = FRACTION.subn(r"((\1)/(\2))", text)
        if not expansions:
            break
    text = PERCENT.sub(r"(\1/100)", text)
    text = " ".join(text.translate(SYMBOLS).split())
    if len(text) > 256 or not EXPRESSION.fullmatch(text):
        return None
    try:
        return evaluate(ast.parse(text, mode="eval").body, text)
    except (SyntaxError, ValueError):
        return None


def equations(text):
    for span in MATH.finditer(text):
        equation = ALIGN_ENVIRONMENT.sub("", span.group(1) or span.group(2) or "")
        yield from (row for row in re.split(r"\\\\|\\approx\b|≈", equation) if "=" in row)
    prose = MATH.sub(" ", text)
    for span in PLAIN_EQUATION.finditer(prose):
        # Adjacent letters can make a number a suffix of a variable or part of a unit.
        if (span.start() and prose[span.start() - 1].isalnum() and span[0][0].isdigit()) or (
            span.end() < len(prose) and prose[span.end()].isalnum() and span[0][-1].isdigit()
        ):
            continue
        row = span[0].strip().rstrip(".")
        if "=" in row and not ISO_DATE.search(row):
            yield row


def arithmetic_issue(paragraphs):
    for number, text in enumerate(paragraphs, 1):
        for row in equations(text):
            try:
                values = [numeric_expression(side) for side in row.split("=")]
            except ZeroDivisionError:
                return f"An equality in paragraph {number} divides by zero. Recheck the calculation."
            for left, right in pairwise(values):
                if left is not None and right is not None and left != right:
                    return (f"An exact equality in paragraph {number} gives {left} on the left and {right} on the right. "
                            r"Recheck the arithmetic and use \approx for a rounded result.")
    return None

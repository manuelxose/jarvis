"""Exact arithmetic for spoken questions, so no model ever has to compute a number.

``parse_arithmetic`` turns "¿cuánto es el 15 por ciento de 240?" into ``(15/100)*240``
and returns None for anything that is not purely arithmetic, which keeps commands
such as "pon el volumen al 50" away from this tool. Evaluation walks the AST with
exact fractions: no ``eval``, no names, bounded exponents.
"""

from __future__ import annotations

import ast
import re
import unicodedata
from fractions import Fraction
from typing import Any, Mapping, Optional

from jarvis.core.turn import TurnContext

from .gateway import Risk, Tool

_NUM = r"\d+(?:\.\d+)?"
# Order matters: percentages and roots before the bare "por" and "de" they contain.
_REWRITES: tuple[tuple[str, str], ...] = (
    (r"\bpor favor\b", " "),
    (rf"({_NUM})\s*(?:%|por\s*ciento|percent)\s+(?:de|del|of)\s+", r"(\1/100)*"),
    (rf"({_NUM})\s*(?:%|por\s*ciento|percent)", r"(\1/100)"),
    (rf"\braiz\s+cuadrada\s+de\s+({_NUM})", r"(\1)**(1/2)"),
    (r"\bal\s+cuadrado\b", "**2"),
    (r"\bal\s+cubo\b", "**3"),
    (r"\belevado\s+a\b", "**"),
    (r"\b(?:mas|plus)\b", "+"),
    (r"\b(?:menos|minus)\b", "-"),
    (r"\b(?:multiplicado\s+por|por|times)\b|[x×]", "*"),
    (r"\b(?:dividido\s+(?:entre|por)|entre)\b|÷", "/"),
)
_FILLER = re.compile(
    r"\b(?:jarvis|oye|dime|cuanto|cuantos|es|son|da|sale|calcula|calculame|resultado|what|is|"
    r"el|la|los|las|de|del|y|a|ver|senor|exactamente)\b"
)
_EXPRESSION = re.compile(r"^[\d.\s+\-*/()]+$")
_MAX_EXPONENT = 64


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def parse_arithmetic(text: str) -> Optional[str]:
    """The arithmetic expression in *text*, or None when the utterance is anything else."""
    folded = _fold(text)
    if not re.search(r"\d", folded):
        return None
    folded = re.sub(r"(\d),(\d)", r"\1.\2", folded)  # Spanish decimal comma
    folded = re.sub(r"[¿?¡!=:]", " ", folded)
    for pattern, replacement in _REWRITES:
        folded = re.sub(pattern, replacement, folded)
    expression = re.sub(r"\s+", " ", _FILLER.sub(" ", folded)).strip()
    if not _EXPRESSION.fullmatch(expression) or not re.search(r"[+\-*/]", expression):
        return None
    try:
        _evaluate(ast.parse(expression, mode="eval").body)
    except (SyntaxError, ValueError, ZeroDivisionError, OverflowError):
        return expression if "/" in expression else None  # a division by zero is still arithmetic
    return expression


def _evaluate(node: ast.AST) -> Fraction | float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return Fraction(str(node.value))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        value = _evaluate(node.operand)
        return -value if isinstance(node.op, ast.USub) else value
    if isinstance(node, ast.BinOp):
        left, right = _evaluate(node.left), _evaluate(node.right)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        if isinstance(node.op, ast.Pow):
            if abs(right) > _MAX_EXPONENT:
                raise ValueError("exponent too large")
            if isinstance(right, Fraction) and right.denominator == 1:
                return left ** int(right)
            if left < 0:
                raise ValueError("root of a negative number")
            return float(left) ** float(right)
    raise ValueError("not arithmetic")


def evaluate(expression: str) -> Fraction | float:
    return _evaluate(ast.parse(expression, mode="eval").body)


def spoken_number(value: Fraction | float) -> str:
    """36 -> "36", 2.5 -> "2,5" (Spanish decimal comma, at most four decimals)."""
    if isinstance(value, Fraction) and value.denominator == 1:
        return str(value.numerator)
    text = f"{float(value):.4f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")


class CalculatorTool(Tool):
    """Answer an arithmetic question exactly."""

    name = "calculate"
    description = "Exact arithmetic: percentages, + - × ÷, powers and square roots."
    risk = Risk.READ_ONLY
    input_schema: Mapping[str, Any] = {"expression": "spoken arithmetic question"}

    async def execute(self, arguments: Mapping[str, Any], context: TurnContext) -> Any:
        expression = parse_arithmetic(str(arguments.get("expression", "")))
        if expression is None:
            return "No he reconocido una operación aritmética, señor."
        try:
            value = evaluate(expression)
        except ZeroDivisionError:
            return "Dividir entre cero sigue sin estar permitido, señor."
        except (ValueError, OverflowError):
            return "Esa operación se sale de lo que calculo con exactitud, señor."
        return f"El resultado es {spoken_number(value)}."

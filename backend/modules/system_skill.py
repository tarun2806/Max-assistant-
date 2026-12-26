import ast
import datetime
import operator
from typing import List, Dict, Any
from .base import Skill

_ALLOWED_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_ALLOWED_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}
_MAX_EXPR_LEN = 128
_MAX_EXPONENT = 100


def safe_eval_arithmetic(expr: str):
    """Strictly bounded AST-based arithmetic evaluator (no eval, calls, attrs, or imports)."""
    if not isinstance(expr, str):
        raise ValueError("Expression must be a string.")
    cleaned = expr.strip()
    if not cleaned or len(cleaned) > _MAX_EXPR_LEN:
        raise ValueError("Expression is empty or exceeds maximum allowed length.")
    tree = ast.parse(cleaned, mode="eval")

    def _eval(node):
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return node.value
        if isinstance(node, ast.UnaryOp) and type(node.op) in _ALLOWED_UNARY_OPS:
            return _ALLOWED_UNARY_OPS[type(node.op)](_eval(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_BIN_OPS:
            left = _eval(node.left)
            right = _eval(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > _MAX_EXPONENT:
                raise ValueError("Exponent exceeds safe limit.")
            return _ALLOWED_BIN_OPS[type(node.op)](left, right)
        raise ValueError("Unsupported syntax in arithmetic expression.")

    return _eval(tree)

class SystemSkill(Skill):
    @property
    def skill_name(self) -> str:
        return "system"

    @property
    def description(self) -> str:
        return "Handles time, date, and basic calculations."

    @property
    def intents(self) -> List[str]:
        return ["get_time", "get_date", "calculate", "set_user_name", "purge_all"]

    @property
    def entities(self) -> List[str]:
        return ["expression"]

    async def handle(self, intent: str, entities: Dict[str, Any], context: Dict[str, Any]) -> str:
        if intent == "get_time":
            return f"The current time is {datetime.datetime.now().strftime('%I:%M %p')}."
        elif intent == "get_date":
            return f"Today is {datetime.datetime.now().strftime('%A, %B %d, %Y')}."
        elif intent == "calculate":
            expr = entities.get("expression")
            try:
                result = safe_eval_arithmetic(expr)
                return f"The result is {result}."
            except Exception:
                return "I couldn't calculate that. Please provide a valid expression."
        elif intent == "set_user_name":
            name = entities.get("name", "User")
            return f"Understood. I'll refer to you as {name.title()} from now on."
        elif intent == "purge_all":
            memory = context.get("memory_manager")
            if memory:
                memory.purge_all()
                return "Neural context purged. I have been reset to core defaults."
            return "Memory system access denied."
        return "System skill intent not recognized."

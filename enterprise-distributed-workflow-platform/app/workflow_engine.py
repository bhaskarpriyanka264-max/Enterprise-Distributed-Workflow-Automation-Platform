from __future__ import annotations

import math
import re
import time
from collections.abc import Callable
from typing import Any

SUPPORTED_ACTIONS = {"set", "log", "math", "delay", "assert"}
_TEMPLATE_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_.-]*)\s*\}\}")


class WorkflowValidationError(ValueError):
    pass


class WorkflowStepError(RuntimeError):
    pass


def validate_steps(steps: Any) -> list[dict[str, Any]]:
    if not isinstance(steps, list) or not 1 <= len(steps) <= 50:
        raise WorkflowValidationError("A workflow must contain between 1 and 50 steps.")
    cleaned: list[dict[str, Any]] = []
    for index, step in enumerate(steps, start=1):
        if not isinstance(step, dict):
            raise WorkflowValidationError(f"Step {index} must be a JSON object.")
        action = step.get("action")
        if not isinstance(action, str) or action not in SUPPORTED_ACTIONS:
            raise WorkflowValidationError(
                f"Step {index}: unsupported action '{action}'. Allowed: {', '.join(sorted(SUPPORTED_ACTIONS))}."
            )
        if action == "set":
            if not isinstance(step.get("key"), str) or not step["key"].strip():
                raise WorkflowValidationError(f"Step {index}: 'set' requires a non-empty key.")
            if "value" not in step:
                raise WorkflowValidationError(f"Step {index}: 'set' requires a value.")
        elif action == "log":
            if not isinstance(step.get("message"), str) or not step["message"].strip():
                raise WorkflowValidationError(f"Step {index}: 'log' requires a message.")
        elif action == "math":
            if not isinstance(step.get("key"), str) or not step["key"].strip():
                raise WorkflowValidationError(f"Step {index}: 'math' requires an output key.")
            if step.get("operation") not in {"add", "subtract", "multiply", "divide"}:
                raise WorkflowValidationError(f"Step {index}: math operation must be add, subtract, multiply, or divide.")
            if "left" not in step or "right" not in step:
                raise WorkflowValidationError(f"Step {index}: 'math' requires left and right operands.")
        elif action == "delay":
            seconds = step.get("seconds")
            if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or not 0 <= seconds <= 30:
                raise WorkflowValidationError(f"Step {index}: delay must be between 0 and 30 seconds.")
        elif action == "assert":
            if not isinstance(step.get("key"), str) or not step["key"].strip() or "equals" not in step:
                raise WorkflowValidationError(f"Step {index}: 'assert' requires key and equals.")
        cleaned.append(dict(step))
    return cleaned


def _resolve(value: Any, context: dict[str, Any]) -> Any:
    if not isinstance(value, str):
        return value
    match = _TEMPLATE_RE.fullmatch(value.strip())
    if match:
        return context.get(match.group(1))
    return _TEMPLATE_RE.sub(lambda m: str(context.get(m.group(1), "")), value)


def _safe_number(value: Any, label: str) -> float:
    if isinstance(value, bool):
        raise WorkflowStepError(f"{label} must be numeric.")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise WorkflowStepError(f"{label} must be numeric; received {value!r}.") from exc
    if not math.isfinite(number):
        raise WorkflowStepError(f"{label} must be a finite number.")
    return number


def execute_steps(
    steps: list[dict[str, Any]],
    initial_context: dict[str, Any] | None = None,
    on_step: Callable[[int, str, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Execute the deterministic workflow DSL and return its final context."""
    checked_steps = validate_steps(steps)
    context: dict[str, Any] = dict(initial_context or {})
    for index, step in enumerate(checked_steps, start=1):
        action = step["action"]
        try:
            if action == "set":
                context[step["key"]] = _resolve(step["value"], context)
                message = f"Set '{step['key']}'."
            elif action == "log":
                message = str(_resolve(step["message"], context))
            elif action == "math":
                left = _safe_number(_resolve(step["left"], context), "Left operand")
                right = _safe_number(_resolve(step["right"], context), "Right operand")
                operation = step["operation"]
                if operation == "add": result = left + right
                elif operation == "subtract": result = left - right
                elif operation == "multiply": result = left * right
                else:
                    if right == 0:
                        raise WorkflowStepError("Division by zero is not allowed.")
                    result = left / right
                if not math.isfinite(result):
                    raise WorkflowStepError("Math result is not finite.")
                if result.is_integer(): result = int(result)
                context[step["key"]] = result
                message = f"Calculated {step['key']} = {result}."
            elif action == "delay":
                seconds = float(step["seconds"])
                if seconds:
                    time.sleep(seconds)
                message = f"Waited {seconds:g} second(s)."
            else:  # assert
                actual = context.get(step["key"])
                expected = _resolve(step["equals"], context)
                if actual != expected:
                    detail = step.get("message") or f"Assertion failed: {step['key']} was {actual!r}, expected {expected!r}."
                    raise WorkflowStepError(str(detail))
                message = f"Assertion passed for '{step['key']}'."
            if on_step:
                on_step(index, message, dict(context))
        except Exception as exc:
            if isinstance(exc, WorkflowStepError):
                raise WorkflowStepError(f"Step {index} ({action}) failed: {exc}") from exc
            raise WorkflowStepError(f"Step {index} ({action}) failed: {exc}") from exc
    return context

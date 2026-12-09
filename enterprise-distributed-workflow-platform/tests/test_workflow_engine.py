import pytest

from app.workflow_engine import WorkflowStepError, WorkflowValidationError, execute_steps, validate_steps


def test_validate_accepts_supported_workflow():
    steps = [
        {"action": "set", "key": "quantity", "value": 3},
        {"action": "math", "key": "total", "operation": "multiply", "left": "{{quantity}}", "right": 12},
        {"action": "log", "message": "Total is {{total}}"},
        {"action": "assert", "key": "total", "equals": 36},
    ]
    assert validate_steps(steps) == steps


def test_rejects_unknown_action():
    with pytest.raises(WorkflowValidationError, match="unsupported action"):
        validate_steps([{"action": "run_shell", "command": "echo unsafe"}])
    with pytest.raises(WorkflowValidationError, match="unsupported action"):
        validate_steps([{"action": ["not", "a", "string"]}])


def test_rejects_delay_over_limit():
    with pytest.raises(WorkflowValidationError, match="between 0 and 30"):
        validate_steps([{"action": "delay", "seconds": 31}])


def test_rejects_empty_or_oversized_workflow():
    with pytest.raises(WorkflowValidationError):
        validate_steps([])
    with pytest.raises(WorkflowValidationError):
        validate_steps([{"action": "log", "message": "x"}] * 51)


def test_executes_steps_and_returns_context():
    seen = []
    steps = [
        {"action": "set", "key": "unit_price", "value": 18},
        {"action": "set", "key": "quantity", "value": 5},
        {"action": "math", "key": "subtotal", "operation": "multiply", "left": "{{unit_price}}", "right": "{{quantity}}"},
        {"action": "log", "message": "Subtotal: {{subtotal}}"},
        {"action": "assert", "key": "subtotal", "equals": 90},
    ]
    result = execute_steps(steps, on_step=lambda index, message, context: seen.append((index, message, context)))
    assert result == {"unit_price": 18, "quantity": 5, "subtotal": 90}
    assert len(seen) == 5
    assert seen[3][1] == "Subtotal: 90"


def test_division_by_zero_fails_with_step_number():
    steps = [{"action": "math", "key": "value", "operation": "divide", "left": 10, "right": 0}]
    with pytest.raises(WorkflowStepError, match=r"Step 1 \(math\) failed: Division by zero"):
        execute_steps(steps)


def test_failed_assertion_stops_workflow():
    steps = [
        {"action": "set", "key": "state", "value": "pending"},
        {"action": "assert", "key": "state", "equals": "approved"},
        {"action": "log", "message": "Should not run"},
    ]
    with pytest.raises(WorkflowStepError, match="Assertion failed"):
        execute_steps(steps)

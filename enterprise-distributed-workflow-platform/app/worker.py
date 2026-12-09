from __future__ import annotations

import logging
import os
import socket
import time
from datetime import datetime, timezone
from typing import Any

try:
    from redis.exceptions import ResponseError
except ImportError:  # Keep the pure execution function importable in local unit tests.
    class ResponseError(Exception):
        pass

from sqlalchemy import select

from app.config import settings
from app.database import SessionLocal, init_db
from app.events import record_event
from app.models import Execution, Workflow, utc_now
from app.queue import get_redis
from app.workflow_engine import execute_steps

logging.basicConfig(level=getattr(logging, settings.log_level, logging.INFO), format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("workflow-platform.worker")
CONSUMER_NAME = f"{socket.gethostname()}-{os.getpid()}"


def ensure_group(client: Any) -> None:
    try:
        client.xgroup_create(settings.execution_stream, settings.execution_group, id="0", mkstream=True)
    except ResponseError as exc:
        if "BUSYGROUP" not in str(exc):
            raise


def _append_log(execution_id: int, message: str, level: str = "info", step: int | None = None, context: dict[str, Any] | None = None) -> None:
    with SessionLocal() as db:
        execution = db.get(Execution, execution_id)
        if not execution:
            return
        logs = list(execution.logs or [])
        entry: dict[str, Any] = {"at": utc_now().isoformat(), "level": level, "message": message}
        if step is not None:
            entry["step"] = step
        logs.append(entry)
        execution.logs = logs
        if step is not None:
            execution.completed_steps = step
        if context is not None:
            execution.result = context
        db.commit()


def process_execution(execution_id: int, trigger_type: str = "manual") -> None:
    with SessionLocal() as db:
        execution = db.get(Execution, execution_id)
        if not execution:
            logger.warning("Execution %s no longer exists; acknowledging message", execution_id)
            return
        if execution.status in {"succeeded", "failed"}:
            return
        workflow = db.get(Workflow, execution.workflow_id) if execution.workflow_id else None
        if not workflow:
            execution.status = "failed"
            execution.error_message = "Workflow definition no longer exists."
            execution.finished_at = utc_now()
            db.commit()
            record_event(db, "execution.failed", f"Execution #{execution.id} failed: workflow not found.", {"execution_id": execution.id})
            db.commit()
            return
        steps = list(workflow.steps)
        retries_allowed = workflow.max_retries
        execution.status = "running"
        execution.trigger_type = trigger_type or execution.trigger_type
        execution.attempts += 1
        if execution.started_at is None:
            execution.started_at = utc_now()
        execution.error_message = None
        execution.total_steps = len(steps)
        attempt_number = execution.attempts
        record_event(db, "execution.started", f"Execution #{execution.id} started (attempt {attempt_number}).", {"execution_id": execution.id, "workflow_id": workflow.id})
        db.commit()
        initial_context = dict(execution.input_data or {})

    _append_log(execution_id, f"Execution started (attempt {attempt_number}).")

    def on_step(index: int, message: str, context: dict[str, Any]) -> None:
        _append_log(execution_id, message, step=index, context=context)

    try:
        result = execute_steps(steps, initial_context, on_step=on_step)
        with SessionLocal() as db:
            execution = db.get(Execution, execution_id)
            if execution:
                execution.status = "succeeded"
                execution.result = result
                execution.completed_steps = execution.total_steps
                execution.finished_at = utc_now()
                execution.error_message = None
                logs = list(execution.logs or [])
                logs.append({"at": utc_now().isoformat(), "level": "success", "message": "Workflow completed successfully."})
                execution.logs = logs
                record_event(db, "execution.succeeded", f"Execution #{execution.id} completed successfully.", {"execution_id": execution.id, "workflow_id": execution.workflow_id})
                db.commit()
        logger.info("Execution %s succeeded", execution_id)
    except Exception as exc:
        error = str(exc)[:2000]
        with SessionLocal() as db:
            execution = db.get(Execution, execution_id)
            if not execution:
                return
            logs = list(execution.logs or [])
            logs.append({"at": utc_now().isoformat(), "level": "error", "message": error})
            execution.logs = logs
            execution.error_message = error
            if execution.attempts <= retries_allowed:
                execution.status = "queued"
                record_event(db, "execution.retrying", f"Execution #{execution.id} will retry ({execution.attempts}/{retries_allowed}).", {"execution_id": execution.id})
                retry = True
            else:
                execution.status = "failed"
                execution.finished_at = utc_now()
                record_event(db, "execution.failed", f"Execution #{execution.id} failed: {error}", {"execution_id": execution.id})
                retry = False
            db.commit()
        if retry:
            delay = min(2 ** max(attempt_number - 1, 0), 10)
            logger.warning("Execution %s failed; retrying in %ss: %s", execution_id, delay, error)
            time.sleep(delay)
            get_redis().xadd(
                settings.execution_stream,
                {"execution_id": str(execution_id), "trigger_type": trigger_type},
                maxlen=100_000,
                approximate=True,
            )
        else:
            logger.exception("Execution %s failed permanently", execution_id)


def run() -> None:
    init_db()
    client = get_redis()
    ensure_group(client)
    logger.info("Worker %s listening on stream %s", CONSUMER_NAME, settings.execution_stream)
    while True:
        try:
            client.set("workflow:heartbeat:worker", CONSUMER_NAME, ex=30)
            # Recover work left pending by a worker that exited unexpectedly.
            try:
                reclaimed = client.xautoclaim(
                    settings.execution_stream, settings.execution_group, CONSUMER_NAME,
                    # A workflow can contain up to 50 bounded 30-second delay steps.
                    # Use a lease longer than the documented maximum happy-path runtime.
                    min_idle_time=1_800_000, start_id="0-0", count=1,
                )
                messages = reclaimed[1] if reclaimed and len(reclaimed) > 1 else []
            except (ResponseError, AttributeError):
                messages = []
            if not messages:
                result = client.xreadgroup(
                    settings.execution_group, CONSUMER_NAME,
                    {settings.execution_stream: ">"}, count=1, block=5000,
                )
                messages = result[0][1] if result else []
            for message_id, fields in messages:
                try:
                    execution_id = int(fields.get("execution_id", "0"))
                    process_execution(execution_id, fields.get("trigger_type", "manual"))
                except Exception:
                    logger.exception("Unexpected error processing queue message %s", message_id)
                finally:
                    client.xack(settings.execution_stream, settings.execution_group, message_id)
        except Exception:
            logger.exception("Worker loop encountered an error; reconnecting")
            time.sleep(3)


if __name__ == "__main__":
    run()

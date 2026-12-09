from __future__ import annotations

import logging
import os
import socket
import time
from datetime import timedelta

from sqlalchemy import select

from app.config import settings
from app.database import SessionLocal, init_db
from app.events import record_event
from app.models import Execution, Workflow, utc_now
from app.queue import enqueue_execution, get_redis

logging.basicConfig(level=getattr(logging, settings.log_level, logging.INFO), format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("workflow-platform.scheduler")
SCHEDULER_ID = f"{socket.gethostname()}-{os.getpid()}"


def dispatch_due_workflows() -> int:
    due_ids: list[int] = []
    now = utc_now()
    with SessionLocal() as db:
        # PostgreSQL row locks prevent two scheduler replicas from dispatching the same occurrence.
        due = db.scalars(
            select(Workflow)
            .where(Workflow.enabled.is_(True), Workflow.interval_seconds.is_not(None), Workflow.next_run_at <= now)
            .order_by(Workflow.next_run_at.asc())
            .limit(50)
            .with_for_update(skip_locked=True)
        ).all()
        for workflow in due:
            execution = Execution(
                workflow_id=workflow.id, workflow_name=workflow.name, status="queued",
                trigger_type="schedule", input_data={}, logs=[], total_steps=len(workflow.steps),
            )
            db.add(execution)
            db.flush()
            due_ids.append(execution.id)
            # Advance from the current time to avoid a burst of catch-up executions after downtime.
            workflow.next_run_at = now + timedelta(seconds=workflow.interval_seconds or 60)
            record_event(db, "execution.scheduled", f"Scheduled execution #{execution.id} queued for '{workflow.name}'.",
                         {"execution_id": execution.id, "workflow_id": workflow.id})
        db.commit()

    for execution_id in due_ids:
        try:
            enqueue_execution(execution_id, "schedule")
        except Exception as exc:
            logger.exception("Failed to enqueue scheduled execution %s", execution_id)
            with SessionLocal() as db:
                execution = db.get(Execution, execution_id)
                if execution:
                    execution.status = "failed"
                    execution.error_message = f"Scheduler could not publish to Redis: {exc}"[:2000]
                    execution.finished_at = utc_now()
                    record_event(db, "execution.enqueue_failed", f"Scheduled execution #{execution_id} could not be queued.",
                                 {"execution_id": execution_id})
                    db.commit()
    return len(due_ids)


def run() -> None:
    init_db()
    redis = get_redis()
    logger.info("Scheduler %s started", SCHEDULER_ID)
    while True:
        try:
            redis.set("workflow:heartbeat:scheduler", SCHEDULER_ID, ex=30)
            dispatched = dispatch_due_workflows()
            if dispatched:
                logger.info("Dispatched %s scheduled execution(s)", dispatched)
            time.sleep(5)
        except Exception:
            logger.exception("Scheduler loop failed; retrying")
            time.sleep(5)


if __name__ == "__main__":
    run()

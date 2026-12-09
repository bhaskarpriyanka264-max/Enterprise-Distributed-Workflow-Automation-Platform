from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import create_access_token, get_current_user, seed_admin, verify_password
from app.config import settings
from app.database import SessionLocal, engine, get_db, init_db
from app.events import record_event
from app.models import Event, Execution, User, Workflow, utc_now
from app.queue import enqueue_execution, get_redis
from app.workflow_engine import WorkflowValidationError, validate_steps

logging.basicConfig(level=getattr(logging, settings.log_level, logging.INFO), format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("workflow-platform.api")


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)


class WorkflowPayload(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    description: str = Field(default="", max_length=2000)
    enabled: bool = True
    interval_seconds: int | None = Field(default=None, ge=60, le=604800)
    max_retries: int = Field(default=1, ge=0, le=5)
    steps: list[dict[str, Any]]

    @field_validator("name")
    @classmethod
    def check_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Workflow name must contain at least 2 non-space characters.")
        return cleaned

    @field_validator("steps")
    @classmethod
    def check_steps(cls, value: list[dict[str, Any]]) -> list[dict[str, Any]]:
        try:
            return validate_steps(value)
        except WorkflowValidationError as exc:
            raise ValueError(str(exc)) from exc


class RunRequest(BaseModel):
    input_data: dict[str, Any] = Field(default_factory=dict)


def _serialize_workflow(workflow: Workflow) -> dict[str, Any]:
    return {
        "id": workflow.id, "name": workflow.name, "description": workflow.description,
        "enabled": workflow.enabled, "interval_seconds": workflow.interval_seconds,
        "next_run_at": workflow.next_run_at.isoformat() if workflow.next_run_at else None,
        "max_retries": workflow.max_retries, "steps": workflow.steps,
        "created_at": workflow.created_at.isoformat(), "updated_at": workflow.updated_at.isoformat(),
    }


def _serialize_execution(execution: Execution, include_details: bool = False) -> dict[str, Any]:
    data = {
        "id": execution.id, "workflow_id": execution.workflow_id, "workflow_name": execution.workflow_name,
        "status": execution.status, "trigger_type": execution.trigger_type,
        "total_steps": execution.total_steps, "completed_steps": execution.completed_steps,
        "attempts": execution.attempts, "error_message": execution.error_message,
        "started_at": execution.started_at.isoformat() if execution.started_at else None,
        "finished_at": execution.finished_at.isoformat() if execution.finished_at else None,
        "created_at": execution.created_at.isoformat(),
    }
    if include_details:
        data.update({"input_data": execution.input_data, "result": execution.result, "logs": execution.logs})
    return data


def _seed_demo_data(db: Session) -> None:
    if db.query(Workflow).count() > 0:
        return
    admin = db.query(User).filter(User.username == settings.admin_username).first()
    samples = [
        Workflow(
            name="Order Intake Quality Check",
            description="Validate an incoming order payload, calculate its gross value, and write an audit-friendly result.",
            enabled=True, interval_seconds=None, max_retries=2,
            steps=[
                {"action": "set", "key": "unit_price", "value": 49.5},
                {"action": "set", "key": "quantity", "value": 4},
                {"action": "math", "key": "gross_total", "operation": "multiply", "left": "{{unit_price}}", "right": "{{quantity}}"},
                {"action": "assert", "key": "gross_total", "equals": 198},
                {"action": "log", "message": "Order validation completed. Gross total: {{gross_total}}"},
            ], created_by=admin.id if admin else None,
        ),
        Workflow(
            name="Daily Operations Snapshot",
            description="A scheduled example that records a small operational snapshot once per hour.",
            enabled=True, interval_seconds=3600, next_run_at=utc_now() + timedelta(hours=1), max_retries=1,
            steps=[
                {"action": "set", "key": "service", "value": "workflow-platform"},
                {"action": "set", "key": "health", "value": "nominal"},
                {"action": "log", "message": "Operations snapshot recorded for {{service}}: {{health}}."},
            ], created_by=admin.id if admin else None,
        ),
    ]
    db.add_all(samples)
    db.commit()


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    with SessionLocal() as db:
        seed_admin(db)
        _seed_demo_data(db)
    yield


app = FastAPI(
    title="Enterprise Workflow Automation Platform",
    version="1.0.0",
    description="Event-driven workflow automation with a distributed worker pool and scheduler.",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:8000", "http://127.0.0.1:8000"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.get("/health", tags=["system"])
def health() -> dict[str, Any]:
    try:
        with engine.connect() as connection:
            connection.exec_driver_sql("SELECT 1")
        redis_ok = bool(get_redis().ping())
        return {"status": "ok", "database": "ok", "redis": "ok" if redis_ok else "degraded"}
    except Exception as exc:
        logger.warning("Health check failed: %s", exc)
        raise HTTPException(status_code=503, detail="A required dependency is unavailable") from exc


@app.post("/api/auth/login", tags=["auth"])
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    user = db.query(User).filter(User.username == payload.username).first()
    if not user or not user.is_active or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Incorrect username or password")
    return {"access_token": create_access_token(user), "token_type": "bearer", "user": {"id": user.id, "username": user.username}}


@app.get("/api/auth/me", tags=["auth"])
def me(user: User = Depends(get_current_user)) -> dict[str, Any]:
    return {"id": user.id, "username": user.username}


@app.get("/api/dashboard", tags=["dashboard"])
def dashboard(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict[str, Any]:
    total_workflows = db.scalar(select(func.count(Workflow.id))) or 0
    active_workflows = db.scalar(select(func.count(Workflow.id)).where(Workflow.enabled.is_(True))) or 0
    total_executions = db.scalar(select(func.count(Execution.id))) or 0
    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    executions_today = db.scalar(select(func.count(Execution.id)).where(Execution.created_at >= today_start)) or 0
    completed = db.scalar(select(func.count(Execution.id)).where(Execution.status == "succeeded")) or 0
    failed = db.scalar(select(func.count(Execution.id)).where(Execution.status == "failed")) or 0
    finished = completed + failed
    success_rate = round(completed / finished * 100, 1) if finished else 0.0
    try:
        client = get_redis()
        worker_online = bool(client.exists("workflow:heartbeat:worker"))
        scheduler_online = bool(client.exists("workflow:heartbeat:scheduler"))
        queue_depth = 0
        if client.exists(settings.execution_stream):
            try:
                groups = client.xinfo_groups(settings.execution_stream)
                group = next((item for item in groups if item.get("name") == settings.execution_group), None)
                if group:
                    # Redis group lag = not-yet-delivered messages; pending = delivered but not ACKed.
                    queue_depth = int(group.get("lag") or 0) + int(group.get("pending") or 0)
            except Exception:
                queue_depth = 0
    except Exception:
        worker_online = scheduler_online = False
        queue_depth = -1
    recent = db.scalars(select(Execution).order_by(Execution.created_at.desc()).limit(6)).all()
    return {
        "total_workflows": total_workflows, "active_workflows": active_workflows,
        "total_executions": total_executions, "executions_today": executions_today,
        "success_rate": success_rate, "worker_online": worker_online,
        "scheduler_online": scheduler_online, "queue_depth": queue_depth,
        "recent_executions": [_serialize_execution(item) for item in recent],
    }


@app.get("/api/workflows", tags=["workflows"])
def list_workflows(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> list[dict[str, Any]]:
    workflows = db.scalars(select(Workflow).order_by(Workflow.updated_at.desc())).all()
    return [_serialize_workflow(item) for item in workflows]


@app.post("/api/workflows", status_code=201, tags=["workflows"])
def create_workflow(payload: WorkflowPayload, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict[str, Any]:
    workflow = Workflow(
        name=payload.name.strip(), description=payload.description.strip(), enabled=payload.enabled,
        interval_seconds=payload.interval_seconds,
        next_run_at=(utc_now() + timedelta(seconds=payload.interval_seconds)) if payload.interval_seconds and payload.enabled else None,
        max_retries=payload.max_retries, steps=payload.steps, created_by=user.id,
    )
    db.add(workflow)
    record_event(db, "workflow.created", f"Workflow '{workflow.name}' was created.", {"workflow_name": workflow.name})
    db.commit()
    db.refresh(workflow)
    return _serialize_workflow(workflow)


@app.get("/api/workflows/{workflow_id}", tags=["workflows"])
def get_workflow(workflow_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict[str, Any]:
    workflow = db.get(Workflow, workflow_id)
    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return _serialize_workflow(workflow)


@app.put("/api/workflows/{workflow_id}", tags=["workflows"])
def update_workflow(workflow_id: int, payload: WorkflowPayload, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict[str, Any]:
    workflow = db.get(Workflow, workflow_id)
    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")
    workflow.name = payload.name.strip()
    workflow.description = payload.description.strip()
    workflow.enabled = payload.enabled
    workflow.interval_seconds = payload.interval_seconds
    workflow.next_run_at = (utc_now() + timedelta(seconds=payload.interval_seconds)) if payload.interval_seconds and payload.enabled else None
    workflow.max_retries = payload.max_retries
    workflow.steps = payload.steps
    record_event(db, "workflow.updated", f"Workflow '{workflow.name}' was updated.", {"workflow_id": workflow.id})
    db.commit()
    db.refresh(workflow)
    return _serialize_workflow(workflow)


@app.delete("/api/workflows/{workflow_id}", status_code=204, tags=["workflows"])
def delete_workflow(workflow_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> None:
    workflow = db.get(Workflow, workflow_id)
    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")
    name = workflow.name
    # Keep execution history while removing the workflow definition.
    db.query(Execution).filter(Execution.workflow_id == workflow_id).update({Execution.workflow_id: None})
    db.delete(workflow)
    record_event(db, "workflow.deleted", f"Workflow '{name}' was deleted.", {"workflow_id": workflow_id})
    db.commit()


@app.post("/api/workflows/{workflow_id}/run", status_code=202, tags=["executions"])
def run_workflow(workflow_id: int, payload: RunRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict[str, Any]:
    workflow = db.get(Workflow, workflow_id)
    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")
    if not workflow.enabled:
        raise HTTPException(status_code=409, detail="Enable this workflow before running it")
    execution = Execution(
        workflow_id=workflow.id, workflow_name=workflow.name, status="queued", trigger_type="manual",
        input_data=payload.input_data, total_steps=len(workflow.steps), logs=[],
    )
    db.add(execution)
    db.flush()
    record_event(db, "execution.queued", f"Execution #{execution.id} queued for '{workflow.name}'.", {"execution_id": execution.id, "workflow_id": workflow.id})
    db.commit()
    db.refresh(execution)
    try:
        enqueue_execution(execution.id, "manual")
    except Exception as exc:
        execution.status = "failed"
        execution.error_message = "Unable to publish execution to the queue. Check Redis connectivity."
        execution.finished_at = utc_now()
        db.add(execution)
        record_event(db, "execution.enqueue_failed", execution.error_message, {"execution_id": execution.id})
        db.commit()
        logger.exception("Could not enqueue execution %s", execution.id)
        raise HTTPException(status_code=503, detail=execution.error_message) from exc
    return _serialize_execution(execution)


@app.get("/api/executions", tags=["executions"])
def list_executions(
    limit: int = Query(default=50, ge=1, le=200),
    status_filter: str | None = Query(default=None, alias="status"),
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
) -> list[dict[str, Any]]:
    query = select(Execution).order_by(Execution.created_at.desc()).limit(limit)
    if status_filter:
        if status_filter not in {"queued", "running", "succeeded", "failed"}:
            raise HTTPException(status_code=422, detail="Invalid status filter")
        query = select(Execution).where(Execution.status == status_filter).order_by(Execution.created_at.desc()).limit(limit)
    return [_serialize_execution(item) for item in db.scalars(query).all()]


@app.get("/api/executions/{execution_id}", tags=["executions"])
def get_execution(execution_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict[str, Any]:
    execution = db.get(Execution, execution_id)
    if not execution:
        raise HTTPException(status_code=404, detail="Execution not found")
    return _serialize_execution(execution, include_details=True)


@app.get("/api/events", tags=["activity"])
def list_events(limit: int = Query(default=40, ge=1, le=200), db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> list[dict[str, Any]]:
    events = db.scalars(select(Event).order_by(Event.created_at.desc()).limit(limit)).all()
    return [{"id": item.id, "event_type": item.event_type, "message": item.message,
             "metadata": item.metadata_json, "created_at": item.created_at.isoformat()} for item in events]


STATIC_DIR = Path(__file__).parent / "static"
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="web-ui")

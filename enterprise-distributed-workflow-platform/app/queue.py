from __future__ import annotations

try:
    from redis import Redis
except ImportError:  # Allows unit/API tests to run without Redis installed locally.
    Redis = None  # type: ignore[assignment,misc]

from app.config import settings


def get_redis():
    if Redis is None:
        raise RuntimeError("Redis client dependency is missing. Install requirements.txt to run the distributed services.")
    return Redis.from_url(settings.redis_url, decode_responses=True, socket_connect_timeout=3, socket_timeout=5)


def enqueue_execution(execution_id: int, trigger_type: str = "manual") -> str:
    client = get_redis()
    message_id = client.xadd(
        settings.execution_stream,
        {"execution_id": str(execution_id), "trigger_type": trigger_type},
        maxlen=100_000,
        approximate=True,
    )
    return str(message_id)

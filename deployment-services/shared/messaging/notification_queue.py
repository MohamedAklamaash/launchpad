import json
import os
import time
import uuid

import redis

QUEUE_NAME = "notification-event"
JOB_NAME = "infra-notification-event"
JOB_OPTS = {"attempts": 3, "backoff": {"type": "exponential", "delay": 1000}}


def notification_redis() -> redis.Redis:
    return redis.Redis(
        host=os.environ.get("REDIS_HOST", "localhost"),
        port=int(os.environ.get("REDIS_PORT", "6379")),
        password=os.environ.get("REDIS_PASSWORD", ""),
        db=int(os.environ.get("NOTIFICATION_REDIS_DB", "1")),
        decode_responses=True,
    )


def enqueue_infra_notification(client, payload: dict) -> str:
    job_id = str(uuid.uuid4())
    job = {
        "name": JOB_NAME,
        "data": json.dumps(payload),
        "opts": json.dumps(JOB_OPTS),
        "timestamp": int(time.time() * 1000),
        "delay": 0,
        "priority": 0,
        "processedOn": 0,
        "finishedOn": 0,
        "returnvalue": "null",
        "stacktrace": "[]",
        "attemptsMade": 0,
    }
    pipe = client.pipeline()
    pipe.hset(f"bull:{QUEUE_NAME}:{job_id}", mapping=job)
    pipe.lpush(f"bull:{QUEUE_NAME}:wait", job_id)
    pipe.execute()
    return job_id

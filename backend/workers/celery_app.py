from celery import Celery
from celery.schedules import crontab
from backend.core.config import settings

celery_app = Celery(
    "talentscan",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=[
        "backend.workers.screening_tasks",
        "backend.workers.ingest_tasks",
        "backend.workers.matching_tasks",
        "backend.workers.scorecard_tasks",
    ],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
)

celery_app.conf.beat_schedule = {
    "ingest-jobs-every-30min": {
        "task": "backend.workers.ingest_tasks.ingest_jobs_task",
        "schedule": crontab(minute="*/30"),
    },
    "match-jobs-every-30min": {
        "task": "backend.workers.matching_tasks.match_jobs_for_all_alerts",
        "schedule": crontab(minute="15,45"),
    },
}

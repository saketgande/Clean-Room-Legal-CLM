import asyncio
import logging

from celery import Celery
from celery.schedules import crontab
from celery.signals import worker_process_init

from app.core.config import settings, validate_runtime_settings

validate_runtime_settings(settings)

# Error reporting in the worker process. Mirrors the guarded init in main.py so
# unhandled task exceptions are captured. No-op when the DSN is unset or
# sentry-sdk isn't installed (so local dev + CI are unaffected).
if settings.sentry_dsn:
    try:
        import sentry_sdk

        sentry_sdk.init(
            dsn=settings.sentry_dsn,
            environment=settings.environment,
            traces_sample_rate=settings.sentry_traces_sample_rate,
            send_default_pii=False,
        )
    except ImportError:
        pass

celery_app = Celery(
    "legal_clm",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["app.jobs.tasks"],
)

celery_app.conf.update(
    task_track_started=True,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    # Worker hardening for at-least-once delivery. acks_late + reject_on_worker_lost
    # requeue a task if the worker dies mid-run instead of acking on receipt and
    # silently dropping it; prefetch=1 stops one worker from hoarding a backlog
    # while others idle. Time limits cap a runaway task: the soft limit raises
    # SoftTimeLimitExceeded (catchable) before the hard limit kills the process.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_time_limit=900,
    task_soft_time_limit=720,
    result_expires=3600,
    # visibility_timeout must exceed the hard task_time_limit so Redis doesn't
    # redeliver a long-but-healthy task to a second worker.
    broker_transport_options={"visibility_timeout": 3600},
)

# Periodic maintenance run by celery beat (systemd service: aegis-beat).
# Each task is import-safe and a no-op when its tables are empty, so enabling
# beat never destabilises a fresh deployment.
celery_app.conf.beat_schedule = {
    "sweep-assistant-confirmations": {
        "task": "app.jobs.tasks.sweep_assistant_confirmations",
        "schedule": crontab(minute="*/5"),  # expire overdue confirmations, close stuck chat turns
    },
    "reclaim-stale-jobs": {
        "task": "app.jobs.tasks.reclaim_stale_jobs",
        "schedule": crontab(minute="*/5"),  # jobs whose worker died or whose enqueue failed
    },
    "resume-workflow-runs": {
        "task": "app.jobs.tasks.resume_workflow_runs",
        "schedule": crontab(minute="*/2"),  # progress runs without the ticket being open
    },
    "intake-sla-sweep": {
        "task": "app.jobs.tasks.run_intake_sla_sweep",
        "schedule": crontab(minute="*/5"),  # close finished requests, escalate the ones that just went overdue
    },
    "reconcile-tabular-reviews": {
        "task": "app.jobs.tasks.reconcile_tabular_reviews",
        "schedule": crontab(minute="*/5"),  # settle reviews and stuck cells without anyone opening them
    },
    "audit-obligation-extraction": {
        "task": "app.jobs.tasks.audit_obligation_extraction",
        # daily, after close-expired-contracts; minute 58 so it never lands on the */5 reclaim tick
        "schedule": crontab(hour=7, minute=58),
    },
    "send-obligation-reminders": {
        "task": "app.jobs.tasks.send_obligation_reminders",
        "schedule": crontab(hour=8, minute=0),  # daily 08:00 UTC
    },
    "send-notice-reminders": {
        "task": "app.jobs.tasks.send_notice_reminders",
        "schedule": crontab(hour=8, minute=5),  # daily, just after obligations
    },
    "notice-weekly-digest": {
        "task": "app.jobs.tasks.notice_weekly_digest",
        "schedule": crontab(day_of_week=1, hour=2, minute=0),  # Monday 02:00 UTC = 07:30 IST
    },
    "notice-workflow-tick": {
        "task": "app.jobs.tasks.notice_workflow_tick",
        "schedule": crontab(hour=7, minute=40),  # daily 07:40 UTC (13:10 IST)
    },
    "notice-ack-watch": {
        "task": "app.jobs.tasks.notice_ack_watch",
        "schedule": crontab(minute="*/15"),
    },
    "court-sync-tick": {
        "task": "app.jobs.tasks.court_sync_tick",
        "schedule": crontab(minute="*/2"),
    },
    "court-sync-schedule": {
        "task": "app.jobs.tasks.court_sync_schedule",
        "schedule": crontab(hour=1, minute=0),  # 06:30 IST
    },
    "court-discovery": {
        "task": "app.jobs.tasks.court_discovery",
        "schedule": crontab(hour=1, minute=30),  # 07:00 IST
    },
    "prune-expired-tokens": {
        "task": "app.jobs.tasks.prune_expired_tokens",
        "schedule": crontab(minute=0),  # hourly
    },
    "mark-overdue-approvals": {
        "task": "app.jobs.tasks.mark_overdue_approvals",
        "schedule": crontab(hour=7, minute=30),  # daily
    },
    "run-renewal-window-check": {
        "task": "app.jobs.tasks.run_renewal_window_check",
        "schedule": crontab(hour=7, minute=45),  # daily
    },
    "close-expired-contracts": {
        "task": "app.jobs.tasks.close_expired_contracts",
        "schedule": crontab(hour=7, minute=50),  # daily, after the renewal sweep
    },
    "check-stage-slas": {
        "task": "app.jobs.tasks.check_stage_slas",
        "schedule": crontab(hour=7, minute=40),  # daily, before the other sweeps
    },
    "verify-audit-integrity": {
        "task": "app.jobs.tasks.verify_audit_integrity",
        "schedule": crontab(hour=2, minute=45),  # daily, before the retention sweepers
    },
    # Retention sweepers. audit_log is intentionally excluded from pruning — it
    # is immutable and kept forever for compliance (its integrity is instead
    # checked by verify-audit-integrity above).
    "prune-request-log": {
        "task": "app.jobs.tasks.prune_request_log",
        "schedule": crontab(hour=3, minute=0),  # daily; retention > 90d
    },
    "prune-ai-call-log": {
        "task": "app.jobs.tasks.prune_ai_call_log",
        "schedule": crontab(hour=3, minute=15),  # daily; retention > 180d
    },
    "prune-resource-timeline-event": {
        "task": "app.jobs.tasks.prune_resource_timeline_event",
        "schedule": crontab(hour=3, minute=30),  # daily; retention > 365d
    },
}


@worker_process_init.connect
def _warm_up_guardrails(**_kwargs) -> None:
    """Load the NeMo rails (torch / spaCy models) when a worker process starts, so the
    first answer is not the one that waits minutes for them."""
    if settings.mock_guardrails:
        return
    try:
        from app.ai.guardrail_service import apply_output_guardrails

        asyncio.run(apply_output_guardrails("Hello", "Hello, how can I help?"))
    except Exception:
        logging.getLogger(__name__).warning("Guardrail warm-up failed", exc_info=True)

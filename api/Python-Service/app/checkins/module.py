"""Starts check-ins, the improvement plan and the Sentry import that feeds them."""
from __future__ import annotations


def start(host) -> None:
    from checkins.http import router as checkins_router
    from checkins.plan_http import router as plan_router
    from inspection.impact_service import report_symbol_errors
    from telemetry.sentry.http import router as sentry_router
    from telemetry.sentry.store import recent_symbol_errors

    for router in (sentry_router, checkins_router, plan_router):
        host.app.include_router(router)
    report_symbol_errors(recent_symbol_errors)
    # Once per subscriber per UTC day (check-in-digest-and-noise-budget spec); nothing is sent until
    # CHECKIN_SMTP_HOST is configured.
    host.every(300, "Check-in digest round", _send_digests)
    # Weekly recheck (check-in-improvement-plan spec); the model is asked only where a project switched
    # auto-regenerate on and allows the remote model.
    host.every(3600, "Improvement plan round", _refresh_plans)


def _send_digests() -> None:
    from checkins.digest import send_due_digests
    from checkins.http import _app_url
    from checkins.store import CheckInStore

    send_due_digests(CheckInStore(), app_url=_app_url())


def _refresh_plans() -> None:
    from checkins.plan_service import refresh_due_plans
    from checkins.store import CheckInStore

    refresh_due_plans(CheckInStore())

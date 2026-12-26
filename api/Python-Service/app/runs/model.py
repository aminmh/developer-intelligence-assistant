"""Vocabulary of the shared analysis run store
(.archcore/runs/analysis-run-store.spec.md)."""
from __future__ import annotations

QUEUED, RUNNING, SUCCEEDED, FAILED, CANCELLED = "queued", "running", "succeeded", "failed", "cancelled"
STATUSES = (QUEUED, RUNNING, SUCCEEDED, FAILED, CANCELLED)
ACTIVE = (QUEUED, RUNNING)
FINISHED = (SUCCEEDED, FAILED, CANCELLED)
TRIGGERS = ("manual", "scheduled", "webhook", "push")

INTERRUPTED = "interrupted"
INTERRUPTED_MESSAGE = "The API restarted before this finished. Run it again."

# Round one (.archcore/runs/analysis-runs-share-one-store.adr.md decision 6).
REGRESSION_CHECK = "regression_check"
REGRESSION_REPLAY = "regression_replay"
PERFORMANCE = "performance"
DATA_DELETION = "data_deletion"
SENTRY_SYNC = "sentry_sync"
ASSESSMENT = "assessment"
AI_SUGGESTION = "ai_suggestion"
PLANNING_RECOMMENDATION = "planning_recommendation"  # .archcore/planning/planning.spec.md
PLANNING_JIRA_SYNC = "planning_jira_sync"
IMPROVEMENT_PLAN = "improvement_plan"  # .archcore/check-in-calendar/check-in-improvement-plan.spec.md

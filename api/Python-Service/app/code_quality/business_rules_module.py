"""Starts business rules: reviews of code against the rules synced from Outline."""
from __future__ import annotations


def start(host) -> None:
    from code_quality.business_rules_http import router

    host.app.include_router(router)

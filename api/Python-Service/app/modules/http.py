"""``GET /modules``: what each module of ``config/modules.yml`` does in this install, and why one does not work.

Spec: .archcore/modules/optional-modules.spec.md clauses 6, 13, F3 and F4.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import logging
import os
from typing import Any, Callable
import urllib.request

from fastapi import APIRouter

from infra.settings import settings
from modules import registry
from modules.startup import ModuleHost
import runtime.llm as llm

logger = logging.getLogger(__name__)
# Where a setting is made that the API cannot check for the whole install.
SET_ELSEWHERE = {"project": "Set for each project.", "web": "Set for the web app; the API cannot check it."}


def _embedding_provider() -> str | None:
    needed = {"cohere": {"cohere_api_key": "the Cohere API key"},
              "cloudflareWorkersAI": {"cloudflare_account_id": "the Cloudflare account ID",
                                      "cloudflare_api_token": "the Cloudflare API token"}}
    missing = [label for field, label in needed.get(settings.embedding_provider, {}).items()
               if not (getattr(settings, field) or "").strip()]
    return f"The embedding provider needs {' and '.join(missing)}." if missing else None


def _external_chat_model() -> str | None:
    return None if llm.remote_configured() else "No external chat model is set."


def _chat_model() -> str | None:
    if llm.remote_configured():
        return None
    base_url = (settings.local_llm_url or settings.ollama_base_url).rstrip("/")
    try:
        with urllib.request.urlopen(f"{base_url}/v1/models", timeout=2) as response:
            if json.loads(response.read()).get("data"):
                return None
        return "No external chat model is set, and the local model server has no model."
    except Exception:  # noqa: BLE001 — any failure means that it cannot answer
        return "No external chat model is set, and the local model server does not answer."


# Settings of the core that modules share. A module adds the check of its own setting with ``host.check_setting``.
CORE_SETTINGS: dict[str, Callable[[], str | None]] = {
    "embedding-provider": _embedding_provider, "external-chat-model": _external_chat_model, "chat-model": _chat_model}


def modules_router(host: ModuleHost) -> APIRouter:
    router = APIRouter(tags=["Health & System"])

    @router.get("/modules", summary="Modules of this install")
    def list_modules() -> dict[str, Any]:
        """Every module with its status (`enabled`, `disabled` or `degraded`), the reason, views and settings.

        `views` are the web app's pages, as `tab` or `tab/panel` of its address. A setting is `configured`
        true, false with a reason, or null when only a project or the web app holds it, or the module does not run.
        The `features` of a setting that is not configured are unavailable; the rest of the module works.
        """
        return {"modules": describe(host)}

    return router


# What a developer-only install leaves out of the web app: team work inside modules that developers use.
HIDDEN_FOR_DEVELOPERS = ("config/modules", "planning/inputs", "planning/roadmap-changes")


def describe(host: ModuleHost) -> list[dict[str, Any]]:
    modules = registry.manifest()
    running = [name for name in modules if registry.why_off(name) is None]
    checks = {**CORE_SETTINGS, **host.setting_checks}
    used = {setting["name"] for name in running for setting in modules[name].get("settings", ())
            if "set_in" not in setting}
    with ThreadPoolExecutor(max_workers=8) as pool:   # each check may wait for another container
        missing = {name: pool.submit(_run, name, checks[name]) for name in used}
        unhealthy = {name: pool.submit(_run, name, check) for name, check in host.health_checks.items()}
        missing = {name: result.result() for name, result in missing.items()}
        unhealthy = {name: result.result() for name, result in unhealthy.items()}
    rows = [_module(name, spec, missing if name in running else {}, unhealthy.get(name)) for name, spec in modules.items()]
    hidden = list(HIDDEN_FOR_DEVELOPERS) if registry.developer_only(os.getenv("DIA_MODULES", "")) else []
    return [row | {"hidden_views": hidden} if row["name"] == registry.CORE else row for row in rows]


def _run(name: str, check: Callable[[], str | None]) -> str | None:
    try:
        return check()
    except Exception as exc:  # noqa: BLE001 — a check that fails is a reason, never an error page
        logger.warning("module_check_failed check=%s error_type=%s", name, type(exc).__name__)
        return f"Its state could not be checked ({type(exc).__name__})."


def _module(name: str, spec: dict[str, Any], missing: dict[str, str | None], unhealthy: str | None) -> dict[str, Any]:
    shown = [_setting(setting, missing) for setting in spec.get("settings", ())]
    status, reason, detail = _status(name, spec, shown, unhealthy)
    return {"name": name, "title": spec["title"], "purpose": spec["purpose"], "audience": spec["audience"],
            "requires": spec["requires"],
            "status": status, "reason": reason, "detail": detail, "views": spec["views"], "settings": shown}


def _setting(setting: dict[str, Any], missing: dict[str, str | None]) -> dict[str, Any]:
    name, set_in = setting["name"], setting.get("set_in", "install")
    checked = name in missing and set_in == "install"
    return {"name": name, "title": setting["title"], "required": setting.get("required", False), "set_in": set_in,
            "features": setting["features"], "configured": missing[name] is None if checked else None,
            "reason": missing[name] if checked else SET_ELSEWHERE.get(set_in)}


def _status(name: str, spec: dict[str, Any], shown: list[dict[str, Any]],
            unhealthy: str | None) -> tuple[str, str | None, str | None]:
    if not registry.is_enabled(name):
        return "disabled", "not_selected", f"{registry.why_off(name)} DIA_MODULES does not select it."
    if registry.failed_to_load(name):
        return "degraded", "failed_to_load", f"{registry.why_off(name)} The API log has the error."
    if off := [reason for required in spec["requires"] if (reason := registry.why_off(required))]:
        return "degraded", "requires_failed", " ".join(off)
    if unhealthy:
        return "degraded", "unhealthy", unhealthy
    if absent := [setting["reason"] for setting in shown if setting["required"] and setting["configured"] is False]:
        return "degraded", "setting_missing", " ".join(absent)
    return "enabled", None, None

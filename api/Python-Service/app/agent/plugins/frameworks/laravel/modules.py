"""Laravel ``module_boundaries``: the conventional folders under ``app/`` and their layers.

Read from the file list only. Decision: @.archcore/regression/regression-evidence-comes-from-framework-capabilities.adr.md.
"""

from __future__ import annotations

from agent.core.records import ModuleRecord
from agent.core.revision import RevisionContext

FOLDERS = {
    "app/Http/Controllers/": "Controller", "app/Http/Requests/": "Request", "app/Http/Middleware/": "Middleware",
    "app/Http/Resources/": "Resource", "app/Models/": "Model", "app/Repositories/": "Repository",
    "app/Services/": "Service", "app/Actions/": "Action", "app/Jobs/": "Job", "app/Events/": "Event",
    "app/Listeners/": "Listener", "app/Policies/": "Policy", "app/Console/": "Command", "app/Providers/": "Provider",
}


def provide_modules(context: RevisionContext) -> list[ModuleRecord]:
    files = context.archive_files or frozenset(context.files)
    return [ModuleRecord(framework="laravel", pattern=folder, module=folder.rstrip("/"), layer=layer,
                         source="Laravel directory convention")
            for folder, layer in FOLDERS.items() if any(path.startswith(folder) for path in files)]

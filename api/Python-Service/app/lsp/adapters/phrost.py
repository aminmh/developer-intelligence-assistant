"""phrost for index runs: a PHP language server in Rust that reads the whole project before it answers.

It runs no project code. ``lsp/registry.py`` starts it without network access; phpactor runs when it fails.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from lsp.adapters.php import Adapter as PhpAdapter


class Adapter(PhpAdapter):
    busy_message = "still indexing"  # its error text until it has read the project

    def index_settings(self) -> Dict[str, Any]:
        return {"diagnostics": {"project": False}}  # no background check of the whole project

    def prepare_argv(self, server_argv: List[str], settings: Dict[str, Any]) -> Optional[List[str]]:
        return None

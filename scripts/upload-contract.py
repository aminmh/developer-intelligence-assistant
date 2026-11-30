#!/usr/bin/env python3
"""Upload a generated API contract (stdin) for one commit to the local API, with the project's upload token.

Usage (inside the python-api container): upload-contract.py PROJECT_ID COMMIT_SHA SOURCE_NAME
The document is ingested when that commit's revision is ready (at once if it already is).
"""

from __future__ import annotations

import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


def main() -> int:
    if len(sys.argv) != 4:
        print("Expected project ID, full commit SHA and contract source name.", file=sys.stderr)
        return 2
    project_id, commit_sha, source = sys.argv[1:]
    try:
        tokens = json.loads(os.environ.get("TELEMETRY_CI_PROJECT_TOKENS", "{}"))
        token = tokens.get(project_id) if isinstance(tokens, dict) else None
    except (ValueError, TypeError):
        token = None
    if not isinstance(token, str) or len(token) < 32:
        print("Project upload token is missing or invalid in the API container.", file=sys.stderr)
        return 2
    document = sys.stdin.buffer.read()
    if not document.strip():
        print("The contract command printed nothing.", file=sys.stderr)
        return 2
    url = "http://127.0.0.1:9002/telemetry/projects/{}/snapshots/{}/contracts/{}".format(
        quote(project_id, safe=""), commit_sha, quote(source, safe=""))
    request = Request(url, data=document, method="PUT", headers={"Authorization": "Bearer " + token,
                                                                 "Content-Type": "application/octet-stream"})
    try:
        with urlopen(request, timeout=60) as response:
            print(json.loads(response.read()).get("state", "uploaded"))
            return 0
    except HTTPError as error:
        print("API rejected the contract (HTTP {}): {}".format(error.code, error.read().decode("utf-8", "replace")[:500]),
              file=sys.stderr)
    except (URLError, OSError) as error:
        print("Could not reach the local API: {}".format(error), file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

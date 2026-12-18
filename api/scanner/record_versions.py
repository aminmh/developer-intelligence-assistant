"""Record the scanner tools' versions at image build time; service.py serves them at /versions."""
import json
import subprocess


def version(command: list[str]) -> str:
    try:
        output = subprocess.run(command, capture_output=True, text=True, timeout=120).stdout.strip()
        return output.split()[-1] if output else ""
    except (OSError, subprocess.SubprocessError):
        return ""


with open("/opt/scanner-versions.json", "w", encoding="utf-8") as file:
    json.dump({"zap": "2.16.1", "schemathesis": version(["schemathesis", "--version"]),
               "lighthouse": version(["lighthouse", "--version"]), "chromium": version(["chromium", "--version"])}, file)

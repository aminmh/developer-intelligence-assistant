"""Host preflight, reviewed dependency actions and local certificate provisioning."""
from __future__ import annotations

import ipaddress
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

from config import hosts_block, is_server, selected, url, validate
from state import ROOT, STATE, atomic, load, private_dir, env_read, env_update, save


def run(*args: str, check: bool = True) -> str:
    result = subprocess.run(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if check and result.returncode:
        raise RuntimeError(f"{args[0]} failed; check dependency availability and permissions (output suppressed)")
    return result.stdout.strip() if not result.returncode else ""


def version(text: str) -> tuple[int, ...]:
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text)
    return tuple(int(v or 0) for v in match.groups()) if match else (0, 0, 0)


DEPENDENCIES = (
    ("docker", (24, 0, 0), ("docker", "--version"), "container engine", "Install/start Docker Desktop (macOS) or Docker Engine (Linux)"),
    ("compose", (2, 24, 4), ("docker", "compose", "version", "--short"), "safe port overrides and orchestration", "Update Docker Compose plugin to >=2.24.4"),
    ("buildx", (0, 12, 0), ("docker", "buildx", "version"), "BuildKit builder management", "Install/update Docker Buildx plugin"),
    ("python3", (3, 10, 0), (os.environ.get("INSTALL_HOST_PYTHON", "python3"), "--version"), "isolated Runtime host helpers", "Install Python >=3.10 and venv support"),
    ("node", (22, 0, 0), ("node", "--version"), "host system monitor", "Install Node.js >=22"),
    ("ollama", (0, 11, 0), ("ollama", "--version"), "host inference and model storage", "Install/start Ollama >=0.11"),
    ("mkcert", (1, 4, 4), ("mkcert", "-version"), "local HTTPS identity and OS trust", "Install mkcert >=1.4.4"),
)


# Local certificates, local models and the desktop's system monitor; a public server uses none of them.
LOCAL_ONLY = {"mkcert", "ollama", "node"}


def server_install() -> bool:
    return is_server(load(STATE / "choices.json", {}))


def report(strict: bool = False) -> bool:
    server = server_install()
    system = platform.system()
    machine = platform.machine()
    supported = system in {"Darwin", "Linux"} and machine in {"arm64", "aarch64", "x86_64", "amd64"}
    if system == "Linux":
        release = Path("/etc/os-release").read_text()
        supported = supported and bool(re.search(r"(?m)^(?:ID|ID_LIKE)=.*(?:ubuntu|debian)", release))
    if server and system != "Linux":
        print("ACTION: a public server needs Ubuntu or Debian")
        supported = False
    print(f"Host: {system} {machine}; {'supported' if supported else 'UNSUPPORTED'}; {'desktop' if desktop() else 'headless'}")
    good = supported
    print("Dependency | Required | Detected | Status | Purpose | Proposed action")
    for name, minimum, command, purpose, action in DEPENDENCIES:
        if server and name in LOCAL_ONLY:
            continue
        detected = run(*command, check=False) if shutil.which(command[0]) else ""
        ok = version(detected) >= minimum
        print(f"{name} | {'.'.join(map(str, minimum))}+ | {detected or 'missing'} | {'OK' if ok else 'ACTION'} | {purpose} | {'none' if ok else action}")
        good &= ok
    # secret-tool saves Git and other tokens on a Linux desktop; macOS uses its Keychain, and a public server keeps them itself.
    keyring = ("secret-tool",) if system == "Linux" and not server else ()
    for utility in ("curl", "tar", "openssl", "make", "ssh", "ssh-agent", "sudo", *keyring):
        found = shutil.which(utility)
        print(f"{utility} | OS utility | {'present' if found else 'missing'} | {'OK' if found else 'ACTION'} | bootstrap/Runtime | {'none' if found else 'Install OS package'}")
        good &= bool(found)
    engine = run("docker", "info", "--format", "{{.OSType}}", check=False) if shutil.which("docker") else ""
    print(f"Docker daemon/permission: {'OK' if engine == 'linux' else 'ACTION: start a local Linux engine and allow this user access; log out/in after group changes'}")
    good &= engine == "linux"
    if engine:
        builder = run("docker", "buildx", "inspect", check=False)
        match = re.search(r"BuildKit(?: version)?:\s*v?([\d.]+)", builder, re.I)
        buildkit = version(match[1]) if match else (0, 0, 0)
        good &= buildkit >= (0, 12, 0)
        print(f"BuildKit | 0.12.0+ | {match[1] if match else 'unavailable'} | {'OK' if buildkit >= (0, 12, 0) else 'ACTION: initialize/start a local BuildKit builder with docker buildx inspect --bootstrap'} | persistent build caches")
        context = run("docker", "context", "inspect", check=False)
        try:
            endpoint = json.loads(context)[0]["Endpoints"]["docker"]["Host"]
        except (ValueError, KeyError, IndexError):
            endpoint = ""
        local = endpoint.startswith("unix://") and not os.environ.get("DOCKER_HOST", "").startswith(("tcp:", "ssh:"))
        good &= local
        print(f"Docker context: {'local' if local else 'ACTION: select a local unix-socket Docker context'}")
        resources = run("docker", "info", "--format", "{{.MemTotal}} {{.NCPU}}", check=False).split()
        if len(resources) == 2:
            memory, cpus = map(int, resources)
            sufficient = memory >= 8 * 1024**3 and cpus >= 4
            print(f"Docker resources: {memory // 1024**3} GiB / {cpus} CPUs; {'OK' if sufficient else 'ACTION: allocate at least 8 GiB and 4 CPUs'}")
            good &= sufficient
    disk = shutil.disk_usage(ROOT).free // 1024**3
    writable = os.access(ROOT, os.W_OK)
    print(f"Disk: {disk} GiB free (40 GiB required); app directory writable: {writable}")
    good &= disk >= 40 and writable
    print("Containers provide: Node 22 web, Python 3.12 API, PHP/Composer, Go/analyzer toolchains, databases, Caddy. No host pip/npm application install.")
    if not desktop():
        print("Headless: browser launch, native approval dialogs and desktop credential-store integrations are unavailable. Terminal Runtime operations remain available; visit HTTPS locally via a browser on this host.")
    return bool(supported and (good or not strict))


def desktop() -> bool:
    return platform.system() == "Darwin" or bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def minimum_version(name: str) -> tuple[int, ...]:
    return next(d[1] for d in DEPENDENCIES if d[0] == name)


def satisfied(name: str) -> bool:
    command = next(d[2] for d in DEPENDENCIES if d[0] == name)
    detected = run(*command, check=False) if shutil.which(command[0]) else ""
    return version(detected) >= minimum_version(name)


def apt_candidate(package: str) -> str:
    """The version apt would install, without its epoch; empty when the package is unknown."""
    match = re.search(r"Candidate:\s*(?:\d+:)?(\S+)", run("env", "LC_ALL=C", "apt-cache", "policy", package, check=False))
    return match[1] if match else ""


# The containers reach Ollama through the Docker host gateway, which a loopback-only Ollama does not answer.
OLLAMA_DROP_IN = Path("/etc/systemd/system/ollama.service.d/devassistant.conf")


def install_ollama() -> None:
    script = STATE / "downloads" / "ollama-install.sh"
    private_dir(script.parent)
    subprocess.run(["curl", "--fail", "--location", "--silent", "--show-error", "--proto", "=https", "--tlsv1.2",
                    "--output", str(script), "https://ollama.com/install.sh"], check=True)
    subprocess.run(["sh", str(script)], check=True)
    if not shutil.which("systemctl"):
        print("No systemd: start Ollama with OLLAMA_HOST=0.0.0.0:11434 ollama serve")
        return
    subprocess.run(["sudo", "mkdir", "-p", str(OLLAMA_DROP_IN.parent)], check=True)
    subprocess.run(["sudo", "tee", str(OLLAMA_DROP_IN)], input='[Service]\nEnvironment="OLLAMA_HOST=0.0.0.0:11434"\n',
                   text=True, stdout=subprocess.DEVNULL, check=True)
    subprocess.run(["sudo", "systemctl", "daemon-reload"], check=True)
    subprocess.run(["sudo", "systemctl", "restart", "ollama"], check=True)
    for _ in range(30):
        if run("curl", "--noproxy", "*", "-fsS", "--max-time", "2", "http://127.0.0.1:11434/api/tags", check=False):
            return
        time.sleep(1)


# What `just menu` needs. The installation itself works without them, so nothing here stops it.
MENU_TOOLS = {"just": (1, 40, 0), "gum": (0, 0, 0)}


def on_system_path(name: str) -> str | None:
    """The tool a new terminal would find; the installer's private copies do not count."""
    path = os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep) if not p.startswith(str(STATE)))
    return shutil.which(name, path=path)


def install_menu_tools() -> None:
    missing = [name for name in MENU_TOOLS if not on_system_path(name)]
    if not missing:
        return
    try:
        if platform.system() == "Darwin" and shutil.which("brew"):
            subprocess.run(["brew", "install", *missing], check=True)
        elif platform.system() == "Linux":
            packages = [n for n in missing if (c := apt_candidate(n)) and version(c) >= MENU_TOOLS[n]]
            if packages:
                subprocess.run(["sudo", "apt-get", "install", "-y", *packages], check=True)
    except subprocess.CalledProcessError:
        print("The package manager could not install the menu tools.")
    private = STATE / "bin" / "just"
    if not on_system_path("just") and private.exists():
        target = Path.home() / ".local/bin/just"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(private, target)
        print(f"Copied just to {target}; open a new terminal if it is not found.")
    if not on_system_path("gum"):
        print("Gum is not available from your package manager; `just menu` needs it: https://github.com/charmbracelet/gum#installation")


def install_dependencies() -> None:
    if platform.system() == "Darwin":
        if not shutil.which("brew"):
            raise RuntimeError("Install Homebrew, Docker Desktop, Python >=3.10, Node >=22, Ollama and mkcert; then bash install.sh")
        for binary, formula in (("mkcert", "mkcert"), ("node", "node@22"), ("ollama", "ollama")):
            minimum = next(d[1] for d in DEPENDENCIES if d[0] == binary)
            command = next(d[2] for d in DEPENDENCIES if d[0] == binary)
            detected = run(*command, check=False) if shutil.which(binary) else ""
            if version(detected) < minimum:
                subprocess.run(["brew", "install", formula], check=True)
        subprocess.run(["brew", "install", "nss"], check=True)
    elif platform.system() == "Linux":
        subprocess.run(["sudo", "apt-get", "update"], check=True)
        # libsecret-tools: the desktop helper saves Git and other tokens with secret-tool.
        local = [] if server_install() else ["mkcert", "libnss3-tools", "libsecret-tools"]
        if local and not satisfied("node") and version(apt_candidate("nodejs")) >= minimum_version("node"):
            local.append("nodejs")
        ollama = not server_install() and not satisfied("ollama")
        if ollama:
            local.append("zstd")  # the Ollama installer unpacks with it
        subprocess.run(["sudo", "apt-get", "install", "-y", "ca-certificates", "curl", "openssl", "make", "openssh-client", "python3", "python3-venv", *local], check=True)
        if ollama:
            install_ollama()
    else:
        raise RuntimeError("Unsupported host OS")
    if not report(strict=True):
        raise RuntimeError("Finish the ACTION items above (Docker/Node/Ollama may require manual OS steps), then bash install.sh")


def check_ports() -> None:
    c = validate(load(STATE / "choices.json"))
    server = is_server(c)
    # Port, and the address it is published on. 8180 is Keycloak's administration, for an SSH tunnel.
    desired = ({80: "0.0.0.0", 443: "0.0.0.0", 8180: "127.0.0.1"} if server else
               {port: "127.0.0.1" for port in {c["hosts"][n]["port"] for n in selected(c)} | {c["bolt_port"], c["grpc_port"]}})
    owned = set()
    # Existing installer containers may already own these exact ports on resume.
    if shutil.which("docker"):
        for folder in ("api", "web"):
            result = subprocess.run(["docker", "compose", "--project-directory", str(ROOT / folder), "ps", "--format", "json"], capture_output=True, text=True)
            if result.returncode == 0:
                raw = result.stdout.strip()
                rows = json.loads(raw) if raw.startswith("[") else [json.loads(line) for line in raw.splitlines() if line]
                if isinstance(rows, dict):
                    rows = [rows]
                for row in rows:
                    if row.get("Service") in {"local-https", "neo4j", *(["keycloak"] if server else [])}:
                        owned.update(int(p["PublishedPort"]) for p in row.get("Publishers") or [] if p.get("PublishedPort"))
    for port in sorted(desired):
        with socket.socket() as sock:
            try:
                sock.bind((desired[port], port))
            except PermissionError:
                # Rootless Docker may also need explicit low-port OS setup.
                print(f"Port {port}: low-port binding needs Docker permission; verify Docker can publish it")
            except OSError:
                if port not in owned:
                    raise RuntimeError(f"Port {port} is occupied by another process; edit .install/choices.json and resume")
    print("Published ports checked (" + ("80 and 443 public, 8180 on this server only" if server else "loopback only") + ").")


def check_public_names(c: dict) -> None:
    """Stop before any container starts when a name has no public address: no certificate could be issued for it."""
    for name in selected(c):
        hostname = c["hosts"][name]["hostname"]
        try:
            found = sorted({row[4][0] for row in socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)})
        except OSError:
            raise RuntimeError(f"{hostname} does not resolve. Add its DNS record, wait until it is visible, then resume.") from None
        private = [address for address in found if not ipaddress.ip_address(address.split("%")[0]).is_global]
        if private:
            raise RuntimeError(f"{hostname} resolves to {', '.join(private)}, which is not a public address. Correct its DNS record, then resume.")
        print(f"{hostname} -> {', '.join(found)} (check that this is this server)")


def review() -> None:
    c = validate(load(STATE / "choices.json"))
    print("\nINSTALLATION REVIEW")
    if is_server(c):
        return review_server(c)
    print("Packages: macOS Homebrew mkcert/nss, Node 22 and Ollama if needed; just and gum for the command menu; Ubuntu/Debian apt utilities, Python/venv, mkcert/NSS, secret-tool for saving tokens, Node.js when apt offers 22+, and Ollama from its official install script (https://ollama.com/install.sh, run with sudo). Docker and unsupported versions may need manual setup.")
    if platform.system() == "Linux" and not satisfied("ollama"):
        print("Network exposure: the new Ollama listens on 0.0.0.0:11434 so containers can reach it. It has no password; block port 11434 from your network with a firewall.")
    print("Privileged changes: sudo apt on Linux; mkcert OS/NSS root trust; one marked /etc/hosts block. Existing hosts outside the block are preserved.")
    print("Application changes: back up existing env files privately; fill missing credentials; update public URLs and persisted OIDC client redirects/origins, preserving passwords and data.")
    if c.get("modules"):
        print(f"Modules: {c['modules']}")
    print("Containers/images/models will be downloaded and built; package caches and volumes persist.")
    if not c["models"]:
        print("Embedding model: " + ("built-in, part of the API image." if c.get("embedding_provider") == "builtIn" else
                                     "none; code is found by keywords until a provider is chosen in Settings."))
    for name in selected(c):
        print(f"  127.0.0.1 {c['hosts'][name]['hostname']} -> {url(c, name)}")
    print(f"  Neo4j encrypted Bolt: {c['bolt_port']}; Qdrant TLS gRPC: {c['grpc_port']}")
    print("The local CA private key stays on this host. Runtime ingress/mTLS is separate.")


def review_server(c: dict) -> None:
    print("Public server for one organization. Everybody on the internet can reach these addresses:")
    for name in selected(c):
        print(f"  {url(c, name)} ({name})")
    print("Open ports 80 and 443 in the server's firewall, and no others besides SSH.")
    print(f"Certificates: requested from a public certificate authority, which receives {c['acme_email']} and publishes the hostnames in its public log.")
    print("Keycloak administration: only from this server, at http://localhost:8180/admin/developer-assistant/console/ through an SSH tunnel.")
    print("Not published: databases, file storage and their consoles. Not started: the desktop helper and the system monitor.")
    print("Off by default: Runtime, which needs the desktop helper, and developer measures. DIA_MODULES in api/.env selects modules.")
    print("Privileged changes: sudo apt. /etc/hosts and the system's trusted certificates stay as they are.")
    print("Application changes: back up existing env files privately; fill missing credentials; set public URLs and sign-in addresses.")
    print("Containers and images will be downloaded and built; data and volumes persist.")


def mkcert_ca_record(caroot: str, key_exists: bool, issued_before: bool) -> dict | None:
    """Whether this installer created the mkcert CA, for uninstall (.archcore/clean-uninstall.spec.md clause 10).

    Written once, before `mkcert -install`. An install that already issued its certificates ran `mkcert -install`
    before this record existed, so an existing key may be its own: write nothing, and uninstall asks.
    """
    if key_exists and issued_before:
        return None
    return {"caroot": caroot, "created_by_installer": not key_exists}


CHROME_TRUST_NAME = "devassistant local CA"


def chrome_store() -> Path | None:
    """The certificate database of newer Chrome on Linux, which mkcert 1.4 does not know."""
    directory = Path.home() / ".local/share/pki/nssdb"
    return directory if platform.system() == "Linux" and (directory / "cert9.db").exists() else None


def trust_in_chrome(ca: str) -> None:
    store = chrome_store()
    if store and shutil.which("certutil"):
        subprocess.run(["certutil", "-A", "-d", f"sql:{store}", "-t", "C,,", "-n", CHROME_TRUST_NAME, "-i", ca], check=True)
        print("Chrome trusts the local certificate authority. Restart Chrome if it is open.")


def distrust_in_chrome() -> None:
    store = chrome_store()
    if store and shutil.which("certutil"):
        # One entry goes per call; certutil fails when none is left.
        for _ in range(10):
            if subprocess.run(["certutil", "-D", "-d", f"sql:{store}", "-n", CHROME_TRUST_NAME], capture_output=True).returncode:
                break


def certificates() -> None:
    c = validate(load(STATE / "choices.json"))
    if is_server(c):
        check_public_names(c)
        print("The proxy requests the certificates when it starts.")
        return
    caroot = run("mkcert", "-CAROOT")
    if not (STATE / "mkcert-ca.json").exists():
        record = mkcert_ca_record(caroot, Path(caroot, "rootCA-key.pem").exists(),
                                  issued_before=(STATE / "certs" / "proxy" / "cert.pem").exists())
        if record is not None:
            save(STATE / "mkcert-ca.json", record)
    subprocess.run(["mkcert", "-install"], check=True)
    trust_in_chrome(caroot + "/rootCA.pem")
    for name, names in (("proxy", sorted({c['hosts'][n]['hostname'] for n in selected(c)})),
                        ("neo4j", [c["hosts"]["neo4j"]["hostname"]])):
        directory = STATE / "certs" / name
        private_dir(directory)
        cert, key = directory / "cert.pem", directory / "key.pem"
        valid = cert.exists() and key.exists() and bool(run("openssl", "x509", "-checkend", "2592000", "-noout", "-in", str(cert), check=False))
        if valid:
            valid = bool(run("openssl", "verify", "-CAfile", caroot + "/rootCA.pem", str(cert), check=False))
        if valid:
            public = run("openssl", "x509", "-in", str(cert), "-pubkey", "-noout", check=False)
            valid = bool(public) and public == run("openssl", "pkey", "-in", str(key), "-pubout", check=False)
        if valid:
            for hostname in names:
                if not run("openssl", "x509", "-in", str(cert), "-noout", "-checkhost", hostname, check=False):
                    valid = False
        if not valid:
            subprocess.run(["mkcert", "-cert-file", str(cert), "-key-file", str(key), *names], check=True)
        cert.chmod(0o644)
        key.chmod(0o644 if name == "neo4j" else 0o600)
        directory.chmod(0o755 if name == "neo4j" else 0o700)
    hosts = Path("/etc/hosts")
    proposal = STATE / "hosts.proposed"
    current = hosts.read_text()
    proposed = hosts_block(current, c)
    if proposed != current:
        atomic(proposal, proposed)
        if not (STATE / "backups/hosts").exists():
            private_dir(STATE / "backups")
            atomic(STATE / "backups/hosts", current)
        # Preserve /etc/hosts inode, permissions and ownership.
        with proposal.open("rb") as stream:
            subprocess.run(["sudo", "tee", "/etc/hosts"], stdin=stream, stdout=subprocess.DEVNULL, check=True)
    print("Local service certificates and hosts block ready.")

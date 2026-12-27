#!/usr/bin/env python3
"""warp_rotate - app-scoped Cloudflare WARP rotation for FreeGrid.

Uses wgcf (WireGuard registration) + wireproxy (userspace WireGuard with a
local SOCKS5 listener) so no admin rights and no system route changes are
needed. Each rotation registers a fresh WARP identity, restarts wireproxy and
proves the tunnel with the Cloudflare trace (`warp=on`).

Commands:
  setup             download wgcf + wireproxy into ./bin (latest releases)
  start             create an identity if needed, start wireproxy, verify
  rotate            new identity, restart tunnel, verify, print JSON result
  stop              stop wireproxy
  status            print JSON status
"""

from __future__ import annotations

import argparse
import io
import json
import os
import platform
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import time
from datetime import datetime
from pathlib import Path

try:
    import requests
except ImportError:
    sys.stderr.write("warp_rotate needs 'requests' and 'requests[socks]': pip install requests requests[socks]\n")
    raise

DEFAULT_PORT = 25344
TRACE_URL = "https://www.cloudflare.com/cdn-cgi/trace"
WGCF_REPO = "ViRb3/wgcf"
WIREPROXY_REPO = "pufferffish/wireproxy"


# --------------------------------------------------------------------------- helpers


def out(obj):
    print(json.dumps(obj))


def log(msg):
    sys.stderr.write(f"[warp] {datetime.now().strftime('%H:%M:%S')} {msg}\n")
    sys.stderr.flush()


def platform_tag() -> tuple[str, str]:
    system = platform.system().lower()
    machine = platform.machine().lower()
    os_name = {"windows": "windows", "linux": "linux", "darwin": "darwin"}.get(system)
    arch = {"amd64": "amd64", "x86_64": "amd64", "arm64": "arm64", "aarch64": "arm64", "armv7l": "armv7"}.get(machine)
    if not os_name or not arch:
        raise SystemExit(f"unsupported platform {system}/{machine}")
    return os_name, arch


def bin_name(name: str) -> str:
    return name + (".exe" if platform.system().lower() == "windows" else "")


def find_binary(directory: Path, name: str) -> str | None:
    local = directory / bin_name(name)
    if local.is_file():
        return str(local)
    return shutil.which(name)


def github_latest_asset(repo: str, matcher) -> tuple[str, str, str]:
    """Returns (download_url, asset_file_name, release_tag)."""
    response = requests.get(
        f"https://api.github.com/repos/{repo}/releases/latest",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "freegrid-warp"},
        timeout=30,
    )
    response.raise_for_status()
    release = response.json()
    for asset in release.get("assets", []):
        name = asset.get("name", "")
        if matcher(name.lower()):
            return asset["browser_download_url"], name, release.get("tag_name", "")
    raise SystemExit(f"no matching release asset for {repo} ({release.get('tag_name')})")


def download(url: str, target: Path):
    target.parent.mkdir(parents=True, exist_ok=True)
    with requests.get(url, stream=True, timeout=120, headers={"User-Agent": "freegrid-warp"}) as response:
        response.raise_for_status()
        with target.open("wb") as handle:
            for chunk in response.iter_content(chunk_size=1 << 16):
                if chunk:
                    handle.write(chunk)


# --------------------------------------------------------------------------- binary setup


def setup(bin_dir: Path):
    os_name, arch = platform_tag()
    bin_dir.mkdir(parents=True, exist_ok=True)
    result = {}

    wgcf_path = bin_dir / bin_name("wgcf")
    if not wgcf_path.is_file():
        suffix = f"_{os_name}_{arch}" + (".exe" if os_name == "windows" else "")
        url, name, tag = github_latest_asset(WGCF_REPO, lambda n: n.startswith("wgcf_") and n.endswith(suffix))
        log(f"downloading wgcf {tag} ({name})")
        download(url, wgcf_path)
        if os_name != "windows":
            wgcf_path.chmod(0o755)
        result["wgcf"] = tag
    else:
        result["wgcf"] = "present"

    wireproxy_path = bin_dir / bin_name("wireproxy")
    if not wireproxy_path.is_file():
        prefix = f"wireproxy_{os_name}_{arch}"
        url, name, tag = github_latest_asset(
            WIREPROXY_REPO, lambda n: n.startswith(prefix) and (n.endswith(".tar.gz") or n.endswith(".zip"))
        )
        log(f"downloading wireproxy {tag} ({name})")
        archive = bin_dir / name
        download(url, archive)
        if name.endswith(".tar.gz"):
            with tarfile.open(archive, "r:gz") as tar:
                member = next((m for m in tar.getmembers() if m.isfile() and m.name.lower().endswith(("wireproxy", "wireproxy.exe"))), None)
                if member is None:
                    raise SystemExit("wireproxy archive missing binary")
                extracted = tar.extractfile(member)
                assert extracted is not None
                wireproxy_path.write_bytes(extracted.read())
        else:
            import zipfile

            with zipfile.ZipFile(archive) as zf:
                member = next((n for n in zf.namelist() if n.lower().endswith(("wireproxy", "wireproxy.exe"))), None)
                if member is None:
                    raise SystemExit("wireproxy archive missing binary")
                wireproxy_path.write_bytes(zf.read(member))
        archive.unlink(missing_ok=True)
        if os_name != "windows":
            wireproxy_path.chmod(0o755)
        result["wireproxy"] = tag
    else:
        result["wireproxy"] = "present"

    result["ok"] = True
    result["bin_dir"] = str(bin_dir)
    out(result)


# --------------------------------------------------------------------------- tunnel


class Tunnel:
    def __init__(self, directory: Path, port: int):
        self.dir = directory.resolve()
        self.port = port
        self.bin = self.dir / "bin"
        self.account_dir = self.dir / "wgcf"
        self.conf = self.dir / "wireproxy.conf"
        self.pid_file = self.dir / "wireproxy.pid"
        self.log_file = self.dir / "wireproxy.log"
        self.state_file = self.dir / "warp-state.json"
        self.proxy = f"socks5h://127.0.0.1:{port}"

    def binary(self, name: str) -> str:
        found = find_binary(self.bin, name)
        if not found:
            raise SystemExit(f"{name} not found - run: python warp_rotate.py setup")
        return found

    # ----- identity

    def ensure_identity(self, fresh: bool):
        self.account_dir.mkdir(parents=True, exist_ok=True)
        account = self.account_dir / "wgcf-account.toml"
        profile = self.account_dir / "wgcf-profile.toml"
        if fresh:
            account.unlink(missing_ok=True)
            profile.unlink(missing_ok=True)
        if not account.is_file():
            log("registering new WARP identity")
            subprocess.run(
                [self.binary("wgcf"), "register", "--accept-tos"],
                cwd=self.account_dir,
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=60,
            )
        if not profile.is_file() or fresh:
            subprocess.run(
                [self.binary("wgcf"), "generate"],
                cwd=self.account_dir,
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=60,
            )
        return profile

    def read_profile(self, profile: Path) -> dict:
        values = {"Interface": {}, "Peer": {}}
        section = None
        for raw in profile.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("[") and line.endswith("]"):
                section = line.strip("[]")
                values.setdefault(section, {})
                continue
            if "=" in line and section:
                key, value = line.split("=", 1)
                values[section][key.strip()] = value.strip().strip('"')
        iface, peer = values.get("Interface", {}), values.get("Peer", {})
        for needed in ("PrivateKey",):
            if not iface.get(needed):
                raise SystemExit(f"wgcf profile missing Interface.{needed}")
        for needed in ("PublicKey", "Endpoint"):
            if not peer.get(needed):
                raise SystemExit(f"wgcf profile missing Peer.{needed}")
        return {"interface": iface, "peer": peer}

    def write_wireproxy_config(self, profile: dict):
        iface, peer = profile["interface"], profile["peer"]
        address = iface.get("Address", "172.16.0.2/32").split(",")[0].strip()
        config = f"""# generated by warp_rotate.py from wgcf output
[Interface]
Address = {address}
PrivateKey = {iface['PrivateKey']}
DNS = 1.1.1.1

[Peer]
PublicKey = {peer['PublicKey']}
Endpoint = {peer['Endpoint']}
AllowedIPs = 0.0.0.0/0, ::/0

[Socks5]
BindAddress = 127.0.0.1:{self.port}
"""
        self.conf.write_text(config, encoding="utf-8")

    # ----- process control

    def pid(self) -> int | None:
        try:
            pid = int(self.pid_file.read_text(encoding="utf-8").strip())
        except Exception:
            return None
        return pid if pid > 0 else None

    def running(self) -> bool:
        pid = self.pid()
        if pid is None:
            return False
        try:
            if platform.system().lower() == "windows":
                result = subprocess.run(
                    ["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, timeout=10
                )
                if "wireproxy" not in (result.stdout or "").lower():
                    return False
            else:
                os.kill(pid, 0)
        except Exception:
            return False
        return port_open("127.0.0.1", self.port)

    def start_wireproxy(self):
        self.stop_wireproxy()
        logf = self.log_file.open("ab")
        kwargs = {}
        if platform.system().lower() == "windows":
            kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
            kwargs["stdin"] = subprocess.DEVNULL
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(
            [self.binary("wireproxy"), "-c", str(self.conf)], stdout=logf, stderr=logf, **kwargs
        )
        self.pid_file.write_text(str(proc.pid), encoding="utf-8")
        deadline = time.time() + 25
        while time.time() < deadline:
            if proc.poll() is not None:
                tail = tail_file(self.log_file)
                raise SystemExit(f"wireproxy exited early ({proc.returncode}): {tail}")
            if port_open("127.0.0.1", self.port):
                time.sleep(0.4)
                return proc.pid
            time.sleep(0.3)
        self.stop_wireproxy()
        raise SystemExit(f"wireproxy did not open 127.0.0.1:{self.port} in time: {tail_file(self.log_file)}")

    def stop_wireproxy(self):
        pid = self.pid()
        if pid is not None:
            try:
                if platform.system().lower() == "windows":
                    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=15)
                else:
                    os.kill(pid, signal.SIGTERM)
                    time.sleep(0.5)
            except Exception:
                pass
        self.pid_file.unlink(missing_ok=True)

    # ----- verification

    def trace(self) -> dict:
        response = requests.get(
            TRACE_URL,
            proxies={"http": self.proxy, "https": self.proxy},
            timeout=20,
            headers={"User-Agent": "freegrid-warp"},
        )
        response.raise_for_status()
        parsed = {}
        for line in response.text.splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                parsed[key.strip()] = value.strip()
        return {"ip": parsed.get("ip"), "warp": parsed.get("warp"), "loc": parsed.get("loc"), "colo": parsed.get("colo")}

    def verify(self, timeout_s: float = 30) -> dict:
        deadline = time.time() + timeout_s
        last_error = None
        while time.time() < deadline:
            try:
                info = self.trace()
                if info.get("warp") == "on" and info.get("ip"):
                    return info
                last_error = f"trace reported warp={info.get('warp')}"
            except Exception as error:
                last_error = f"{type(error).__name__}: {error}"
            time.sleep(1.0)
        raise SystemExit(f"tunnel verification failed: {last_error}")

    def state(self) -> dict:
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        except Exception:
            return {"history": []}

    def save_state(self, state: dict):
        self.state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")

    # ----- operations

    def start(self) -> dict:
        if self.running():
            try:
                info = self.verify(10)
                return {"ok": True, "ip": info["ip"], "warp": info["warp"], "already_running": True}
            except SystemExit:
                self.stop_wireproxy()
        profile_path = self.ensure_identity(fresh=False)
        self.write_wireproxy_config(self.read_profile(profile_path))
        self.start_wireproxy()
        info = self.verify()
        return {"ok": True, "ip": info["ip"], "warp": info["warp"], "already_running": False}

    def rotate(self) -> dict:
        previous_ip = None
        if self.running():
            try:
                previous_ip = self.trace().get("ip")
            except Exception:
                previous_ip = self.state().get("last_ip")
        self.stop_wireproxy()
        profile_path = self.ensure_identity(fresh=True)
        self.write_wireproxy_config(self.read_profile(profile_path))
        self.start_wireproxy()
        info = self.verify()
        state = self.state()
        state["last_ip"] = info["ip"]
        state["previous_ip"] = previous_ip
        state.setdefault("history", []).append({"at": int(time.time()), "ip": info["ip"], "previous_ip": previous_ip})
        state["history"] = state["history"][-50:]
        self.save_state(state)
        return {
            "ok": True,
            "ip": info["ip"],
            "previous_ip": previous_ip,
            "same_ip": previous_ip is not None and previous_ip == info["ip"],
            "warp": info["warp"],
        }

    def status(self) -> dict:
        running = self.running()
        info = None
        if running:
            try:
                info = self.verify(15)
            except SystemExit as error:
                info = {"error": str(error)}
        return {
            "ok": running and bool(info and info.get("warp") == "on"),
            "running": running,
            "port": self.port,
            "proxy": self.proxy,
            "ip": info.get("ip") if info else None,
            "warp": info.get("warp") if info else None,
            "error": info.get("error") if info else None,
        }


def port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1.0):
            return True
    except OSError:
        return False


def tail_file(path: Path, lines: int = 8) -> str:
    try:
        return " | ".join(path.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-lines:])
    except OSError:
        return ""


def main():
    parser = argparse.ArgumentParser(description="FreeGrid WARP rotator")
    parser.add_argument("command", choices=["setup", "start", "rotate", "stop", "status"])
    parser.add_argument("--dir", default=os.environ.get("FREEGRID_DIR") or str(Path(__file__).resolve().parent))
    parser.add_argument("--port", type=int, default=int(os.environ.get("WARP_SOCKS_PORT") or DEFAULT_PORT))
    args = parser.parse_args()

    directory = Path(args.dir).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    tunnel = Tunnel(directory, args.port)

    if args.command == "setup":
        setup(tunnel.bin)
        return
    try:
        if args.command == "start":
            out(tunnel.start())
        elif args.command == "rotate":
            out(tunnel.rotate())
        elif args.command == "stop":
            tunnel.stop_wireproxy()
            out({"ok": True, "running": False})
        elif args.command == "status":
            out(tunnel.status())
    except SystemExit as error:
        out({"ok": False, "error": str(error)})
        raise SystemExit(1)
    except Exception as error:
        out({"ok": False, "error": f"{type(error).__name__}: {error}"})
        raise SystemExit(1)


if __name__ == "__main__":
    main()

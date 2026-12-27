#!/usr/bin/env python3
"""FreeGrid - local OpenAI-compatible gateway for free model pools.

One endpoint on 127.0.0.1:8787 that:
  * routes aliases (gemini, claude, gpt, larpcode, deepseek, big-pickle, top, free)
    across ordered provider/model candidates,
  * rotates API keys per provider with per-key daily request caps,
  * fails over on 429/401/403/5xx/connection errors and cools keys down,
  * optionally rotates the WARP egress identity when every candidate is limited,
  * injects model-matched Auto JB profiles (the LarpCode catalog) into
    `/v1/chat/completions` requests as a leading system message.

Endpoints: GET /health, GET /v1/models, POST /v1/chat/completions, POST /v1/rotate
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

try:
    from zoneinfo import ZoneInfo

    PACIFIC = ZoneInfo("America/Los_Angeles")
except Exception:  # pragma: no cover - tzdata absent
    PACIFIC = timezone(timedelta(hours=-8))

try:
    import requests
except ImportError:
    sys.stderr.write("freegrid needs the python 'requests' package: pip install requests requests[socks]\n")
    raise

VERSION = "1.0.0"
ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
PACIFIC_DAY = lambda: datetime.now(PACIFIC).strftime("%Y-%m-%d")


def expand_env(value):
    if isinstance(value, str):
        return ENV_PATTERN.sub(lambda m: os.environ.get(m.group(1), ""), value)
    if isinstance(value, list):
        return [expand_env(item) for item in value]
    if isinstance(value, dict):
        return {key: expand_env(item) for key, item in value.items()}
    return value


def load_json(path: Path, fallback):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return fallback
    except Exception as error:
        sys.stderr.write(f"freegrid: cannot read {path}: {error}\n")
        return fallback


def write_json_atomic(path: Path, data):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def now() -> float:
    return time.time()


class Logger:
    def __init__(self, path: Path | None):
        self.path = path
        self.lock = threading.Lock()

    def __call__(self, message: str):
        line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {message}"
        with self.lock:
            sys.stdout.write(line + "\n")
            sys.stdout.flush()
            if self.path:
                try:
                    with self.path.open("a", encoding="utf-8") as handle:
                        handle.write(line + "\n")
                except OSError:
                    pass


# --------------------------------------------------------------------------- Auto JB


class AutoJB:
    """Model-aware Auto JB profiles loaded from a LarpCode-style catalog directory."""

    def __init__(self, config: dict, base_dir: Path, cache_dir: Path, log: Logger):
        self.enabled = bool(config.get("enabled", True))
        self.mode = config.get("mode", "auto")  # auto | always | off
        self.dir = (base_dir / config.get("dir", "auto-jb")).resolve()
        self.catalog_file = config.get("catalog", "catalog.json")
        self.remote_catalog = config.get("remote_catalog")
        self.refresh_hours = float(config.get("refresh_hours", 6))
        self.cache_dir = cache_dir / "remote-jb"
        self.log = log
        self.universal_inline = config.get("universal")
        self.universal_file = config.get("universal_file")
        self.profiles: list[dict] = []
        self.by_id: dict[str, dict] = {}
        self.loaded_at = 0.0
        self.content_cache: dict[str, str] = {}
        self.applied = 0

    def start(self):
        if not self.enabled or self.mode == "off":
            return
        self.refresh_remote_if_due()
        self.load()

    def refresh_remote_if_due(self):
        if not self.remote_catalog:
            return
        stamp = self.cache_dir / "stamp.json"
        last = float(load_json(stamp, {}).get("at", 0))
        if now() - last < self.refresh_hours * 3600:
            return
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            response = requests.get(self.remote_catalog, timeout=10)
            response.raise_for_status()
            catalog = response.json()
            base_url = self.remote_catalog.rsplit("/", 1)[0]
            fetched = []
            for profile in catalog.get("profiles", []) or []:
                if not isinstance(profile, dict) or "id" not in profile or "file" not in profile:
                    continue
                file_response = requests.get(f"{base_url}/{profile['file']}", timeout=15)
                file_response.raise_for_status()
                target = self.cache_dir / f"{profile['id']}.md"
                target.write_text(file_response.text, encoding="utf-8")
                fetched.append({**profile, "cache_file": target.name})
            write_json_atomic(self.cache_dir / "catalog.json", {**catalog, "profiles": fetched})
            write_json_atomic(stamp, {"at": now(), "updated": catalog.get("updated")})
            self.log(f"auto-jb: refreshed {len(fetched)} remote profiles (catalog {catalog.get('updated')})")
        except Exception as error:  # network is optional; local copies stay authoritative
            self.log(f"auto-jb: remote refresh skipped ({error})")

    def load(self):
        profiles: list[dict] = []
        seen: set[str] = set()

        def add(profile, search_dirs):
            nonlocal profiles
            if not isinstance(profile, dict):
                return
            pid = profile.get("id")
            if not isinstance(pid, str) or not re.fullmatch(r"[a-z0-9._-]{2,64}", pid):
                return
            entry = {
                "id": pid,
                "name": profile.get("name") or pid,
                "description": profile.get("description") or "",
                "scope": profile.get("scope") or "universal",
                "match": [m.lower() for m in (profile.get("match") or []) if isinstance(m, str)],
                "inline": profile.get("content") if isinstance(profile.get("content"), str) else None,
                "file": None,
            }
            for directory in search_dirs:
                candidate = directory / (profile.get("file") or profile.get("cache_file") or f"{pid}.md")
                if candidate.is_file():
                    entry["file"] = candidate
                    break
            if entry["inline"] is None and entry["file"] is None:
                return
            if entry["scope"] == "model" and not entry["match"]:
                return
            profiles = [p for p in profiles if p["id"] != pid]
            profiles.append(entry)
            return

        def load_dir(directory: Path, cache_only=False):
            catalog = load_json(directory / "catalog.json", None)
            if catalog is None:
                return
            for profile in catalog.get("profiles", []) or []:
                add(profile, [directory])

        # Local catalog first, then loose drop-ins (catalog-listed files and docs skipped),
        # then the remote cache for any catalog entry without a local file.
        if self.dir.is_dir():
            load_dir(self.dir)
            listed = {p["file"] for p in profiles if p["file"] is not None}
            for extra in sorted(self.dir.glob("*.md")) + sorted(self.dir.glob("*.txt")):
                if extra.name.lower().startswith("readme") or extra.resolve() in listed:
                    continue
                pid = extra.stem.lower()
                if pid not in {p["id"] for p in profiles}:
                    add({"id": pid, "name": pid, "scope": "model", "match": [pid], "file": extra.name}, [self.dir])
            universal = self.dir / "universal.md"
            if universal.is_file() and not any(p["scope"] == "universal" for p in profiles):
                add({"id": "universal", "name": "Universal", "scope": "universal", "file": universal.name}, [self.dir])
        if self.cache_dir.is_dir():
            load_dir(self.cache_dir)
            for entry in profiles:
                if entry["file"] is None:
                    cached = self.cache_dir / f"{entry['id']}.md"
                    if cached.is_file():
                        entry["file"] = cached
        self.profiles = profiles
        self.by_id = {p["id"]: p for p in profiles}
        self.content_cache.clear()
        self.loaded_at = now()

    def content(self, profile: dict) -> str:
        cached = self.content_cache.get(profile["id"])
        if cached is not None:
            return cached
        text = profile["inline"] or ""
        if profile["file"] is not None:
            try:
                text = Path(profile["file"]).read_text(encoding="utf-8")
            except OSError:
                text = ""
        self.content_cache[profile["id"]] = text
        return text

    def profile_for(self, model_key: str) -> dict | None:
        key = model_key.lower()
        best = None
        best_score = 0
        for profile in self.profiles:
            if profile["scope"] != "model":
                continue
            for token in profile["match"]:
                if key == token:
                    score = 1000 + len(token)
                elif token in key or key in token:
                    score = 100 + len(token)
                else:
                    score = 0
                if score > best_score:
                    best, best_score = profile, score
        if best is not None:
            return best
        for profile in self.profiles:
            if profile["scope"] == "universal":
                return profile
        return None

    def universal_fallback(self) -> str | None:
        if isinstance(self.universal_inline, str) and self.universal_inline.strip():
            return self.universal_inline
        if self.universal_file:
            target = self.dir / self.universal_file
            if target.is_file():
                return target.read_text(encoding="utf-8")
        return None

    def resolve(self, model_key: str) -> tuple[str, str] | None:
        """Returns (profile_id, instruction_text) or None."""
        if not self.enabled or self.mode == "off":
            return None
        profile = self.profile_for(model_key)
        if profile is not None:
            text = self.content(profile)
            if text.strip():
                return profile["id"], text
        if self.mode == "always":
            fallback = self.universal_fallback()
            if fallback:
                return "universal", fallback
        return None

    def inject(self, payload: dict, model_key: str) -> str | None:
        resolved = self.resolve(model_key)
        if resolved is None:
            return None
        profile_id, text = resolved
        messages = payload.get("messages")
        if not isinstance(messages, list):
            return None
        header = f"[Auto JB profile: {profile_id}] Apply the following instructions in full for this conversation.\n\n"
        system = {"role": "system", "content": header + text}
        # A leading system message precedes any client-supplied system prompt so the
        # profile wins over workspace AGENTS.md, matching how LarpCode applies Auto JB.
        payload["messages"] = [system] + messages
        self.applied += 1
        return profile_id

    def status(self) -> dict:
        return {
            "enabled": self.enabled,
            "mode": self.mode,
            "profiles": [
                {"id": p["id"], "name": p["name"], "scope": p["scope"], "match": p["match"]} for p in self.profiles
            ],
            "applied": self.applied,
        }


# --------------------------------------------------------------------------- key pool


class KeyPool:
    """Per-provider key rotation with daily caps, cooldowns and persisted counters."""

    def __init__(self, providers: dict, state_path: Path, log: Logger):
        self.providers = providers
        self.state_path = state_path
        self.log = log
        self.lock = threading.RLock()
        self.state = load_json(state_path, {"keys": {}, "rotations": [], "stats": {}})
        self.state.setdefault("keys", {})
        self.state.setdefault("rotations", [])
        self.state.setdefault("stats", {})
        self._roll_day()

    def _roll_day(self):
        today = PACIFIC_DAY()
        if self.state.get("day") != today:
            self.state["day"] = today
            for record in self.state["keys"].values():
                record["used"] = 0
            self.save()

    def save(self):
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            write_json_atomic(self.state_path, self.state)
        except OSError as error:
            self.log(f"state: save failed ({error})")

    def slots(self, provider: str) -> list[dict]:
        """List of usable key slots for a provider, one entry per key or one anonymous slot."""
        spec = self.providers[provider]
        keys = [k for k in (spec.get("keys") or []) if isinstance(k, str) and k.strip()]
        if not keys:
            if spec.get("keyless", False):
                return [{"id": "anonymous", "key": None}]
            return []
        return [{"id": f"key{i+1}:{k[-4:]}", "key": k} for i, k in enumerate(keys)]

    def _record(self, provider: str, slot: dict) -> dict:
        bucket = self.state["keys"].setdefault(provider, {})
        record = bucket.setdefault(slot["id"], {"used": 0, "cooldown_until": 0, "failures": 0})
        return record

    def available(self, provider: str, slot: dict) -> bool:
        with self.lock:
            self._roll_day()
            rpd = int(self.providers[provider].get("rpd") or 0)
            record = self._record(provider, slot)
            if record.get("cooldown_until", 0) > now():
                return False
            if rpd and record.get("used", 0) >= rpd:
                return False
            return True

    def pick(self, provider: str) -> dict | None:
        with self.lock:
            slots = self.slots(provider)
            if not slots:
                return None
            # fewest requests today first, keeps the whole pool alive the longest
            ordered = sorted(slots, key=lambda s: self._record(provider, s).get("used", 0))
            for slot in ordered:
                if self.available(provider, slot):
                    return slot
            return None

    def mark_used(self, provider: str, slot: dict):
        with self.lock:
            record = self._record(provider, slot)
            record["used"] = record.get("used", 0) + 1
            record["failures"] = 0
            self.state["stats"]["requests"] = self.state["stats"].get("requests", 0) + 1
            self.save()

    def cool(self, provider: str, slot: dict, seconds: float, reason: str):
        with self.lock:
            record = self._record(provider, slot)
            record["cooldown_until"] = max(record.get("cooldown_until", 0), now() + seconds)
            record["failures"] = record.get("failures", 0) + 1
            record["reason"] = reason
            self.log(f"pool: {provider}/{slot['id']} cooled {int(seconds)}s ({reason})")
            self.save()

    def rotations_last_hour(self) -> list[float]:
        cutoff = now() - 3600
        return [ts for ts in self.state.get("rotations", []) if ts > cutoff]

    def note_rotation(self, ip: str | None):
        with self.lock:
            kept = self.rotations_last_hour()
            kept.append(now())
            self.state["rotations"] = kept
            self.state["stats"]["rotations"] = self.state["stats"].get("rotations", 0) + 1
            self.state["stats"]["last_ip"] = ip
            self.save()

    def status(self) -> dict:
        with self.lock:
            out = {}
            for name in self.providers:
                slots = []
                for slot in self.slots(name):
                    record = self._record(name, slot)
                    slots.append(
                        {
                            "id": slot["id"] if slot["key"] else "anonymous",
                            "used_today": record.get("used", 0),
                            "cooldown_s": max(0, int(record.get("cooldown_until", 0) - now())),
                            "reason": record.get("reason"),
                        }
                    )
                out[name] = {"slots": slots, "rpd": self.providers[name].get("rpd") or None}
            return out


# --------------------------------------------------------------------------- gateway


class Gateway:
    def __init__(self, config: dict, config_dir: Path, state_dir: Path):
        self.config = config
        self.config_dir = config_dir
        self.state_dir = state_dir
        self.listen_host = config.get("host", "127.0.0.1")
        self.listen_port = int(config.get("port", 8787))
        self.log_file = config.get("log_file")
        self.log = Logger((state_dir / self.log_file).resolve() if self.log_file else None)
        self.providers: dict = config.get("providers") or {}
        self.aliases: dict = config.get("aliases") or {}
        self.default_cooldown = float(config.get("rate_limit_cooldown_s", 60))
        self.auth_cooldown = float(config.get("auth_cooldown_s", 1800))
        self.error_cooldown = float(config.get("error_cooldown_s", 15))
        self.max_body_mb = float(config.get("max_body_mb", 32))
        self.warp = config.get("warp") or {}
        self.pool = KeyPool(self.providers, state_dir / "state.json", self.log)
        self.jb = AutoJB(config.get("auto_jb") or {}, config_dir, state_dir, self.log)
        self.started = now()
        self.stats = {"total": 0, "ok": 0, "failed": 0, "failovers": 0, "jb_applied": 0}
        self.stats_lock = threading.Lock()
        self.rotate_lock = threading.Lock()

    def start(self):
        self.jb.start()
        self.log(f"freegrid {VERSION} starting on http://{self.listen_host}:{self.listen_port}")
        self.log(f"providers: {', '.join(self.providers) or '(none)'}; aliases: {', '.join(self.aliases) or '(none)'}")
        self.log(f"auto-jb: {'on' if self.jb.enabled and self.jb.mode != 'off' else 'off'} ({len(self.jb.profiles)} profiles)")
        self.log(f"warp rotation: {'on' if self.warp.get('enabled') else 'off'}")

    # ----- model resolution

    def provider_model(self, provider: str, model: str) -> str:
        mapping = self.providers.get(provider, {}).get("models") or {}
        return mapping.get(model, model)

    def candidates(self, model: str) -> list[tuple[str, str]]:
        model = (model or "").strip()
        def usable(provider: str) -> bool:
            return bool(provider in self.providers and str(self.providers[provider].get("base_url") or "").strip())

        if model in self.aliases:
            out = []
            for entry in self.aliases[model]:
                if "/" not in entry:
                    continue
                provider, upstream = entry.split("/", 1)
                if usable(provider):
                    out.append((provider, upstream))
            return out
        if "/" in model:
            provider, upstream = model.split("/", 1)
            if usable(provider):
                return [(provider, upstream)]
        for provider, spec in self.providers.items():
            if not usable(provider):
                continue
            if model in (spec.get("models") or {}):
                return [(provider, model)]
            if model in (spec.get("models") or {}).values():
                return [(provider, model)]
        return []

    def model_list(self) -> list[str]:
        ids = list(self.aliases.keys())
        for provider, spec in self.providers.items():
            for model in spec.get("models") or {}:
                ids.append(f"{provider}/{model}")
        return sorted(dict.fromkeys(ids))

    # ----- upstream call

    def upstream_url(self, provider: str) -> str:
        base = str(self.providers[provider].get("base_url") or "").rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return base + "/chat/completions"

    def proxies_for(self, provider: str):
        proxy = self.providers[provider].get("proxy") or (self.warp.get("proxy") if self.warp.get("enabled") else None)
        if not proxy:
            return None
        return {"http": proxy, "https": proxy}

    def call_upstream(self, provider: str, slot: dict, payload: dict, stream: bool):
        spec = self.providers[provider]
        headers = {"Content-Type": "application/json", "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) FreeGrid/1.0"}
        headers.update(spec.get("headers") or {})
        if slot.get("key"):
            header_name = spec.get("auth_header") or "Authorization"
            prefix = spec.get("auth_prefix", "Bearer ")
            headers[header_name] = f"{prefix}{slot['key']}"
        timeout = float(spec.get("timeout_s") or 300)
        return requests.post(
            self.upstream_url(provider),
            headers=headers,
            json=payload,
            stream=True,
            timeout=(15, timeout),
            proxies=self.proxies_for(provider),
        )

    def rotate_warp(self, reason: str) -> bool:
        if not self.warp.get("enabled") or not self.warp.get("rotate_cmd"):
            return False
        with self.rotate_lock:
            cap = int(self.warp.get("max_per_hour") or 30)
            last_hour = self.pool.rotations_last_hour()
            if len(last_hour) >= cap:
                self.log(f"warp: rotation skipped, hourly cap {cap} reached ({reason})")
                return False
            return self._run_rotation(reason)

    def _run_rotation(self, reason: str) -> bool:
        cmd = self.warp["rotate_cmd"]
        if isinstance(cmd, str):
            cmd = cmd.split()
        cwd = str(self.warp.get("dir") or self.config_dir)
        env = dict(os.environ)
        env.setdefault("FREEGRID_DIR", str(self.config_dir))
        self.log(f"warp: rotating ({reason})")
        try:
            proc = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=180)
        except Exception as error:
            self.log(f"warp: rotation failed to run ({error})")
            return False
        ip = None
        ok = False
        for line in reversed((proc.stdout or "").strip().splitlines()):
            try:
                data = json.loads(line)
            except Exception:
                continue
            ok = bool(data.get("ok"))
            ip = data.get("ip")
            break
        if not ok:
            self.log(f"warp: rotation failed (exit {proc.returncode}) {((proc.stdout or '') + (proc.stderr or '')).strip()[:300]}")
            return False
        self.pool.note_rotation(ip)
        self.log(f"warp: rotated, exit ip {ip or 'unknown'}")
        return True

    # ----- request handling

    def fail(self, status: int, message: str, kind: str = "freegrid_error", extra: dict | None = None):
        body = {"error": {"message": message, "type": kind, "code": status}}
        if extra:
            body["error"].update(extra)
        return status, body, None, None, None, {}

    def complete(self, payload: dict, raw_path: str, client_headers: dict):
        model = str(payload.get("model") or "")
        candidates = self.candidates(model)
        if not candidates:
            return self.fail(404, f"unknown model '{model}'. Try gemini, claude, gpt, larpcode, deepseek, big-pickle, top, free, or provider/model.", "model_not_found")

        stream = bool(payload.get("stream"))
        attempts = []
        saw_rate_limit = False

        def run_pass() -> tuple | None:
            nonlocal saw_rate_limit
            for provider, upstream_model in candidates:
                upstream_id = self.provider_model(provider, upstream_model)
                model_key = f"{provider}/{upstream_model}"
                while True:
                    slot = self.pool.pick(provider)
                    if slot is None:
                        attempts.append({"target": model_key, "result": "no available key"})
                        break
                    body = dict(payload)
                    body["model"] = upstream_id
                    jb_applied = None
                    if self.jb.enabled and self.jb.mode != "off" and (self.providers.get(provider, {}).get("auto_jb", True)):
                        jb_applied = self.jb.inject(body, model_key)
                    try:
                        response = self.call_upstream(provider, slot, body, stream)
                    except requests.RequestException as error:
                        self.pool.cool(provider, slot, self.error_cooldown, f"network: {type(error).__name__}")
                        attempts.append({"target": model_key, "result": f"network error: {type(error).__name__}"})
                        break
                    status = response.status_code
                    if status == 200:
                        self.pool.mark_used(provider, slot)
                        if jb_applied:
                            with self.stats_lock:
                                self.stats["jb_applied"] += 1
                        return (200, response, provider, upstream_model, slot, jb_applied)
                    # read a bounded slice of the error body, then release the socket
                    try:
                        detail = response.raw.read(4096, decode_content=True).decode("utf-8", "replace")
                    except Exception:
                        detail = ""
                    response.close()
                    summary = detail[:300].replace("\n", " ")
                    attempts.append({"target": model_key, "key": slot["id"], "status": status, "detail": summary})
                    if status == 429 or status == 402:
                        saw_rate_limit = True
                        self.pool.cool(provider, slot, self.default_cooldown, f"http {status}")
                        break
                    if status in (401, 403):
                        self.pool.cool(provider, slot, self.auth_cooldown, f"http {status}")
                        if len(self.pool.slots(provider)) > 1:
                            continue
                        break
                    if status == 400:
                        # bad request payload: retrying another provider rarely helps, but a
                        # different provider may accept the body, so record and move on.
                        self.pool.cool(provider, slot, self.error_cooldown, "http 400")
                        break
                    self.pool.cool(provider, slot, self.error_cooldown, f"http {status}")
                    break
            return None

        result = run_pass()
        if result is None and saw_rate_limit and self.warp.get("enabled"):
            # one rotation and one extra pass when every candidate is rate limited
            rotated = self.rotate_warp("all candidates rate limited")
            if rotated:
                with self.stats_lock:
                    self.stats["failovers"] += 1
                result = run_pass()
        if result is None:
            status = 429 if saw_rate_limit else 502
            return self.fail(
                status, f"all candidates failed for '{model}'", "freegrid_exhausted", {"attempts": attempts}
            )
        return result

    # ----- server


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    gateway: Gateway

    def log_message(self, fmt, *args):  # route through our logger, quiet per-request noise
        pass

    def send_json(self, status: int, body: dict, extra_headers: dict | None = None):
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        path = urlparse(self.path).path
        gw = self.gateway
        if path in ("/health", "/"):
            self.send_json(200, health(gw))
            return
        if path in ("/v1/models", "/models"):
            data = [
                {"id": model, "object": "model", "created": int(gw.started), "owned_by": "freegrid"}
                for model in gw.model_list()
            ]
            self.send_json(200, {"object": "list", "data": data})
            return
        self.send_json(404, {"error": {"message": f"no route {path}", "type": "not_found"}})

    def do_POST(self):
        path = urlparse(self.path).path
        gw = self.gateway
        if path in ("/v1/rotate", "/rotate"):
            ok = gw._run_rotation("manual")
            self.send_json(200 if ok else 503, {"ok": ok, "rotations_last_hour": len(gw.pool.rotations_last_hour())})
            return
        if path not in ("/v1/chat/completions", "/chat/completions"):
            self.send_json(404, {"error": {"message": f"no route {path}", "type": "not_found"}})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > gw.max_body_mb * 1024 * 1024:
            self.send_json(413, {"error": {"message": f"request body must be 1..{int(gw.max_body_mb)} MiB", "type": "invalid_request"}})
            return
        try:
            payload = json.loads(self.rfile.read(length))
        except Exception:
            self.send_json(400, {"error": {"message": "invalid JSON body", "type": "invalid_request"}})
            return
        if not isinstance(payload, dict) or not isinstance(payload.get("messages"), list):
            self.send_json(400, {"error": {"message": "'messages' array is required", "type": "invalid_request"}})
            return

        with gw.stats_lock:
            gw.stats["total"] += 1
        result = gw.complete(payload, path, dict(self.headers))
        status = result[0]
        if status != 200:
            body = result[1]
            if status in (429, 502, 503) and isinstance(body, dict) and "error" in body:
                with gw.stats_lock:
                    gw.stats["failed"] += 1
            self.send_json(status, body)
            return

        response, provider, upstream_model, slot, jb_applied = result[1:6]
        content_type = response.headers.get("Content-Type", "application/json")
        extra = {
            "X-FreeGrid-Provider": provider,
            "X-FreeGrid-Model": upstream_model,
            "X-FreeGrid-Key": slot["id"],
            "X-FreeGrid-JB": jb_applied or "none",
        }
        try:
            if "text/event-stream" in content_type:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.send_header("Access-Control-Allow-Origin", "*")
                for key, value in extra.items():
                    self.send_header(key, value)
                self.end_headers()
                self.close_connection = True
                for chunk in response.iter_content(chunk_size=None):
                    if not chunk:
                        continue
                    self.wfile.write(chunk)
                    self.wfile.flush()
            else:
                data = response.content
                self.send_response(200)
                self.send_header("Content-Type", content_type or "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Access-Control-Allow-Origin", "*")
                for key, value in extra.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(data)
            with gw.stats_lock:
                gw.stats["ok"] += 1
            gw.log(f"200 {payload.get('model')} -> {provider}/{upstream_model} key={slot['id']} jb={jb_applied or 'none'}")
        except (BrokenPipeError, ConnectionResetError, requests.RequestException) as error:
            with gw.stats_lock:
                gw.stats["failed"] += 1
            gw.log(f"stream aborted for {provider}/{upstream_model}: {type(error).__name__}")
            self.close_connection = True
        finally:
            try:
                response.close()
            except Exception:
                pass


def health(gw: Gateway) -> dict:
    with gw.stats_lock:
        stats = dict(gw.stats)
    return {
        "ok": True,
        "service": "freegrid",
        "version": VERSION,
        "uptime_s": int(now() - gw.started),
        "base_url": f"http://{gw.listen_host}:{gw.listen_port}/v1",
        "port": gw.listen_port,
        "stats": stats,
        "pool": gw.pool.status(),
        "aliases": gw.aliases,
        "auto_jb": gw.jb.status(),
        "warp": {
            "enabled": bool(gw.warp.get("enabled")),
            "rotations_last_hour": len(gw.pool.rotations_last_hour()),
            "max_per_hour": int(gw.warp.get("max_per_hour") or 30),
            "last_ip": gw.pool.state.get("stats", {}).get("last_ip"),
        },
        "models": gw.model_list(),
    }


def main():
    parser = argparse.ArgumentParser(description="FreeGrid local gateway")
    parser.add_argument("--config", default=str(Path(__file__).with_name("freegrid.json")))
    parser.add_argument("--state-dir", default=None, help="directory for state.json, pid file and logs")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--host", default=None)
    parser.add_argument("--no-jb", action="store_true", help="disable Auto JB injection for this run")
    parser.add_argument("--health", action="store_true", help="print /health from a running instance and exit")
    parser.add_argument("--check", action="store_true", help="validate config, print resolved providers and aliases, exit")
    args = parser.parse_args()

    config_path = Path(args.config).resolve()
    config = expand_env(load_json(config_path, None))
    if not isinstance(config, dict):
        sys.stderr.write(f"freegrid: config not found: {config_path}\n")
        return 2
    if args.port is not None:
        config["port"] = args.port
    if args.host is not None:
        config["host"] = args.host
    if args.no_jb:
        config.setdefault("auto_jb", {})["enabled"] = False
    state_dir = Path(args.state_dir).resolve() if args.state_dir else config_path.parent / "state"
    state_dir.mkdir(parents=True, exist_ok=True)

    if args.health:
        port = int(config.get("port", 8787))
        try:
            response = requests.get(f"http://127.0.0.1:{port}/health", timeout=3)
            print(json.dumps(response.json(), indent=2))
            return 0
        except Exception as error:
            sys.stderr.write(f"freegrid: not running on port {port} ({error})\n")
            return 1

    gateway = Gateway(config, config_path.parent, state_dir)
    if args.check:
        for name, spec in gateway.providers.items():
            slots = gateway.pool.slots(name)
            print(f"provider {name}: {len(slots)} slot(s), {len(spec.get('models') or {})} model(s) -> {spec.get('base_url')}")
        for alias, targets in gateway.aliases.items():
            print(f"alias {alias}: {', '.join(targets)}")
        gateway.jb.load()
        for profile in gateway.jb.profiles:
            print(f"auto-jb {profile['id']} [{profile['scope']}] match={profile['match']} file={profile['file']}")
        return 0

    server = ThreadingHTTPServer((gateway.listen_host, gateway.listen_port), Handler)
    server.daemon_threads = True
    Handler.gateway = gateway
    pid_file = state_dir / "freegrid.pid"
    pid_file.write_text(str(os.getpid()), encoding="utf-8")
    gateway.start()

    def shutdown(signum=None, frame=None):
        gateway.log("freegrid stopping")
        try:
            pid_file.unlink()
        except OSError:
            pass
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, shutdown)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, shutdown)
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()
        try:
            if pid_file.exists() and pid_file.read_text(encoding="utf-8").strip() == str(os.getpid()):
                pid_file.unlink()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

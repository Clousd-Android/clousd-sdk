"""CLOUSD API v1 client: cloud Android phones for people, scripts and AI agents.

    from clousd import Clousd
    c = Clousd()                          # CLOUSD_API_KEY from the environment
    run = c.run("Open Settings and tell me the Android version", device="dev_04f2")
    print(run.status, run.answer)         # completed  "Android 15"

    phone = c.device("dev_04f2")          # or drive the screen yourself
    png = phone.screenshot()
    phone.tap_text("Wi-Fi")

Every call is a plain HTTPS request to https://api.clousd.com/v1 with `Authorization: Bearer cl_live_…`.
A task (`run`) is done on the phone by Clousd's own agent; follow it with `run.events()` or `run.wait()`.
Long device operations (start, stop, restart, reset) return a Job; `wait=True` or `job.wait()` polls it.
"""
from __future__ import annotations

import base64
import os
import re
import struct
import time
import json as _json
import uuid
from typing import Any, Dict, Iterator, List, Optional
from urllib.parse import quote

import requests

DEFAULT_URL = "https://api.clousd.com/v1"


class ClousdError(Exception):
    """An API error: HTTP status, the short error code and the human message from the server."""

    def __init__(self, status: int, error: str, message: str = ""):
        super().__init__(f"{status} {error}: {message}" if message else f"{status} {error}")
        self.status, self.error, self.message = status, error, message


_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _id(value: Any, what: str = "id") -> str:
    """A name or an id as one path segment. 17.12.2026: values went into the address as they were, so a device called
    "dev_1/reset#" turned stop() into a reset and "dev_1?forever=1" turned a delete to Trash into a delete for good."""
    v = str(value)
    if not _ID_RE.fullmatch(v):
        raise ValueError(f"{what}: letters, digits, _ and - (up to 64), got {v[:80]!r}")
    return quote(v, safe="")


# 17.12.2026: POSTs that may be sent again after a dropped connection - they only read, or end in the same state
_READ_OPS = ("screen_text", "find_text", "wait_text", "installed", "clipboard_get", "notifications", "app_info", "crashes", "health")


def _not_sent(e: Exception) -> bool:
    """The connection was never made, so the server has not seen the request."""
    if isinstance(e, requests.ConnectTimeout):
        return True
    seen = 0
    x: Any = e
    while x is not None and seen < 6:
        if type(x).__name__ in ("NewConnectionError", "ConnectTimeoutError", "NameResolutionError"):
            return True
        x = getattr(x, "reason", None) or (x.args[0] if getattr(x, "args", None) and isinstance(x.args[0], Exception) else None)
        seen += 1
    return False


class Clousd:
    """Account-level client. `api_key` defaults to $CLOUSD_API_KEY, `base_url` to $CLOUSD_API_URL."""

    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None, timeout: float = 60.0,
                 retry_wait: float = 60.0):
        """`retry_wait` - the longest time in seconds one call may spend waiting to retry (429, dropped connection)."""
        self.api_key = api_key or os.environ.get("CLOUSD_API_KEY", "")
        if not self.api_key:
            raise ValueError("no API key: pass api_key= or set CLOUSD_API_KEY (Settings → API keys in the dashboard)")
        self.base_url = (base_url or os.environ.get("CLOUSD_API_URL") or DEFAULT_URL).rstrip("/")
        self.timeout = timeout
        self.retry_wait = retry_wait
        self._http = requests.Session()
        self._http.headers.update({"Authorization": "Bearer " + self.api_key, "User-Agent": "clousd-python/1.0"})

    # -- transport ---------------------------------------------------------------------------------------------
    def request(self, method: str, path: str, json: Any = None, params: Any = None,
                timeout: Optional[float] = None, raw: bool = False, headers: Optional[Dict[str, str]] = None,
                files: Any = None, again: bool = False) -> Any:
        """One API call. Retries politely on 429 (60 requests a minute per key) and on a dropped connection. A POST whose
        answer was lost is sent again only when that cannot do the work twice: it carries an idempotency key, the connection
        was never made, or the caller says so (`again=True`).
        `files` - a multipart upload, {"file": (name, open file)}; the file is rewound before every attempt."""
        url = self.base_url + "/" + path.lstrip("/")
        again = again or method.upper() != "POST" or "Idempotency-Key" in (headers or {}) or (isinstance(json, dict) and bool(json.get("idempotency_key")))
        slept = 0.0

        def pause(sec: float) -> bool:   # False - the time for retries is over
            nonlocal slept
            if slept + sec > self.retry_wait:
                return False
            slept += sec
            time.sleep(sec)
            return True

        for attempt in range(5):
            for f in (files or {}).values():
                fo = f[1] if isinstance(f, tuple) else f
                if hasattr(fo, "seek"):
                    fo.seek(0)
            try:
                r = self._http.request(method, url, json=json, params=params, timeout=timeout or self.timeout, headers=headers, files=files)
            except requests.ConnectionError as e:
                if attempt == 4 or not (again or _not_sent(e)) or not pause(1 + attempt):
                    raise
                continue
            if r.status_code == 429 and attempt < 4:
                ra = r.headers.get("Retry-After")
                if pause(float(ra) if ra and ra.replace(".", "", 1).isdigit() else min(2 ** (attempt + 1), 30)):
                    continue
            if r.status_code >= 400:
                try:
                    body = r.json()
                    raise ClousdError(r.status_code, str(body.get("error", "error")), str(body.get("message", "")))
                except ValueError:
                    raise ClousdError(r.status_code, "error", r.text.strip()[:300]) from None
            if raw:
                return r.content
            return r.json() if r.content else {}
        raise ClousdError(429, "rate_limited", "too many requests")

    def __repr__(self) -> str:   # never shows the key
        return f"<Clousd {self.base_url}>"

    # -- account -----------------------------------------------------------------------------------------------
    def devices(self) -> List["Device"]:
        """Devices this key can see."""
        return [Device(self, d["name"], d) for d in self.request("GET", "devices").get("devices", [])]

    def device(self, name: str) -> "Device":
        """A handle to one device (no request is made until you use it)."""
        return Device(self, name)

    def find(self, label: str) -> "Device":
        """A device by the name people see in the dashboard ("Anna IG", "Phone #3", case-insensitive), its number or
        its API name. Raises ClousdError 404 when nothing matches."""
        want = str(label).strip().lower().lstrip("#")
        for d in self.devices():
            if want in (d.name.lower(), str(d.data.get("label") or "").lower(), str(d.data.get("number") or "")):
                return d
        raise ClousdError(404, "no_such_device", f"no device named {label!r}")

    def trash(self) -> List[Dict[str, Any]]:
        """Devices in Trash: deleted phones kept for 14 days (stopped, not billed). Each has name, label, android, deleted_at,
        purge_at, reason (user / api / stopped / expired) and ready (true once the copy is safe in storage)."""
        return self.request("GET", "trash").get("trash", [])

    def restore(self, device: Any) -> Dict[str, Any]:
        """Bring a device back from Trash. It returns stopped, with its apps and data; start it as usual."""
        name = device.name if isinstance(device, Device) else str(device)
        return self.request("POST", f"trash/{_id(name, 'device')}/restore")

    def create_device(self, android: str = "14", network: Optional[Dict[str, Any]] = None, plan: str = "metered",
                      idempotency_key: Optional[str] = None, region: Optional[str] = None, burner: bool = False,
                      label: str = "", wait: bool = True, timeout: float = 600, kind: str = "cloud",
                      country: Optional[str] = None) -> "Device":
        """Create one device on this account (creating is free; it runs pay as you go by the minute from the balance,
        paid exits metered per GB). `android` - a version from android_versions(), e.g. "14". `network` like {"type": "residential", "country": "US"} or {"type": "byo", "url": "socks5://…"} (none = a Clousd
        residential exit in the account's country);
        `label` - the name in the dashboard (empty = "Phone #N"); `idempotency_key` - a retry with the same key within
        10 minutes is not charged twice (one is generated if not given). With wait=True returns once the device is running.
        kind="physical" rents a physical phone instead, where the account has them: pass `country` (ISO-2, the country of
        its internet); the price of the period is charged from the balance at once and `android` is not chosen. When no
        phone is free at that moment the order is paid and waits: the returned device has state "pending" and no name yet,
        and the phone appears in devices() by itself (usually within half an hour)."""
        if kind == "physical":
            cc = str(country or region or "").strip().upper()
            if len(cc) != 2 or not cc.isalpha():
                raise ValueError("country: two letters such as \"US\" for kind=\"physical\"")
            body = {"kind": "physical", "country": cc, "idempotency_key": idempotency_key or uuid.uuid4().hex}
            if label:
                body["label"] = label
            r = self.request("POST", "devices", json=body, timeout=120)
            if not r.get("name"):   # paid, the phone is still being prepared: it appears in devices() by itself
                return Device(self, "", {"name": "", "state": "pending", "kind": "physical", "ext_id": r.get("ext_id", ""),
                                         "message": r.get("message", ""), "charged_cents": r.get("charged_cents")})
            d = Device(self, r["name"], {"name": r["name"], "state": r.get("state", "starting"), "kind": "physical",
                                         "ext_id": r.get("ext_id", ""), "charged_cents": r.get("charged_cents"), "paid_until": r.get("paid_until", "")})
            if wait:
                self._wait_started(d, timeout)
            return d
        if kind not in ("cloud", ""):
            raise ValueError(f"kind: \"cloud\" or \"physical\", got {kind!r}")
        body: Dict[str, Any] = {"plan": plan, "burner": burner, "idempotency_key": idempotency_key or uuid.uuid4().hex}
        if network:
            body["network"] = network
        a = str(android).strip().lower().replace("android", "").strip()
        if not a.isdigit():
            raise ValueError(f"android: a version number such as \"14\", got {android!r}")
        body["android"] = a
        if region:
            body["region"] = region
        if label:
            body["label"] = label
        r = self.request("POST", "devices", json=body, timeout=90)
        d = Device(self, r["name"], {"name": r["name"], "state": r.get("state", "starting"), "ext_id": r.get("ext_id", ""),
                                     "android": r.get("android", a), "network": r.get("network") or network or {}})
        if wait:
            self._wait_started(d, timeout)
        return d

    def _wait_started(self, d: "Device", timeout: float) -> None:
        """Wait until a new device has left "starting". In its first seconds the API may not know the device yet (404):
        that is still starting, not an error."""
        made = dict(d.data)
        end = time.time() + timeout
        while time.time() < end:
            try:
                if d.refresh().get("state") not in ("starting", ""):
                    break
            except ClousdError as e:
                if e.status != 404 or time.time() > end - timeout + 180:
                    raise
                d.data = dict(made)
            time.sleep(5)
        for k in ("ext_id", "kind", "charged_cents", "paid_until"):
            if made.get(k) and not d.data.get(k):
                d.data[k] = made[k]

    def job(self, job_id: str) -> "Job":
        return Job(self, self.request("GET", f"jobs/{_id(job_id, 'job')}").get("job", {"id": job_id}))

    def balance(self) -> Dict[str, Any]:
        """The account's money: balance, spend_per_day (running per-minute phones + proxy traffic of the last 24 hours),
        runs_out_in_hours, monthly renewals within 7 days, prices, top_up link and ready warnings to show the user.
        Check it before starting phones or long runs."""
        return self.request("GET", "balance")

    def usage(self) -> Dict[str, Any]:
        return self.request("GET", "usage")

    def network_options(self) -> Dict[str, Any]:
        """What can be chosen when creating a device right now: {types, countries:[{code,name}], plans}."""
        return self.request("GET", "network/options")

    def android_versions(self) -> List[str]:
        """Android versions you can create devices on, e.g. ["12", "13", "14", "15", "16", "17"]."""
        return [str(v) for v in self.request("GET", "android").get("android", [])]

    # -- tasks: a goal in plain words, done on the phone by Clousd's agent ------------------------------------------
    def run(self, task: str, device: Any = None, devices: Optional[List[Any]] = None,
            credentials: Optional[List[Any]] = None, output_schema: Optional[Dict[str, Any]] = None,
            mode: str = "auto", max_steps: Optional[int] = None, timeout: Optional[int] = None,
            options: Optional[Dict[str, Any]] = None, idempotency_key: Optional[str] = None,
            files: Optional[List[Any]] = None,
            wait: bool = False, wait_timeout: float = 1800) -> "Run":
        """Give one phone (`device`) or several (`devices`, up to 32 - one run each, all started at once) a task in plain
        words: "open Settings and tell me the Android version", "sign in to the app with the saved login". Clousd's agent
        looks at the screen, acts, and finishes with an answer.

        credentials: saved logins to use, as {"package": ..., "name": ...} dicts or credential dicts from credentials();
            their values are typed on the phone without the model or you seeing them.
        output_schema: a JSON Schema; the answer also comes back as `run.structured_output` in that shape.
        mode: "auto" (default) - the agent does not stop to ask; "ask" - it asks before risky steps (`run.card`, answer it).
        max_steps / timeout (seconds) / options: limits and the rest of the options (reasoning, vision, recording...).
        idempotency_key: a retry with the same key and body returns the same run instead of starting a new one.
        files: library files for the task (ids from media() / upload_media(), up to 8): they are placed on the phone before the
            first step - photos and videos in the gallery, documents in Downloads, apks installed - and the agent is told where.
        Returns a Run right away (status queued / running); `wait=True` returns when it has finished."""
        body: Dict[str, Any] = {"task": task, "model": {"provider": "clousd"}, "source": "sdk"}
        if devices:
            body["devices"] = _names(devices)
        if device is not None:
            body["device"] = device.name if isinstance(device, Device) else str(device)
        opts: Dict[str, Any] = dict(options or {})
        opts["mode"] = mode
        if max_steps:
            opts["max_steps"] = int(max_steps)
        if timeout:
            opts["timeout"] = int(timeout)
        if output_schema:
            opts["output_schema"] = output_schema
        body["options"] = opts
        if credentials:
            body["credentials"] = [{"package": str(x.get("package", "")), "name": str(x.get("name", ""))} for x in credentials]
        if files:
            body["files"] = [int(f["id"]) if isinstance(f, dict) else int(f) for f in files]
        # 17.12.2026: always a key of our own - without it a dropped connection started the same task twice
        headers = {"Idempotency-Key": idempotency_key or uuid.uuid4().hex}
        r = self.request("POST", "runs", json=body, timeout=90, headers=headers)
        run = Run(self, r.get("run", {}), r.get("runs"))
        return run.wait(wait_timeout) if wait else run

    def runs(self, status: str = "", device: Any = None, since: str = "", limit: int = 50) -> List["Run"]:
        """Recent runs of this key, newest first. status: queued | running | paused | completed | failed | cancelled;
        since: RFC 3339 time."""
        params: Dict[str, Any] = {"limit": int(limit)}
        if status:
            params["status"] = status
        if device is not None:
            params["device"] = device.name if isinstance(device, Device) else str(device)
        if since:
            params["since"] = since
        return [Run(self, x) for x in self.request("GET", "runs", params=params).get("runs", [])]

    def get_run(self, run_id: str) -> "Run":
        return Run(self, self.request("GET", f"runs/{_id(run_id, 'run')}").get("run", {"id": run_id}))

    # -- schedules: a task that runs by itself on days of the week ---------------------------------------------------
    def schedules(self) -> List[Dict[str, Any]]:
        """Schedules of this key: id, name, phones, task, at (HH:MM), days (1 = Monday … 7; empty = every day), tz,
        enabled, last_run and last_runs (ids of the runs it started last time)."""
        return self.request("GET", "schedules").get("schedules", [])

    def add_schedule(self, task: str, devices: List[Any], at: str = "", days: Optional[List[int]] = None, tz: str = "UTC",
                     name: str = "", credentials: Optional[List[Any]] = None,
                     options: Optional[Dict[str, Any]] = None, every: str = "day", trigger: str = "",
                     more: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """Run `task` on `devices` at `at` (HH:MM in time zone `tz`, e.g. "Europe/Berlin") on `days` (1-7, empty = every
        day). every="hour" runs it every hour at the minute of `at`. trigger="api" never runs by time - start it with
        run_schedule(). `more` adds other times to the same task: [{"at": "18:00", "days": [6, 7]}, {"at": "00:30", "every":
        "hour"}]. Each firing starts runs like run(); find them with runs() or the schedule's last_runs."""
        body: Dict[str, Any] = {"name": name or task[:60], "phones": _names(devices), "task": task, "at": at,
                                "days": list(days or []), "tz": tz, "model": {"provider": "clousd"},
                                "options": dict(options or {}), "every": every, "trigger": trigger,
                                "more": list(more or [])}
        if credentials:
            body["credentials"] = [{"package": str(x.get("package", "")), "name": str(x.get("name", ""))} for x in credentials]
        return self.request("POST", "schedules", json=body).get("schedule", {})

    def toggle_schedule(self, schedule_id: str) -> Dict[str, Any]:
        """Pause a schedule or turn it back on."""
        return self.request("POST", f"schedules/{_id(schedule_id, 'schedule')}/toggle", json={})

    def delete_schedule(self, schedule_id: str) -> Dict[str, Any]:
        return self.request("POST", f"schedules/{_id(schedule_id, 'schedule')}/delete", json={})

    def run_schedule(self, schedule_id: str) -> List[str]:
        """Start a schedule now (the only way for trigger="api"); returns the ids of the runs it started."""
        return self.request("POST", f"schedules/{_id(schedule_id, 'schedule')}/run", json={}).get("runs", [])

    # -- network exits: proxies of the account ------------------------------------------------------------------
    def proxies(self) -> List[Dict[str, Any]]:
        """Your own proxies and Clousd exits of the account: id, source (own | clousd), type, country, address (no
        password), check, rotatable, devices (which phones use it). Same list as the dashboard's Network page."""
        return self.request("GET", "proxies").get("proxies", [])

    def add_proxy(self, proxy: str = "", type: str = "", country: str = "", ip_type: str = "static",
                  rotate_url: str = "", name: str = "", group: str = "") -> Dict[str, Any]:
        """Add your own proxy (`proxy` as host:port:user:pass, user:pass@host:port or socks5://...; it is checked at once)
        or a Clousd exit (`type` residential | mobile | isp | datacenter + `country`, paid per GB). Returns {proxy, check}."""
        body: Dict[str, Any] = {"name": name, "group": group}
        if proxy:
            body.update(proxy=proxy, ip_type=ip_type, rotate_url=rotate_url)
        else:
            body.update(type=type, country=country)
        return self.request("POST", "proxies", json=body, timeout=120)

    def check_proxy(self, proxy_id: int) -> Dict[str, Any]:
        return self.request("POST", f"proxies/{int(proxy_id)}/check", json={}, timeout=60)

    def bind_proxy(self, proxy_id: int, devices: List[Any]) -> Dict[str, Any]:
        """Put devices on this proxy (time zone, locale and SIM follow the exit; a minute or two). Stopped devices get it
        when they start."""
        return self.request("POST", f"proxies/{int(proxy_id)}/bind", json={"devices": _names(devices)}, timeout=90)

    def unbind_proxy(self, devices: List[Any]) -> Dict[str, Any]:
        """Take devices off their proxy. A device without a proxy has no internet until you bind one."""
        return self.request("POST", "proxies/unbind", json={"devices": _names(devices)}, timeout=90)

    def rotate_proxy(self, proxy_id: int) -> Dict[str, Any]:
        """New IP: your proxy's rotation link, or a new session of a Clousd exit, for every running device on it."""
        return self.request("POST", f"proxies/{int(proxy_id)}/rotate", json={}, timeout=120)

    def delete_proxy(self, proxy_id: int) -> Dict[str, Any]:
        return self.request("DELETE", f"proxies/{int(proxy_id)}")

    # -- saved logins: typed on the phone during a run, never shown --------------------------------------------------
    def credentials(self, package: str = "") -> List[Dict[str, Any]]:
        """Saved logins (Tasks → Sign-in in the dashboard): id, package, name and which fields are set (username, email,
        password, phone, totp, token, backup). Values never leave Clousd - pass a login to run(credentials=[...])."""
        return self.request("GET", "credentials", params={"package": package} if package else None).get("credentials", [])

    def add_credential(self, package: str, name: str, fields: Dict[str, str]) -> Dict[str, Any]:
        """Save a login for an app: fields like {"username": "anna", "password": "...", "totp": "otpauth://... or the secret"}."""
        return self.request("POST", "credentials", json={"package": package, "name": name, "fields": fields}).get("credential", {})

    def set_credential_field(self, credential_id: int, type: str, value: str) -> Dict[str, Any]:
        return self.request("POST", f"credentials/{int(credential_id)}/fields", json={"type": type, "value": value}).get("credential", {})

    def delete_credential_field(self, credential_id: int, type: str) -> Dict[str, Any]:
        return self.request("DELETE", f"credentials/{int(credential_id)}/fields/{_id(type, 'type')}")

    def delete_credential(self, credential_id: int) -> Dict[str, Any]:
        return self.request("DELETE", f"credentials/{int(credential_id)}")

    # -- webhooks: Clousd calls your server when a task ends or a phone has a problem -------------------------------
    def webhooks(self) -> Dict[str, Any]:
        """{webhooks: [id, url, events, description, enabled, last…], events: the event names you can subscribe to}."""
        return self.request("GET", "webhooks")

    def add_webhook(self, url: str, events: Optional[List[str]] = None, description: str = "") -> Dict[str, Any]:
        """Subscribe an https URL (empty events = all). Returns {webhook, secret}: keep the secret - it is shown once and
        signs every delivery (header X-Clousd-Signature: t=<time>,v1=HMAC-SHA256(secret, "<time>.<body>"))."""
        return self.request("POST", "webhooks", json={"url": url, "events": list(events or []), "description": description})

    def rotate_webhook_secret(self, webhook_id: str) -> Dict[str, Any]:
        return self.request("POST", f"webhooks/{_id(webhook_id, 'webhook')}/rotate", json={})

    def toggle_webhook(self, webhook_id: str) -> Dict[str, Any]:
        return self.request("POST", f"webhooks/{_id(webhook_id, 'webhook')}/toggle", json={})

    def test_webhook(self, webhook_id: str) -> Dict[str, Any]:
        """Send a test event now: {ok, status, ms, error}."""
        return self.request("POST", f"webhooks/{_id(webhook_id, 'webhook')}/test", json={}, timeout=30)

    def webhook_deliveries(self, webhook_id: str) -> List[Dict[str, Any]]:
        return self.request("GET", f"webhooks/{_id(webhook_id, 'webhook')}/deliveries").get("deliveries", [])

    def delete_webhook(self, webhook_id: str) -> Dict[str, Any]:
        return self.request("DELETE", f"webhooks/{_id(webhook_id, 'webhook')}")

    # -- media library ------------------------------------------------------------------------------------------
    def media(self, kind: str = "") -> List[Dict[str, Any]]:
        """The Library (dashboard → Library): id, kind (image | video | doc | apk), title, name, size, folder.
        Pass ids to run(files=[...]) to put files on the phone for a task."""
        return self.request("GET", "media", params={"kind": kind} if kind else None).get("media", [])

    def upload_media(self, data: Any, name: str = "", folder: Optional[int] = None) -> Dict[str, Any]:
        """Add a file to the Library: `data` is a file path (sent as a file - photo 25 MB, video 200 MB, document 50 MB,
        apk 600 MB) or bytes (up to 50 MB); `name` keeps the extension - photo (.jpg .png .webp .heic), video (.mp4 .mov),
        document (.pdf .txt .csv .md .json .docx .xlsx .zip) or .apk."""
        import base64
        import os
        if isinstance(data, (str, os.PathLike)):
            name = name or os.path.basename(str(data))
            with open(data, "rb") as f:
                return self._upload_form("media", name, f, {"folder": str(int(folder))} if folder else {}).get("media", {})
        body: Dict[str, Any] = {"name": name, "data_b64": base64.b64encode(data).decode()}
        if folder:
            body["folder"] = int(folder)
        return self.request("POST", "media", json=body, timeout=180).get("media", {})

    def _upload_form(self, path: str, name: str, f: Any, form: Dict[str, str]) -> Dict[str, Any]:
        files = {k: (None, v) for k, v in form.items()}
        files["file"] = (name, f)
        return self.request("POST", path, files=files, timeout=1800, again=True)

    # -- your apps (APKs you uploaded; there is no catalog of other people's apps) ------------------------------
    def apps(self) -> List[Dict[str, Any]]:
        """Your apps: the APKs you uploaded - [{id, name, size, package, version, created}]."""
        return self.request("GET", "apps").get("apps", [])

    def upload_app(self, path: str) -> Dict[str, Any]:
        """Upload your APK once (up to 600 MB) and get its id; install it later with install_app(). The file is checked
        first - a real Android app, 64-bit ARM code, not a root or system tool - and refused with the reason otherwise."""
        import os
        with open(path, "rb") as f:
            return self.request("POST", "apps", files={"file": (os.path.basename(str(path)), f)}, timeout=1800, again=True).get("app", {})

    def install_app(self, app_id: int, devices: List[Any]) -> Dict[str, Any]:
        """Install one of your apps on running phones; per phone {ok, job} (follow with job()) or {ok: False, message}."""
        return self.request("POST", f"apps/{int(app_id)}/install", json={"devices": _names(devices)}, timeout=120).get("installs", {})

    def delete_app(self, app_id: int) -> None:
        """Delete the APK from your storage (phones keep what is installed)."""
        self.request("DELETE", f"apps/{int(app_id)}")

    def send_media(self, ids: List[int], devices: List[Any]) -> Dict[str, Any]:
        """Copy library files into the phones' galleries, as if taken by that phone (EXIF of the model, local time, place)."""
        return self.request("POST", "media/send", json={"ids": [int(i) for i in ids], "devices": _names(devices)}, timeout=120)

    def camera_picture(self, device: Any, media_id: Optional[int] = None, mode: str = "scan", off: bool = False) -> Dict[str, Any]:
        """Show a Library picture to the phone's camera instead of its usual scene - to scan a QR code or show a photo in an app.
        mode: scan (picture in the middle, best for QR codes) | fit | fill. off=True removes it; with neither media_id nor off
        it returns what the camera shows now."""
        body: Dict[str, Any] = {"device": _names([device])[0]}
        if off:
            body["off"] = True
        elif media_id:
            body.update({"id": int(media_id), "mode": mode})
        return self.request("POST", "media/camera", json=body, timeout=120)

    def _job(self, resp: Dict[str, Any], wait: bool, timeout: float) -> "Job":
        job = Job(self, resp.get("job") or {"state": "done", "output": resp.get("output", "")})
        return job.wait(timeout) if wait else job


def _names(devices: List[Any]) -> List[str]:
    return [d.name if isinstance(d, Device) else str(d) for d in devices]


class Job:
    """A long operation. `state` is running, done or failed."""

    def __init__(self, client: Clousd, data: Dict[str, Any]):
        self.client, self.data = client, data

    id = property(lambda self: self.data.get("id", ""))
    state = property(lambda self: self.data.get("state", ""))
    output = property(lambda self: self.data.get("output", ""))

    def refresh(self) -> "Job":
        if self.id:
            self.data = self.client.request("GET", f"jobs/{_id(self.id, 'job')}").get("job", self.data)
        return self

    def wait(self, timeout: float = 900, every: float = 3.0, raise_on_fail: bool = True) -> "Job":
        """Poll until the job finishes; raises ClousdError if it ran out of time, or failed (unless raise_on_fail=False)."""
        end = time.time() + timeout
        while self.state == "running" and self.id:
            if time.time() > end:
                raise ClousdError(408, "timeout", f"job {self.id} still running after {int(timeout)} s")
            time.sleep(every)
            self.refresh()
        if self.state == "failed" and raise_on_fail:
            raise ClousdError(500, "job_failed", self.output.strip()[-500:])
        return self

    def __repr__(self) -> str:
        return f"<Job {self.id} {self.state}>"


class Run:
    """A task on a phone. `status`: queued, running, paused (waiting for an answer, see `card`), completed, failed,
    cancelled. A run on several phones is a parent: `children` are the runs of each phone."""

    DONE = ("completed", "failed", "cancelled")

    def __init__(self, client: Clousd, data: Dict[str, Any], children: Optional[List[Dict[str, Any]]] = None):
        self.client, self.data = client, data or {}
        self._kids = [Run(client, k) for k in children if k.get("id")] if children else None

    id = property(lambda self: self.data.get("id", ""))
    status = property(lambda self: self.data.get("status", ""))
    device = property(lambda self: self.data.get("device", ""))
    answer = property(lambda self: self.data.get("answer", ""))
    error = property(lambda self: self.data.get("error", ""))
    card = property(lambda self: self.data.get("card"))
    structured_output = property(lambda self: self.data.get("structured_output"))
    done = property(lambda self: self.status in Run.DONE)

    @property
    def children(self) -> List["Run"]:
        if self._kids is None:
            self._kids = [Run(self.client, {"id": i}) for i in self.data.get("children") or []]
        return self._kids

    def refresh(self) -> "Run":
        if self.id:
            self.data = self.client.request("GET", f"runs/{_id(self.id, 'run')}").get("run", self.data)
        return self

    def wait(self, timeout: float = 1800, every: float = 3.0) -> "Run":
        """Poll until the run has finished (a parent - until every phone has). A paused run waits for answer(); this
        returns as soon as it pauses so you can answer the card, then call wait() again."""
        end = time.time() + timeout
        self.refresh()
        while not self.done and self.status != "paused":
            if time.time() > end:
                raise ClousdError(408, "timeout", f"run {self.id} still {self.status} after {int(timeout)} s")
            time.sleep(every)
            self.refresh()
        if self.data.get("children"):
            self._kids = [Run(self.client, {"id": i}).refresh() for i in self.data["children"]]
        return self

    def events(self, since: int = 0) -> Iterator[Dict[str, Any]]:
        """Live events of a one-phone run, as they happen: {n, event, data} with event status | step | plan | card |
        answer | message | log | end. Ends after `end` (the run has finished). Start from `since` to resume."""
        url = self.client.base_url + f"/runs/{_id(self.id, 'run')}/events"
        last = since
        for attempt in range(20):
            try:
                with self.client._http.get(url, params={"since": last}, stream=True, timeout=(15, 60)) as r:
                    if r.status_code >= 400:
                        raise ClousdError(r.status_code, "error", r.text.strip()[:300])
                    ev: Dict[str, Any] = {}
                    for line in r.iter_lines(decode_unicode=True):
                        if line is None:
                            continue
                        if line == "":
                            if "event" in ev:
                                try:
                                    ev["data"] = _json.loads(ev.get("data") or "null")
                                except ValueError:
                                    pass
                                last = max(last, int(ev.get("n") or last))
                                yield ev
                                if ev["event"] == "end":
                                    return
                            ev = {}
                            continue
                        if line.startswith(":"):
                            continue
                        k, _, v = line.partition(":")
                        v = v[1:] if v.startswith(" ") else v
                        if k == "id":
                            ev["n"] = int(v) if v.isdigit() else v
                        elif k == "event":
                            ev["event"] = v
                        elif k == "data":
                            ev["data"] = (ev.get("data", "") + "\n" + v) if "data" in ev else v
                if self.refresh().done:
                    return
            except requests.RequestException:
                if attempt == 19:
                    raise
                time.sleep(min(2 + attempt, 10))

    def trajectory(self) -> List[Dict[str, Any]]:
        """Every step: goal, action, result and whether a screenshot was kept (step_image(n))."""
        return self.client.request("GET", f"runs/{_id(self.id, 'run')}/trajectory").get("steps", [])

    def step_image(self, n: int) -> bytes:
        return self.client.request("GET", f"runs/{_id(self.id, 'run')}/steps/{int(n)}.jpg", raw=True)

    def reply(self, answer: Optional[str] = None, allow: Optional[bool] = None) -> "Run":
        """Answer the run's card: a question (`answer` - text or one of card["options"]) or a permission (`allow`)."""
        card = self.card or self.refresh().card
        if not card:
            raise ClousdError(409, "no_card", "the run is not waiting for an answer")
        body: Dict[str, Any] = {"card": card.get("id", "")}
        if allow is not None:
            body["allow" if allow else "decline"] = True
        else:
            body["answer"] = answer or ""
        self.client.request("POST", f"runs/{_id(self.id, 'run')}/answer", json=body)
        return self.refresh()

    def message(self, text: str) -> "Run":
        """Tell the running agent something; it reads it before its next step."""
        self.client.request("POST", f"runs/{_id(self.id, 'run')}/message", json={"text": text})
        return self

    def cancel(self) -> "Run":
        self.client.request("POST", f"runs/{_id(self.id, 'run')}/cancel", json={})
        return self.refresh()

    def __repr__(self) -> str:
        return f"<Run {self.id} {self.status}>"


class Device:
    """One cloud phone. Coordinates are device pixels (see `size()`)."""

    def __init__(self, client: Clousd, name: str, data: Optional[Dict[str, Any]] = None):
        self.client, self.name, self.data = client, name, data or {}
        self._size: Optional[tuple] = None

    def _p(self, sub: str = "") -> str:
        return f"devices/{_id(self.name, 'device')}" + ("/" + sub if sub else "")

    # -- state -------------------------------------------------------------------------------------------------
    def refresh(self) -> Dict[str, Any]:
        self.data = self.client.request("GET", self._p()).get("device", {})
        return self.data

    @property
    def kind(self) -> str:
        """"cloud" or "physical". A physical phone stays on: stop() and ADB do not apply to it, reset() erases everything
        on it and keeps the rental, set_network("residential", country=...) changes its internet, and delete() returns it (everything on it is
        erased)."""
        return str(self.data.get("kind") or "cloud")

    @property
    def state(self) -> str:
        return (self.data or self.refresh()).get("state", "")

    def start(self, wait: bool = True, timeout: float = 900) -> Job:
        return self.client._job(self.client.request("POST", self._p("start"), again=True), wait, timeout)

    def stop(self, wait: bool = True, timeout: float = 300) -> Job:
        return self.client._job(self.client.request("POST", self._p("stop"), again=True), wait, timeout)

    def restart(self, wait: bool = True, timeout: float = 900) -> Job:
        return self.client._job(self.client.request("POST", self._p("restart")), wait, timeout)

    def reset(self, wait: bool = True, timeout: float = 900) -> Job:
        """Reset to a fresh state: apps and data are wiped, the phone comes back like new (same Android version).
        Works in any state: a running phone restarts clean, a stopped one is wiped and starts clean next time."""
        return self.client._job(self.client.request("POST", self._p("reset")), wait, timeout)

    def delete(self, forever: bool = False) -> Dict[str, Any]:
        """Delete the phone. By default it moves to Trash for 14 days (stopped, not billed, apps and data kept) and
        `Clousd.restore()` brings it back; `forever=True` wipes it with all its data at once and cannot be undone.
        On an account that has never paid the phone is always deleted at once."""
        return self.client.request("DELETE", self._p(), params={"forever": "1"} if forever else None)

    def logs(self, lines: int = 60) -> Any:
        """Recent logcat lines: {lines: [...]} (the last `lines`, up to 2000)."""
        return self.client.request("GET", self._p("logs"), params={"lines": int(lines)})

    # -- look --------------------------------------------------------------------------------------------------
    def screenshot(self, width: Optional[int] = None) -> bytes:
        """The screen as PNG (full size) or, with `width`, a smaller JPEG."""
        return self.client.request("GET", self._p("screenshot"), params={"w": width} if width else None, raw=True)

    def size(self) -> tuple:
        """Screen size in device pixels, read from a full-size screenshot once."""
        if not self._size:
            png = self.screenshot()
            if png[:8] == b"\x89PNG\r\n\x1a\n":
                self._size = struct.unpack(">II", png[16:24])
            else:
                self._size = (1080, 2400)
        return self._size

    def observe(self, width: int = 540, ui: bool = True) -> Dict[str, Any]:
        """One fresh look at the phone: {seq, screen:{w,h}, image:{w,h,format,data}, image_bytes, package, activity,
        ui:[{text, desc, id, class, b:[x1,y1,x2,y2], click, scroll, focused, ...}], ui_error}.
        Coordinates in `ui` are phone pixels. `width` is a maximum: the image is shrunk by a whole factor, its real
        width is image.w (scale to the phone = screen.w / image.w). Pass `seq` to act() so an action on a screen that
        has changed since is refused (409 stale) instead of landing in the wrong place."""
        d = self.client.request("GET", self._p("observe"), params={"w": width, "ui": 1 if ui else 0}, timeout=90)
        d["image_bytes"] = base64.b64decode(d.get("image", {}).get("data", "") or b"")
        if d.get("screen"):
            self._size = (d["screen"]["w"], d["screen"]["h"])
        return d

    def act(self, op: str, settle: bool = True, seq: Optional[int] = None, **kw: Any) -> Dict[str, Any]:
        """Do one action (same ops as `action`) and, with settle, wait until the screen stops changing (up to 5 s).
        Returns {ok, output, seq, settled, changed, waited_ms}: changed=False means the screen did not change at all
        (the action probably missed). With `seq` from observe() raises ClousdError 409 "stale" and does nothing if the
        screen changed since (another observe or act happened)."""
        body = {"op": op, "settle": settle, **kw}
        if seq is not None:
            body["seq"] = seq
        return self.client.request("POST", self._p("act"), json=body, timeout=(kw.get("ms", 0) / 1000 + 90))

    def screen_text(self) -> List[str]:
        """All texts on the screen (buttons, labels, fields) from the UI hierarchy."""
        return self.action("screen_text").get("texts", [])

    def find_text(self, text: str) -> str:
        """Where `text` is on the screen ("found … at x,y"); raises if it is not there."""
        return self.action("find_text", text=text).get("output", "")

    def installed(self) -> List[str]:
        return self.action("installed").get("packages", [])

    # -- act ---------------------------------------------------------------------------------------------------
    def action(self, op: str, timeout: Optional[float] = None, **kw: Any) -> Dict[str, Any]:
        """Low-level: POST /devices/{name}/action {op, …}."""
        return self.client.request("POST", self._p("action"), json={"op": op, **kw}, timeout=timeout, again=op in _READ_OPS)

    def tap(self, x: int, y: int) -> str:
        return self.action("tap", x=int(x), y=int(y)).get("output", "")

    def tap_norm(self, x: float, y: float) -> str:
        """Tap at a point given as fractions of the screen (0..1), independent of the screenshot size."""
        w, h = self.size()
        return self.tap(round(x * (w - 1)), round(y * (h - 1)))

    def swipe(self, x: int, y: int, x2: int, y2: int, ms: int = 300) -> str:
        return self.action("swipe", x=int(x), y=int(y), x2=int(x2), y2=int(y2), ms=int(ms)).get("output", "")

    def scroll(self, direction: str = "down") -> str:
        """One human-like swipe through a feed: down or up."""
        return self.action("scroll", text=direction).get("output", "")

    def type(self, text: str) -> str:
        """Type into the focused field, any language: ASCII goes through the keyboard, everything else is pasted from
        the phone's clipboard by the agent (the clipboard is cleared afterwards). One line, no control characters."""
        if "\n" in text or "\r" in text or "\x00" in text:
            raise ValueError("type(): one line, no control characters")
        return self.action("text", text=text).get("output", "")

    def key(self, key: str) -> str:
        """home, back, recents, enter, power, tab, del, menu, volume_up, volume_down, wake, sleep or a keycode."""
        return self.action("key", key=str(key)).get("output", "")

    def open_app(self, package: str) -> str:
        return self.action("open_app", package=package).get("output", "")

    def close_app(self, package: str) -> str:
        return self.action("close_app", package=package).get("output", "")

    def open_url(self, url: str) -> str:
        return self.action("url", url=url).get("output", "")

    def tap_text(self, text: str) -> str:
        """Tap the first element whose text contains `text` (case-insensitive)."""
        return self.action("tap_text", text=text).get("output", "")

    def wait_text(self, text: str, timeout: int = 30) -> str:
        """Wait until `text` appears on the screen (up to 120 s); raises if it does not."""
        t = max(1, min(int(timeout), 120))
        return self.action("wait_text", text=text, ms=t * 1000, timeout=t + 60).get("output", "")

    # -- core primitives (low-level device operations) ---------------------------------------------------------------------
    def op(self, op: str, timeout: Optional[float] = None, **args: Any) -> Dict[str, Any]:
        """One primitive: shell {argv, timeout} → {rc, out_b64, err_b64}; dump → {xml_z}; launch_app {package,
        activity}, start_activity {component}, force_stop {package} → {rc}; foreground → {package}; screenshot →
        {png_b64}; screen → {w, h}; tap {x, y}, long_press {x, y, ms}, swipe {x1, y1, x2, y2, ms}, key {code, meta},
        text {value}, clear_field → {}; ip_check → {ok, ip, country, …}. shell needs ADB access enabled for the device
        (adb_enable) and your IP in its allow list - the same gate as adb shell."""
        r = self.client.request("POST", self._p("op"), json={"op": op, "args": args}, timeout=timeout)
        return r.get("data", {})

    def shell(self, *argv: str, timeout: float = 30) -> tuple:
        """Run a command on the phone as the shell user (like `adb shell`): returns (rc, stdout, stderr) as str."""
        d = self.client.request("POST", self._p("op"), json={"op": "shell", "args": {"argv": list(argv), "timeout": timeout}},
                                timeout=timeout + 30).get("data", {})
        dec = lambda k: base64.b64decode(d.get(k, "") or b"").decode("utf-8", "replace")
        return d.get("rc", -1), dec("out_b64"), dec("err_b64")

    def push(self, data: bytes, remote: str, timeout: float = 900) -> Dict[str, Any]:
        """Put a file on the phone under /sdcard/ or /data/local/tmp/ (like `adb push`; same gate as shell)."""
        url = self.client.base_url + "/" + self._p("files")
        r = self.client._http.put(url, params={"path": remote}, data=data, timeout=timeout)
        if r.status_code >= 400:
            body = r.json() if r.content else {}
            raise ClousdError(r.status_code, str(body.get("error", "error")), str(body.get("message", "")))
        return r.json().get("data", {})

    def adb_enable(self, allow_ips: List[str], ttl_hours: int = 24) -> Dict[str, Any]:
        """Enable ADB access to the device for these IPs/CIDRs (also unlocks shell/push); returns host, port, code."""
        return self.client.request("POST", self._p("adb"), json={"ttl_hours": ttl_hours, "allow_ips": allow_ips})

    def always_on(self, on: Optional[bool] = None) -> Dict[str, Any]:
        """Always-on: the phone runs day and night for a fixed price per period instead of per-minute charges.
        always_on() - how it is paid now: {always_on, until, price, days, free_slots}. always_on(True) turns it on (a free
        slot of the account, or one bought from the balance - ClousdError 402 when the balance is short); always_on(False)
        turns it off and the phone is billed by the minute again."""
        if on is None:
            return self.client.request("GET", self._p("always_on"))
        return self.client.request("POST", self._p("always_on"), json={"on": bool(on), "idempotency_key": uuid.uuid4().hex}, timeout=90)

    def transfer(self, to: str) -> Dict[str, Any]:
        """Give this phone to another Clousd account (`to` - its email) with everything on it. It leaves this account:
        its API keys, ADB access and schedules here are dropped, and it arrives stopped. Cannot be undone from this side."""
        return self.client.request("POST", self._p("transfer"), json={"to": str(to)}, timeout=300)

    def stream_ticket(self, control: bool = False, ttl: int = 600) -> Dict[str, Any]:
        """A short-lived ticket that shows this phone's live screen inside your own page or app, without your API key ever
        reaching the browser: {ticket, embed_url, iframe, player_js, host, control, expires}. Put `embed_url` into an
        iframe (or pass it to ClousdPlayer.mount from `player_js`). control=False - view only; control=True - the viewer
        can also tap and type. The ticket opens only this phone's screen and lives `ttl` seconds (60-3600): make it on
        your server for each viewer, and a new one when the player reports "expired"."""
        if control:
            return self.client.request("POST", self._p("stream/ticket"), json={"control": True, "ttl": int(ttl)}, again=True)
        return self.client.request("GET", self._p("stream/ticket"), params={"ttl": int(ttl)})

    def adb_status(self) -> Dict[str, Any]:
        """ADB access now: enabled, host, port, expires, allow_ips, sessions (the code is shown only by adb_enable)."""
        return self.client.request("GET", self._p("adb"))

    def adb_disable(self) -> Dict[str, Any]:
        """Turn ADB access off: open connections are closed, the code stops working."""
        return self.client.request("DELETE", self._p("adb"))

    # -- small tools: long press, clipboard, notifications, intents, app info, crashes, health ------------------
    def _data(self, op: str, **kw: Any) -> Any:
        r = self.action(op, **kw)
        return r.get("data", r.get("output"))

    def long_press(self, x: int, y: int, ms: int = 800) -> str:
        """Press and hold at a point (device pixels), 400-5000 ms: context menus, text selection, drag handles."""
        return self.action("long_press", x=int(x), y=int(y), ms=int(ms)).get("output", "")

    def clipboard_get(self) -> str:
        """Text on the phone's clipboard."""
        d = self._data("clipboard_get")
        return d.get("text", "") if isinstance(d, dict) else str(d or "")

    def clipboard_set(self, text: str) -> str:
        """Put text on the phone's clipboard (without pasting it)."""
        return self.action("clipboard_set", text=text).get("output", "")

    def notifications(self) -> List[Dict[str, Any]]:
        """Notifications in the shade: pkg, title, text, key, when. Does not open the shade."""
        d = self._data("notifications")
        return d if isinstance(d, list) else []

    def notifications_open(self) -> str:
        return self.action("notifications_open").get("output", "")

    def notifications_close(self) -> str:
        return self.action("notifications_close").get("output", "")

    def notifications_clear(self) -> str:
        """Open the shade and press "Clear all"."""
        return self.action("notifications_clear").get("output", "")

    def intent(self, action: str = "", data: str = "", package: str = "", component: str = "", type: str = "",
               extras: Optional[Dict[str, str]] = None) -> str:
        """Start an activity with an intent, like `am start`: intent("android.intent.action.VIEW", "geo:0,0?q=coffee"),
        or component="com.android.settings/.Settings". `extras` are string extras."""
        it: Dict[str, Any] = {k: v for k, v in dict(action=action, data=data, package=package, component=component, type=type).items() if v}
        if extras:
            it["extras"] = extras
        return self.action("intent", intent=it).get("output", "")

    def settings(self, page: str) -> str:
        """Open a settings page: wifi, bluetooth, display, sound, apps, location, security, date, language, about,
        battery, storage, accessibility, notifications, network, airplane, nfc, developer, accounts, privacy, main -
        or any android.settings.* action."""
        return self.action("settings", text=page).get("output", "")

    def app_info(self, package: str) -> Dict[str, Any]:
        """Installed version, version code, install/update time, installer, running, foreground."""
        d = self._data("app_info", package=package)
        return d if isinstance(d, dict) else {}

    def crashes(self, package: str = "") -> List[Dict[str, Any]]:
        """Recent app crashes, native crashes and ANRs (optionally of one package): kind, process, when, summary, trace."""
        d = self._data("crashes", package=package) if package else self._data("crashes")
        return d if isinstance(d, list) else []

    def screenrecord(self, seconds: int = 10) -> bytes:
        """Record the screen for 1-60 seconds and return the MP4 (what happened during a run, for a person to watch)."""
        return self.client.request("GET", self._p("screenrecord"), params={"seconds": int(seconds)}, timeout=seconds + 120, raw=True)

    def health(self) -> Dict[str, Any]:
        """running, booted, network (type, country, ip, ok) and the latest automatic check (verdict, findings)."""
        d = self._data("health")
        return d if isinstance(d, dict) else {}

    @property
    def label(self) -> str:
        """The name people see in the dashboard: their own, or "Model #N" by the phone's number in the account."""
        return str((self.data or self.refresh()).get("label") or self.name)

    def rename(self, label: str) -> Dict[str, Any]:
        """Give the phone a name (up to 40 characters); an empty one goes back to "Model #N"."""
        r = self.client.request("POST", self._p("label"), json={"label": label})
        if isinstance(self.data, dict):
            self.data["label"] = r.get("label", label)
        return r

    # -- network exit ------------------------------------------------------------------------------------------
    def network(self) -> Dict[str, Any]:
        """The exit this phone uses now: type, country, city, carrier, isp, ip, timezone, locale, ok."""
        n = self.client.request("GET", self._p("network")).get("network", {})
        if n.get("type") in (None, "", "off"):   # an older API answers "off" for a phone it does not hold itself: the device knows
            ex = self.refresh().get("exit") or {}
            if ex.get("type") not in (None, "", "none", "off"):
                return ex
        return n

    def set_network(self, type: str, country: str = "", url: str = "", rotate_url: str = "") -> Dict[str, Any]:
        """Switch the exit: type residential | mobile | isp | datacenter (+ country), byo (your proxy `url`, optional
        `rotate_url`) or off. On an account key this saves the proxy in Network and binds it, like the dashboard."""
        body: Dict[str, Any] = {"type": type}
        if country:
            body["country"] = country
        if url:
            body["url"] = url
        if rotate_url:
            body["rotate_url"] = rotate_url
        return self.client.request("POST", self._p("network"), json=body, timeout=120)

    def rotate_ip(self) -> Dict[str, Any]:
        """New IP on the same exit."""
        return self.client.request("POST", self._p("network/rotate"), json={}, timeout=120)

    # -- tasks -----------------------------------------------------------------------------------------------------
    def run(self, task: str, **kw: Any) -> Run:
        """A task on this phone in plain words (same options as Clousd.run)."""
        return self.client.run(task, device=self, **kw)

    def __repr__(self) -> str:
        return f"<Device {self.name} {self.data.get('state', '')}>".replace(" >", ">")

"""Public GET transport, cache and process-shared request pacing."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from protego import Protego

ORIGIN = "https://www.imobiliare.ro"
ROBOTS = ORIGIN + "/robots.txt"
AGENT = "imobiliare-cli/0.1"
SEARCH_PATH = r"/(?:vanzare|inchirieri)-(?:apartamente|case-vile|terenuri)(?:/[a-z0-9-]+){0,2}"
DETAIL_PATH = r"/oferta/[a-z0-9-]+-\d+"
EXIT_CODES = {0: "ok, empty, partial or not_found", 1: "local failure", 2: "usage",
              3: "authentication required", 4: "upstream unavailable or unverified", 5: "blocked"}


class Failure(Exception):
    def __init__(self, status, code, message, retryable=False):
        super().__init__(message)
        self.status = status
        self.code = code
        self.retryable = retryable


def stamp(seconds=None):
    return datetime.fromtimestamp(time.time() if seconds is None else seconds, timezone.utc).isoformat()


def path_at(variable, default):
    return Path(os.environ.get(variable) or Path.home() / default) / "imobiliare"


def config_path():
    return path_at("XDG_CONFIG_HOME", ".config") / "config"


def max_age():
    key = "IMOBILIARE_MAX_AGE"
    value = os.environ.get(key)
    if value is None and config_path().exists():
        for line in config_path().read_text().splitlines():
            name, sep, setting = line.partition("=")
            if sep and name.strip() == key:
                value = setting.strip().strip("\"'")
                break
    return 900 if value is None else parse_age(value)


def parse_age(value):
    try:
        seconds = int(value)
    except ValueError:
        seconds = -1
    if seconds < 0:
        raise Failure(2, "usage", "max age must be a nonnegative integer")
    return seconds


def public_url(value, *, detail=False):
    try:
        url = urlsplit(urljoin(ORIGIN, value))
    except ValueError as exc:
        raise Failure(2, "usage", "invalid public URL") from exc
    allowed_search = re.fullmatch(SEARCH_PATH, url.path) and (
        not url.query or re.fullmatch(r"page=[1-9][0-9]*", url.query)
    )
    if url.scheme == "https" and url.netloc == "www.imobiliare.ro" and not url.fragment:
        if re.fullmatch(DETAIL_PATH, url.path) and not url.query:
            return url.geturl()
        if not detail and (allowed_search or (url.path == "/robots.txt" and not url.query)):
            return url.geturl()
    raise Failure(2, "usage", "expected a public Imobiliare.ro search or listing URL")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def write_json(path, value):
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as out:
            json.dump(value, out, ensure_ascii=False)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def read_json(path, default=None, kind=dict):
    try:
        value = json.loads(path.read_text())
    except FileNotFoundError:
        return default
    if not isinstance(value, kind):
        raise ValueError("state file has an unexpected shape")
    return value


def retry_delay(headers, default):
    value = headers.get("Retry-After", "").strip()
    if value.isdigit():
        return max(1, int(value))
    try:
        return max(1, parsedate_to_datetime(value).timestamp() - time.time())
    except (ValueError, TypeError, OverflowError):
        return default


def challenge(headers, body):
    sample = body[:65536].lower()
    return headers.get("cf-mitigated", "").lower() == "challenge" or any(
        # _cf_chl_opt only on a challenge page: /cdn-cgi/challenge-platform/ is also Cloudflare's JS script on normal pages
        marker in sample for marker in (b"captcha-delivery.com", b"_cf_chl_opt",
                                        b"<title>attention required!", b"<title>just a moment",
                                        b"sorry, you have been blocked")
    )


class Client:
    def __init__(self, age):
        self.cache = path_at("XDG_CACHE_HOME", ".cache")
        self.state = path_at("XDG_STATE_HOME", ".local/state")
        self.age = age
        self.requests = 0
        self.policy = None
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def cache_path(self, url):
        return self.cache / (sha256(url.encode()).hexdigest() + ".json")

    def diagnostics(self):
        cooldown = read_json(self.state / "cooldown.json")
        cached = read_json(self.cache_path(ROBOTS))
        policy = None
        if cached is not None:
            policy = Protego.parse(cached["body"])
        probes = ["/vanzare-apartamente", "/vanzare-apartamente?page=2",
                  "/vanzare-apartamente?page=11", "/api/", "/vanzare-apartamente?min-price=1"]
        return {
            "cache": str(self.cache), "state": str(self.state), "max_age": self.age,
            "cooldown": cooldown, "auth_source": "none", "secret_names": [],
            "robots": {"source_url": ROBOTS, "retrieved_utc": cached and cached["retrieved_utc"],
                       "status": cached and cached["status"],
                       "policy": {path: policy.can_fetch(ORIGIN + path, AGENT) for path in probes}
                       if policy is not None else None},
            "exit_codes": EXIT_CODES,
        }

    def robots(self, *, fresh=False):
        entry = self._get(ROBOTS, fresh=fresh)
        self.policy = Protego.parse(entry["body"])
        return entry

    def get(self, value, *, fresh=False):
        url = public_url(value)
        if url == ROBOTS:
            return self.robots(fresh=fresh)
        if self.policy is None:
            self.robots()
        if not self.policy.can_fetch(url, AGENT):
            raise Failure(5, "robots_disallowed", f"robots.txt disallows {url}")
        return self._get(url, fresh=fresh)

    def _get(self, url, *, fresh):
        self.cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (self.state / "requests.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            cooldown = read_json(self.state / "cooldown.json")
            if cooldown and cooldown["until"] > time.time():
                raise Failure(5, "cooldown", f"Cooldown until {cooldown['until_utc']} ({cooldown['reason']})", True)
            backoff = read_json(self.state / "backoff.json")
            if backoff and backoff["until"] > time.time():
                raise Failure(4, "upstream", f"Imobiliare.ro server-error backoff until {backoff['until_utc']}", True)
            path = self.cache_path(url)
            cached = read_json(path)
            if not fresh and self.age and cached and time.time() - cached["retrieved_at"] <= self.age:
                return cached

            clock = self.state / "request-clock.json"
            delay = max(10, (self.policy.crawl_delay(AGENT) or 0) if self.policy else 0)
            time.sleep(max(0, read_json(clock, 0, (int, float)) + delay - time.time()))
            write_json(clock, time.time())
            self.requests += 1
            request = Request(url, headers={"User-Agent": AGENT, "Accept": "text/html,text/plain,application/json"},
                              method="GET")
            try:
                try:
                    response = self.opener.open(request, timeout=25)
                except HTTPError as exc:
                    response = exc
                with response:
                    status, headers = response.status, response.headers
                    body = response.read(16 * 1024 * 1024 + 1)
            except (URLError, OSError) as exc:
                raise Failure(4, "network", "Could not reach Imobiliare.ro", True) from exc

            if status in (403, 429) or challenge(headers, body):
                self.halt(f"HTTP {status} or browser challenge", retry_delay(headers, 3600 if status == 429 else 21600))
            if status == 401:
                raise Failure(3, "auth_required", "The site requires authentication")
            if 500 <= status < 600:
                until = time.time() + retry_delay(headers, 30)
                write_json(self.state / "backoff.json", {"until": until, "until_utc": stamp(until)})
                raise Failure(4, "upstream", f"Imobiliare.ro returned HTTP {status}", True)
            missing = status in (404, 410)
            if not missing and (status != 200 or len(body) > 16 * 1024 * 1024):
                raise Failure(4, "upstream", f"Unusable response from Imobiliare.ro (HTTP {status})")
            decoded = body.decode("utf-8", errors="replace")
            if url == ROBOTS:
                if not missing and (decoded.lstrip().startswith("<") or not decoded.strip()):
                    raise Failure(4, "robots_unverified", "Unexpected robots.txt response")
                if missing:
                    decoded = ""
            retrieved = time.time()
            entry = {"source_url": url, "retrieved_at": retrieved, "retrieved_utc": stamp(retrieved),
                     "status": status, "body": decoded}
            write_json(path, entry)
            return entry

    def halt(self, reason, delay):
        until = time.time() + delay
        write_json(self.state / "cooldown.json", {"reason": reason, "until": until, "until_utc": stamp(until)})
        raise Failure(5, "blocked", f"{reason}. Cooldown until {stamp(until)}", True)

"""Credential-free, HTTPS-only reads of configured public feeds and article links."""
import ipaddress
import re
import socket
import ssl
import time
from contextlib import closing
from dataclasses import dataclass
from http.client import HTTPSConnection, HTTPException
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

from requests.certs import where

BOT = "PublicRSSLinkIndex"
MAX_BYTES = 3 * 1024 * 1024
MAX_DELAY = 30
MAX_HOST_DELAY_BUDGET = 60
MAX_HOST_REQUESTS = 16  # A feed plus 15 articles, redirect hops included.
REDIRECTS = (301, 302, 303, 307, 308)
TRACKING = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "ref_src", "source"}


class Restricted(ValueError):
    """The source explicitly opts out or denies access. Do not index alternate copies."""


class CrawlLimited(Restricted):
    """Only an independent public feed's title and tags may be searched, not its text."""


def enforce_directives(directives):
    if re.search(r"\b(?:none|noindex|noarchive|nosnippet|noai)\b", directives, re.I):
        raise Restricted("indexing restricted")


def clean_url(url):
    """Reject unexpected query strings rather than exporting signed/private links."""
    if len(url) > 2048 or re.search(r"[\x00-\x20\\\x7f]", unquote(url)):
        raise ValueError("invalid URL")
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().encode("idna").decode("ascii")
    if (parts.scheme not in {"http", "https", "feed"} or parts.username is not None
            or parts.port not in (None, 443) or len(host) > 253
            or not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]{0,62}\.)+[a-z][a-z0-9-]{1,62}", host)
            or host.endswith((".localhost", ".local", ".internal", ".onion", ".home.arpa"))
            or re.search(r"/(?:webhooks?|tokens?|auth|login|logout|unsubscribe|reset-password)(?:/|$)",
                         unquote(parts.path), re.I)):
        raise ValueError("non-public link")
    # Avoid disagreement between robots path matching and server normalization.
    if ("//" in parts.path or re.search(r"%(?:25|2f)", parts.path, re.I)
            or {".", ".."}.intersection(unquote(parts.path).split("/"))):
        raise ValueError("ambiguous path")
    params = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True, max_num_fields=32):
        if key.lower().startswith("utm_") or key.lower() in TRACKING:
            continue
        if (key in {"id", "p", "page"} and re.fullmatch("[0-9]{1,20}", value)
                or key == "id" and host == "developer.apple.com" and parts.path == "/news/"
                and re.fullmatch("[a-z0-9]{8}", value)
                or key == "v" and host in {"www.youtube.com", "youtube.com"}
                and re.fullmatch("[A-Za-z0-9_-]{11}", value)):
            params.append((key, value))
        else:
            raise ValueError("unrecognized query")
    path = quote(parts.path or "/", safe="/%:@-._~!$&'()*+,;=")
    return urlunsplit(("https", host, path, urlencode(params), ""))


def public_ip(host):
    # Reject mixed DNS answers too. Only the checked numeric address reaches connect().
    infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = [ipaddress.ip_address(info[4][0]) for info in infos]
    if not addresses or any(not ip.is_global or ip.is_multicast or ip.is_reserved
                            or (ip.version == 6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo))
                            for ip in addresses):
        raise ValueError("non-public address")
    return str(addresses[0])


def request(url, address, limit):
    parts = urlsplit(url)
    context = ssl.create_default_context(cafile=where())
    with closing(HTTPSConnection(parts.hostname, timeout=6, context=context)) as connection:
        # Pin DNS without disabling certificate verification, SNI or the original Host header.
        with socket.create_connection((address, 443), timeout=6) as raw:
            connection.sock = context.wrap_socket(raw, server_hostname=parts.hostname)
            connection.request("GET", parts.path + ("?" + parts.query if parts.query else ""),
                               headers={"User-Agent": BOT, "Accept-Encoding": "identity"})
            with connection.getresponse() as result:
                headers = {key.lower(): value for key, value in result.getheaders()}
                headers["x-robots-tag"] = ",".join(result.headers.get_all("X-Robots-Tag", []))
                # The caller must see 429/503 even when the error page has noindex.
                if result.status != 200 or "retry-after" in headers:
                    return result.status, headers, b""
                # Explicit restrictions must win even when the body cannot be read.
                if parts.path != "/robots.txt" or parts.query:
                    enforce_directives(headers["x-robots-tag"])
                if headers.get("content-encoding", "identity") != "identity":
                    raise ValueError("unsupported compression")
                data = result.read(limit + 1)
                if len(data) > limit:
                    raise ValueError("response too large")
                return result.status, headers, data


DOWNLOAD_ERRORS = (ValueError, OSError, HTTPException, UnicodeError)


def robots_line(line):
    # RobotFileParser only recognizes whole seconds; don't ignore fractional limits.
    match = re.fullmatch(r"crawl-delay\s*:\s*([0-9]+)\.([0-9]+)",
                         line.partition("#")[0].strip(), re.I)
    if match:
        whole, fraction = match.groups()
        return f"crawl-delay: {int(whole) + bool(fraction.strip('0'))}"
    return line


@dataclass
class Origin:
    rules: RobotFileParser
    last: float
    requests: int = 0
    paused: bool = False

    def wait(self, url):
        if self.paused:
            raise CrawlLimited("host paused")
        if not self.rules.can_fetch(BOT, url):
            raise CrawlLimited("robots disallow")
        delay = max(1, self.rules.crawl_delay(BOT) or 0)
        rate = self.rules.request_rate(BOT)
        if rate:
            if not rate.requests or rate.seconds > MAX_DELAY * rate.requests:
                raise CrawlLimited("request rate exceeds budget")
            delay = max(delay, rate.seconds / rate.requests)
        # Never shorten a publisher's interval to fit our build's time budget.
        if (delay > MAX_DELAY or (self.requests + 1) * delay > MAX_HOST_DELAY_BUDGET
                or self.requests >= MAX_HOST_REQUESTS):
            raise CrawlLimited("crawl budget exceeded")
        time.sleep(max(0, self.last + delay - time.monotonic()))
        self.requests += 1


class Fetcher:
    def __init__(self):
        self.origins = {}
        self.attempted = set()

    def _origin(self, host, address):
        if host not in self.origins:
            self.origins[host] = None  # Failed policies stay closed for this build.
            try:
                status, headers, data = request(f"https://{host}/robots.txt", address, 512_000)
                if status in (200, 404, 410) and "retry-after" not in headers:
                    rules = RobotFileParser()
                    rules.parse(map(robots_line, data.decode("utf-8-sig", "replace").splitlines()))
                    self.origins[host] = Origin(rules, time.monotonic())
            except DOWNLOAD_ERRORS as exc:
                raise Restricted("robots unavailable") from exc
        origin = self.origins[host]
        if origin is None:
            raise Restricted("robots unavailable or access denied")
        return origin

    def _get_once(self, url):
        host = urlsplit(url).hostname
        if url in self.attempted or url == f"https://{host}/robots.txt":
            raise Restricted("duplicate request")
        self.attempted.add(url)
        try:
            address = public_ip(host)
        except DOWNLOAD_ERRORS as exc:
            raise Restricted("unverified address") from exc
        origin = self._origin(host, address)
        origin.wait(url)
        try:
            status, headers, data = request(url, address, MAX_BYTES)
        finally:
            origin.last = time.monotonic()
        if status in (401, 403, 451):
            self.origins[host] = None
            raise Restricted("access denied")
        if status in (429, 503) or "retry-after" in headers:
            origin.paused = True
        enforce_directives(headers.get("x-robots-tag", ""))
        if 400 <= status < 500 and status != 429:
            raise Restricted("article unavailable")
        if origin.paused:
            raise CrawlLimited("host paused")
        return status, headers, data

    def get(self, url):
        for hop in range(5):
            try:
                url = clean_url(url)
                status, headers, data = self._get_once(url)
                if status == 200:
                    return url, headers, data
                if status not in REDIRECTS:
                    raise CrawlLimited("unavailable response")
                if not headers.get("location"):
                    raise Restricted("missing redirect target")
            except DOWNLOAD_ERRORS as exc:
                if hop:
                    # A redirect to a blocked or unsafe target is not a public feed link.
                    raise Restricted("redirect target unavailable") from exc
                raise
            try:
                url = urljoin(url, headers["location"])
            except ValueError as exc:
                raise Restricted("invalid redirect") from exc
        raise Restricted("too many redirects")

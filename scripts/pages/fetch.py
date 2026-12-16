"""Credential-free, HTTPS-only reads of configured public feeds and article links."""
import ipaddress
import re
import socket
import ssl
import time
from contextlib import closing
from http.client import HTTPSConnection, HTTPException
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

from requests.certs import where

BOT = "PublicRSSLinkIndex"
MAX_BYTES = 3 * 1024 * 1024
REDIRECTS = (301, 302, 303, 307, 308)
TRACKING = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "ref_src", "source"}


class Restricted(ValueError):
    """The source explicitly opts out or denies access. Do not index alternate copies."""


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
                # Explicit restrictions must win even when the body cannot be read.
                if parts.path != "/robots.txt" or parts.query:
                    enforce_directives(headers["x-robots-tag"])
                if result.status != 200:
                    return result.status, headers, b""
                if headers.get("content-encoding", "identity") != "identity":
                    raise ValueError("unsupported compression")
                data = result.read(limit + 1)
                if len(data) > limit:
                    raise ValueError("response too large")
                return result.status, headers, data


class Fetcher:
    def __init__(self):
        self.rules = {}
        self.last = {}

    def get(self, url):
        for _ in range(5):
            url = clean_url(url)
            host = urlsplit(url).hostname
            address = public_ip(host)
            if host not in self.rules:
                self.rules[host] = None  # Fail closed for errors, redirects and access restrictions.
                status, _, data = request(f"https://{host}/robots.txt", address, 512_000)
                if status in (200, 404, 410):
                    policy = RobotFileParser()
                    policy.parse(data.decode("utf-8-sig", "replace").splitlines())
                    self.rules[host] = policy
                    self.last[host] = time.monotonic()
            rules = self.rules[host]
            if not rules or not rules.can_fetch(BOT, url):
                raise Restricted("robots policy not satisfied")
            delay = max(1, rules.crawl_delay(BOT) or 0)
            rate = rules.request_rate(BOT)
            if rate:
                delay = max(delay, rate.seconds / max(1, rate.requests))
            if delay > 10:
                raise ValueError("crawl delay exceeds budget")
            time.sleep(max(0, self.last[host] + delay - time.monotonic()))
            self.last[host] = time.monotonic()
            status, headers, data = request(url, address, MAX_BYTES)
            enforce_directives(headers.get("x-robots-tag", ""))
            if status in (401, 403, 451):
                raise Restricted("access denied")
            if status == 200:
                return url, headers, data
            if status in (429, 503):
                self.rules[host] = None
            if status not in REDIRECTS or not headers.get("location"):
                raise ValueError("not available")
            url = urljoin(url, headers["location"])
        raise ValueError("too many redirects")


DOWNLOAD_ERRORS = (ValueError, OSError, HTTPException, UnicodeError)

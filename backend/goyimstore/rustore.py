"""Public RuStore catalog and delivery endpoints. No account or device secrets."""

import logging
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import requests

API = "https://backapi.rustore.ru"
SITE = "https://www.rustore.ru"
PACKAGE = re.compile(r"[a-zA-Z][a-zA-Z0-9_]*(?:\.[a-zA-Z][a-zA-Z0-9_]*)+")
SITEMAP = re.compile(
    r"/catalog/app/sitemap-(apps|games|hidden|preorders|app-stubs|custom-pages)(-\d+)?\.xml"
)
SIGNER = re.compile(r"[a-f0-9]{64}")
SDK = 37
LOG = logging.getLogger(__name__)


class SourceError(Exception):
    """The source did not return usable data."""


class Unavailable(SourceError):
    """The requested file is not currently distributable."""


def package_name(value: str) -> bool:
    return isinstance(value, str) and len(value) <= 210 and bool(PACKAGE.fullmatch(value))


def cdn(url: str) -> str:
    """Use RuStore's publicly trusted TLS host for the same static object."""
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc not in {
        "static.rustore.ru",
        "static-m.rustore.ru",
    }:
        raise SourceError("unexpected CDN origin")
    if not parsed.path.startswith("/") or "\\" in url or any(c in url for c in "\n\r"):
        raise SourceError("invalid CDN path")
    return urlunsplit(("https", "static.rustore.ru", parsed.path, parsed.query, ""))


@dataclass(frozen=True)
class Download:
    url: str
    size: int
    checksum: str


class RuStore:
    def __init__(self, min_interval: float = 2.5, pages: Path | None = None):
        self.pages = pages
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": "GoyimStore/1.0 (+https://github.com/YessirWhatever0/GoyimStore)",
                "ruStoreVerName": "1.107.0.3",
                "ruStoreVerCode": "1105003",
                "androidSdkVer": str(SDK),
                "deviceType": "mobile",
            }
        )
        self.interval = min_interval
        self.next_request = 0.0

    def request(self, url: str, data: dict | None = None, *, xml=False):
        for attempt in range(5):
            time.sleep(max(0.0, self.next_request - time.monotonic()))
            self.next_request = time.monotonic() + (7.0 if xml else self.interval)
            delay = 2**attempt
            try:
                with self.session.request(
                    "GET" if data is None else "POST",
                    url,
                    json=data,
                    allow_redirects=False,
                    timeout=(10, 40),
                ) as response:
                    if response.status_code == 200:
                        return ET.fromstring(response.content) if xml else response.json()
                    if (
                        xml
                        and response.status_code == 302
                        and response.headers.get("Location", "").startswith("/challenge")
                    ):
                        delay = 120 * (attempt + 1)
                    elif response.status_code == 429:
                        self.interval = min(30.0, self.interval * 1.5)
                        delay = 30 * (attempt + 1)
                    elif response.status_code not in (408, 429, 500, 502, 503, 504):
                        raise SourceError(f"HTTP {response.status_code} from {urlsplit(url).path}")
                    retry = response.headers.get("Retry-After", "")
                    if retry.isdecimal():
                        delay = max(delay, min(300, int(retry)))
                    reason = f"HTTP {response.status_code}"
            except (requests.RequestException, ValueError, ET.ParseError) as error:
                reason = type(error).__name__
            if attempt < 4:
                LOG.warning("Retrying %s after %s", urlsplit(url).path, reason)
                time.sleep(delay)
        raise SourceError(f"{reason} from {urlsplit(url).path}")

    def sitemap(self, path: str):
        if self.pages is None:
            return self.request(SITE + path, xml=True)
        self.pages.mkdir(parents=True, exist_ok=True)
        cache = self.pages / path.rsplit("/", 1)[-1]
        # Resume interrupted scans without repeatedly fetching the same pages.
        if cache.exists() and time.time() - cache.stat().st_mtime < 6 * 3600:
            return ET.fromstring(cache.read_bytes())
        root = self.request(SITE + path, xml=True)
        if not root.tag.endswith(("sitemapindex", "urlset")):
            raise SourceError(f"invalid sitemap at {path}")
        tmp = cache.with_suffix(".tmp")
        tmp.write_bytes(ET.tostring(root, encoding="utf-8"))
        tmp.replace(cache)
        return root

    def discover(self) -> Iterator[tuple[str, set[str]]]:
        # Empty search queries return zero results. Walk only the public app
        # and game sitemaps (including nested indexes), never arbitrary links.
        work = ["/sitemap.xml"]
        visited = set()
        groups = set()
        while work:
            path = work.pop()
            if path in visited:
                continue
            visited.add(path)
            root = self.sitemap(path)
            if root.tag.endswith("sitemapindex"):
                links = set()
                for node in root.findall("{*}sitemap/{*}loc"):
                    parsed = urlsplit(node.text or "")
                    if (
                        parsed.scheme == "https"
                        and parsed.netloc == "www.rustore.ru"
                        and SITEMAP.fullmatch(parsed.path)
                    ):
                        links.add(parsed.path)
                if not links:
                    raise SourceError(f"no catalog sitemaps in {path}")
                work.extend(sorted(links, reverse=True))
            elif root.tag.endswith("urlset") and SITEMAP.fullmatch(path):
                group = SITEMAP.fullmatch(path)[1]
                packages = set()
                for node in root.findall("{*}url/{*}loc"):
                    parsed = urlsplit(node.text or "")
                    if parsed.netloc != "www.rustore.ru" or not parsed.path.startswith(
                        "/catalog/app/"
                    ):
                        continue
                    package = parsed.path.removeprefix("/catalog/app/").rstrip("/").split("/")[0]
                    if package_name(package):
                        packages.add(package)
                if packages:
                    groups.add(group)
                    yield group, packages
            else:
                raise SourceError(f"invalid sitemap at {path}")
        if not {"apps", "games"} <= groups:
            raise SourceError("incomplete RuStore sitemap")

    def batch(self, packages: list[str]) -> list[dict]:
        # Unlike newApps, store-app returns unchanged versions too. This lets
        # us detect removals and changed price, metadata and signer information.
        items = self.request(API + "/v2/showcase/store-app", {"packageNames": packages})
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise SourceError("unexpected store-app response")
        return items

    def details(self, package: str) -> dict:
        if not package_name(package):
            raise Unavailable("invalid package")
        result = self.request(API + "/applicationData/overallInfo/" + package)
        item = result.get("body") if isinstance(result, dict) else None
        if not isinstance(item, dict) or item.get("packageName") != package:
            raise Unavailable("no matching details")
        return item

    def download(self, app_id: int, code: int, version_id: int) -> Download:
        data = self.request(
            API + "/v3/showcase/apps/download-link",
            {
                "appId": app_id,
                "firstInstall": True,
                "screenDensity": 420,
                "sdkVersion": SDK,
                "withoutSplits": True,
                "supportedAbis": ["arm64-v8a", "armeabi-v7a"],
            },
        )
        if (
            not isinstance(data, dict)
            or data.get("appId") != app_id
            or data.get("versionCode") != code
            or data.get("versionId") != version_id
        ):
            raise Unavailable("release changed or unavailable, refresh the catalog")
        files = data.get("downloadUrls") or []
        if len(files) != 1:
            raise Unavailable("RuStore has no standalone APK")
        item = files[0]
        if not isinstance(item.get("size"), int) or item["size"] <= 0:
            raise Unavailable("unknown file size")
        return Download(cdn(item["url"]), item["size"], item.get("hash") or "")

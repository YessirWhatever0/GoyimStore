"""Fingerprint artwork for the F-Droid subset without retaining image files."""

import hashlib
import json
import logging
import time

import requests

from .rustore import SourceError, cdn

LOG = logging.getLogger(__name__)
MAX_BYTES = 12_000_000


def sources(db):
    rows = db.execute("""
        SELECT apps.package, apps.version_id, apps.icon, apps.screenshots
        FROM artifacts JOIN apps USING(package,version_id)
        WHERE apps.status='available' ORDER BY package
    """)
    for package, version, icon, screenshots in rows:
        if icon:
            yield f"/icons/{package}_{version}.png", icon
        for i, url in enumerate(json.loads(screenshots or "[]")):
            yield f"/{package}/en-US/phoneScreenshots/{version}_{i}.jpg", url


def measure(url):
    digest = hashlib.sha256()
    size = 0
    with requests.get(
        cdn(url),
        stream=True,
        timeout=(5, 10),
        allow_redirects=False,
        headers={"Accept-Encoding": "identity"},
    ) as response:
        if response.status_code != 200 or not response.headers.get("Content-Type", "").startswith(
            "image/"
        ):
            raise SourceError("unavailable image")
        for chunk in response.iter_content(64 * 1024):
            size += len(chunk)
            if size > MAX_BYTES:
                raise SourceError("image too large")
            digest.update(chunk)
    if not size:
        raise SourceError("empty image")
    return digest.hexdigest(), size


def refresh_one(db):
    # Keep APK requests ahead of optional artwork. Any failure simply leaves
    # that image out of v2 until a later retry can verify the exact bytes.
    now = int(time.time())
    known = {
        row[0]
        for row in db.execute(
            "SELECT url FROM media WHERE sha256 IS NOT NULL OR retry_at>?", (now,)
        )
    }
    url = next((url for _, url in sources(db) if url not in known), None)
    if url is None:
        return False
    try:
        sha, size = measure(url)
    except (requests.RequestException, SourceError, ValueError) as error:
        LOG.warning("Could not verify an image (%s), retrying later", type(error).__name__)
        sha, size = None, None
    with db:
        db.execute("INSERT OR REPLACE INTO media VALUES (?,?,?,?)", (url, sha, size, now + 3600))
    return True


def files(db, icon):
    data = icon.read_bytes()
    result = {
        "/icons/icon.png": {
            "name": "/icons/icon.png",
            "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data),
        }
    }
    known = {
        url: (sha, size)
        for url, sha, size in db.execute(
            "SELECT url,sha256,size FROM media WHERE sha256 IS NOT NULL"
        )
    }
    for name, url in sources(db):
        if url in known:
            sha, size = known[url]
            result[name] = {"name": name, "sha256": sha, "size": size}
    return result

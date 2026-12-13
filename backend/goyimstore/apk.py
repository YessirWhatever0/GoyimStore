"""One writer owns the bounded cache. Source archives never become public."""

import argparse
import fcntl
import hashlib
import json
import logging
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path

import requests
import xxhash

from .catalog import check_batch
from .rustore import RuStore, SourceError, Unavailable, package_name
from .storage import CACHE_LIMIT, CLIENT, STATE, changed, connect

LOG = logging.getLogger(__name__)
CHUNK = 256 * 1024
MAX_FILE = 3_000_000_000


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def inspect(path: Path, package: str, code: int, signer: str):
    certs = subprocess.run(
        ["apksigner", "verify", "--print-certs", str(path)],
        check=True,
        capture_output=True,
        timeout=100,
    ).stdout.decode(errors="replace")
    found = re.findall(
        r"^.*?certificate SHA-256 digest: ([0-9a-f]{64})$", certs, re.MULTILINE | re.IGNORECASE
    )
    if [v.lower() for v in found] != [signer]:
        raise Unavailable("APK signer mismatch")
    info = subprocess.run(
        ["aapt", "dump", "badging", str(path)], check=True, capture_output=True, timeout=60
    ).stdout.decode(errors="replace")
    identity = re.match(r"package: name='([^']+)' versionCode='(\d+)' versionName='([^']*)'", info)
    if (
        not identity
        or identity[1] != package
        or int(identity[2]) != code
        or " split='" in info.partition("\n")[0]
    ):
        raise Unavailable("APK package, version or split mismatch")

    def get_sdk(field, default):
        match = re.search(rf"^{field}:'(\d+)'", info, re.MULTILINE)
        return int(match[1]) if match else default

    native = re.search("^native-code:(.+)$", info, re.MULTILINE)
    return {
        "versionName": identity[3],
        "versionCode": code,
        "signer": signer,
        "minSdkVersion": get_sdk("sdkVersion", 1),
        "targetSdkVersion": get_sdk("targetSdkVersion", 1),
        "nativecode": re.findall("'([^']+)'", native[1]) if native else [],
        "uses-permission": [
            [n, None]
            for n in sorted(
                set(re.findall(r"^uses-permission(?:-sdk-23)?: name='([^']+)'", info, re.MULTILINE))
            )
        ],
        "features": sorted(set(re.findall(r"^uses-feature: name='([^']+)'", info, re.MULTILINE))),
    }


class Cache:
    def __init__(self, state=STATE, limit=CACHE_LIMIT):
        self.state = state
        self.directory = state / "cache"
        self.directory.mkdir(mode=0o750, parents=True, exist_ok=True)
        self.limit = limit

    @contextmanager
    def writer(self):
        with (self.state / "cache.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            for path in self.directory.glob(".work-*"):
                shutil.rmtree(path)
            yield

    def prune(self, db, reserve=0):
        if reserve > self.limit:
            raise Unavailable("file exceeds cache limit")
        live = {
            row[0]
            for row in db.execute("""
            SELECT sha256 FROM artifacts JOIN apps USING(package,version_id)
            WHERE status='available'
        """)
        }
        files = []
        total = 0
        for path in self.directory.glob("*.apk"):
            if path.stem not in live:
                path.unlink()
                continue
            info = path.stat()
            files.append((info.st_mtime_ns, path, info.st_size))
            total += info.st_size
        for _, path, size in sorted(files):
            if total + reserve <= self.limit:
                break
            path.unlink()
            total -= size
        return total

    def fetch(self, db, download, tmp):
        if download.size > MAX_FILE:
            raise Unavailable("archive too large")
        self.prune(db, download.size)
        archive = tmp / "source"
        xx = xxhash.xxh64()
        count = 0
        with requests.get(
            download.url,
            stream=True,
            timeout=(12, 45),
            allow_redirects=False,
            headers={"Accept-Encoding": "identity"},
        ) as response:
            if response.status_code != 200:
                raise SourceError(f"CDN HTTP {response.status_code}")
            with archive.open("wb") as target:
                for chunk in response.iter_content(CHUNK):
                    count += len(chunk)
                    if count > download.size:
                        raise SourceError("oversized source")
                    xx.update(chunk)
                    target.write(chunk)
        if count != download.size or (
            download.checksum and download.checksum.lower() != xx.hexdigest()
        ):
            raise SourceError("archive size or xxHash64 mismatch")
        apk = tmp / "verified.apk"
        with zipfile.ZipFile(archive) as source:
            if "AndroidManifest.xml" in source.namelist():
                archive.rename(apk)
            else:
                entries = [e for e in source.infolist() if e.filename.lower().endswith(".apk")]
                if len(entries) != 1 or any(n.lower().endswith(".obb") for n in source.namelist()):
                    raise Unavailable("unsupported APK bundle")
                if not 0 < entries[0].file_size <= MAX_FILE:
                    raise Unavailable("invalid uncompressed size")
                self.prune(db, download.size + entries[0].file_size)
                with source.open(entries[0]) as src, apk.open("wb") as dst:
                    shutil.copyfileobj(src, dst, CHUNK)
                archive.unlink()
        return apk

    def prepare(self, db, api, package, version_id):
        with self.writer():
            row = db.execute(
                "SELECT * FROM apps WHERE package=? AND version_id=? AND status='available'",
                (package, version_id),
            ).fetchone()
            if not row:
                raise Unavailable("not a current free release")
            prior = db.execute(
                "SELECT * FROM artifacts WHERE package=? AND version_id=?", (package, version_id)
            ).fetchone()
            if prior:
                existing = self.directory / (prior["sha256"] + ".apk")
                if existing.exists():
                    if digest(existing) == prior["sha256"]:
                        existing.touch()
                        return prior["sha256"]
                    existing.unlink()
            details = api.details(package)
            if (
                details.get("versionId") != version_id
                or details.get("price") != 0
                or details.get("appId") != row["app_id"]
                or details.get("versionCode") != row["code"]
                or row["signer"] not in (details.get("signatures") or [])
            ):
                raise Unavailable("details no longer match the catalog")
            link = api.download(row["app_id"], row["code"], version_id)
            with tempfile.TemporaryDirectory(dir=self.directory, prefix=".work-") as work:
                apk = self.fetch(db, link, Path(work))
                metadata = inspect(apk, package, row["code"], row["signer"])
                sha = digest(apk)
                if prior and sha != prior["sha256"]:
                    raise Unavailable("different bytes for an indexed APK")
                metadata.update(
                    {
                        "description": details.get("fullDescription") or row["summary"],
                        "authorName": details.get("companyName") or "",
                        "whatsNew": details.get("whatsNew") or "",
                        "added": epoch(details.get("firstPublishedAt"), row["first_seen"]),
                        "updated": epoch(details.get("appVerUpdatedAt"), row["changed"]),
                    }
                )
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    if not db.execute(
                        """SELECT 1 FROM apps WHERE package=? AND version_id=?
                                      AND status='available' AND signer=?""",
                        (package, version_id, row["signer"]),
                    ).fetchone():
                        raise Unavailable("catalog changed during download")
                    db.execute(
                        "INSERT OR REPLACE INTO artifacts VALUES (?,?,?,?,?,?)",
                        (
                            package,
                            version_id,
                            sha,
                            apk.stat().st_size,
                            json.dumps(metadata, ensure_ascii=False),
                            int(time.time()),
                        ),
                    )
                    apk.replace(self.directory / (sha + ".apk"))
                    if not prior:
                        changed(db)
            self.prune(db)
            return sha


def epoch(source, fallback):
    try:
        return int(datetime.fromisoformat(source).timestamp() * 1000)
    except (TypeError, ValueError):
        return fallback * 1000


def track(db, api, packages):
    if not packages or any(not package_name(p) or p == CLIENT for p in packages):
        raise ValueError("invalid package name")
    now = int(time.time())
    with db:
        db.executemany(
            "INSERT OR IGNORE INTO apps(package,source,first_seen,last_seen) VALUES (?,'manual',?,?)",
            ((p, now, now) for p in packages),
        )
    check_batch(db, api, packages, now)
    with db:
        changed(db)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packages", nargs="+")
    parser.add_argument("--metadata-only", action="store_true")
    args = parser.parse_args()
    api = RuStore()
    with closing(connect()) as db:
        track(db, api, args.packages)
        for package in args.packages:
            row = db.execute("SELECT * FROM apps WHERE package=?", (package,)).fetchone()
            print(package, row["name"], row["code"], row["status"])
            if not args.metadata_only:
                print(Cache().prepare(db, api, package, row["version_id"]))


if __name__ == "__main__":
    main()

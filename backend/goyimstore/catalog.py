"""Daily discovery and version tracking. This module never downloads an APK."""

import argparse
import json
import logging
import os
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta

from .rustore import SIGNER, RuStore, SourceError, cdn
from .storage import CLIENT, STATE, changed, connect, refresh_search
from .warnings import MIR_PAY

LOG = logging.getLogger(__name__)
BATCH = 250
PRIORITY = ["custom-pages", "app-stubs", "hidden", "preorders", "games", "apps"]


def image(url):
    try:
        return cdn(url) if url else None
    except (SourceError, ValueError, TypeError):
        return None


def normalize(item, previous, highest=None):
    package = item["packageName"]
    app_id, version_id, code = item.get("id"), item.get("versionId"), item.get("versionCode")
    signatures = [
        x.lower()
        for x in item.get("signatures") or []
        if isinstance(x, str) and SIGNER.fullmatch(x.lower())
    ]
    signer = signatures[0] if signatures else None
    size = int(item.get("fileSize") or 0)
    price = item.get("price")
    pin = previous["pinned"]
    if item.get("preordered"):
        status = "preorder"
    elif price != 0:
        status = "paid" if price else "unavailable"
    elif (
        item.get("installationSource") != "rustore"
        or not signer
        or size <= 0
        or not all(isinstance(x, int) and x > 0 for x in (app_id, version_id, code))
    ):
        status = "unavailable"
    elif pin and pin != signer:
        status = "signer_changed"
    elif (highest and code < highest) or (
        previous["version_id"] == version_id and previous["code"] != code
    ):
        status = "rollback"
    else:
        status, pin = "available", signer
    screens = [
        image(s.get("url"))
        for s in sorted(item.get("screenshots") or [], key=lambda s: s.get("ordinal") or 0)
        if s.get("type") == "SCREENSHOT"
    ][:8]
    categories = [s for s in item.get("categories") or [] if isinstance(s, str)]
    return dict(
        package=package,
        status=status,
        pinned=pin,
        app_id=app_id,
        version_id=version_id,
        code=code,
        signer=signer,
        name=(item.get("name") or package).strip()[:180] or package,
        summary=(item.get("description") or "").strip()[:400],
        icon=image(item.get("iconUrl")),
        categories=json.dumps(categories, ensure_ascii=False),
        min_sdk=item.get("minSdkVersion") or 1,
        price=price,
        size=size,
        votes=(item.get("rating") or {}).get("votes") or 0,
        screenshots=json.dumps([s for s in screens if s]),
    )


def check_batch(db, api, names, stamp):
    if not names:
        return 0, 0
    items = api.batch(names)
    # Distinguish an unavailable batch from a source-wide outage. Never
    # mark a whole store missing because a server returned an empty list.
    if not items and not api.batch([MIR_PAY, "com.vkontakte.android"]):
        raise SourceError("empty responses from store-app")
    existing = {
        row["package"]: row
        for row in db.execute(
            f"""SELECT apps.*,(SELECT MAX(h.code) FROM history h
        WHERE h.package=apps.package AND h.signer=apps.pinned) AS highest
        FROM apps WHERE package IN ({",".join("?" for _ in names)})""",
            names,
        )
    }
    observations = {}
    for item in items:
        package = item.get("packageName")
        if package not in existing:
            continue
        observations[package] = normalize(item, existing[package], existing[package]["highest"])
    changes = 0
    with db:
        for package, row in observations.items():
            previous = existing[package]
            changed = previous["version_id"] != row["version_id"]
            if changed and previous["version_id"] is not None:
                changes += 1
            row.update(checked=stamp, changed=stamp if changed else previous["changed"])
            db.execute(
                """
                UPDATE apps SET checked=:checked, changed=:changed, misses=0, status=:status,
                    pinned=:pinned, app_id=:app_id, version_id=:version_id, code=:code, signer=:signer,
                    name=:name, summary=:summary, icon=:icon, categories=:categories, min_sdk=:min_sdk,
                    price=:price, size=:size, votes=:votes, screenshots=:screenshots WHERE package=:package
            """,
                row,
            )
            if row["status"] == "available":
                db.execute(
                    "INSERT OR REPLACE INTO search VALUES (?,?,?)",
                    (package, (row["name"] + " " + package).casefold(), row["votes"]),
                )
            else:
                db.execute("DELETE FROM search WHERE package=?", (package,))
            if row["version_id"] and row["code"]:
                db.execute(
                    """
                    INSERT OR IGNORE INTO history(package,version_id,code,signer,observed)
                    VALUES (:package,:version_id,:code,:signer,:checked)
                """,
                    row,
                )
        # One omission can be a transient regional/API error. Continue checking
        # missing names on subsequent days even if they leave the sitemap.
        absent = existing.keys() - observations.keys()
        db.executemany(
            """
            UPDATE apps SET checked=?, misses=misses+1,
              status=CASE WHEN misses>=1 OR status='pending' THEN 'missing' ELSE status END
            WHERE package=? AND (misses=0 OR checked/86400 < ?/86400)
        """,
            ((stamp, n, stamp) for n in absent),
        )
        db.executemany(
            """DELETE FROM search WHERE package=? AND NOT EXISTS
            (SELECT 1 FROM apps WHERE apps.package=search.package AND status='available')""",
            ((name,) for name in absent),
        )
    return changes, len(observations)


def seed(db, stamp):
    # This first release has also been checked against the APK's signing cert.
    with db:
        db.execute(
            """INSERT OR IGNORE INTO apps(package,source,first_seen,last_seen,pinned)
                      VALUES (?,'manual',?,?,?)""",
            (
                MIR_PAY,
                stamp,
                stamp,
                "4ead9f31ba0a2e8d42143cae06b558788bd4d6299504f84885a550886fb3fed2",
            ),
        )


def register(db, found, stamp):
    with db:
        db.executemany(
            """
            INSERT INTO apps(package,source,first_seen,last_seen) VALUES (?,?,?,?)
            ON CONFLICT(package) DO UPDATE SET last_seen=excluded.last_seen,source=excluded.source
        """,
            ((p, s, stamp, stamp) for p, s in found.items() if p != CLIENT),
        )


def scan(db, api, cutoff, now=None):
    """Check all due packages even when discovery is unavailable. Resume by batch."""
    stamp = now or int(time.time())
    seed(db, stamp)
    names = [
        r[0]
        for r in db.execute(
            """
        SELECT package FROM apps WHERE checked < ?
        ORDER BY package IN (SELECT package FROM artifacts) DESC, package
    """,
            (cutoff,),
        )
    ]
    if not names:
        return
    with db:
        run = db.execute(
            "INSERT INTO scans(started,discovered) VALUES (?,?)",
            (stamp, db.execute("SELECT count(*) FROM apps WHERE checked=0").fetchone()[0]),
        ).lastrowid
    changes = checked = present = 0
    try:
        for start in range(0, len(names), BATCH):
            batch = names[start : start + BATCH]
            updated, returned = check_batch(db, api, batch, stamp)
            checked += len(batch)
            changes += updated
            present += returned
            with db:
                db.execute(
                    "UPDATE scans SET checked=?, updated=? WHERE id=?", (checked, changes, run)
                )
            if checked % 10000 == 0:
                LOG.info("Checked %s/%s packages, %s changed", checked, len(names), changes)
        with db:
            db.execute("UPDATE scans SET completed=? WHERE id=?", (int(time.time()), run))
        LOG.info("Finished %s checks, %s returned, %s version changes", checked, present, changes)
    except Exception as error:
        with db:
            db.execute("UPDATE scans SET error=? WHERE id=?", (str(error)[:250], run))
        raise
    finally:
        if checked:
            with db:
                changed(db)


def discover(db, api, now=None):
    stamp = now or int(time.time())
    with db:
        db.execute("INSERT OR REPLACE INTO discoveries(started) VALUES (?)", (stamp,))
    found = {}
    try:
        for page, (source, names) in enumerate(api.discover(), 1):
            for name in names:
                if name != CLIENT and PRIORITY.index(source) >= PRIORITY.index(
                    found.get(name, "custom-pages")
                ):
                    found[name] = source
            if page % 50 == 0:
                LOG.info("Read %s sitemaps, %s unique packages", page, len(found))
        if not found:
            raise SourceError("empty discovery")
        register(db, found, stamp)
        with db:
            db.execute(
                "UPDATE discoveries SET completed=?, found=? WHERE started=?",
                (int(time.time()), len(found), stamp),
            )
        LOG.info("Discovered %d unique package names", len(found))
    except Exception as error:
        # Keep new names from completed pages. A broken or partial set of
        # sitemaps can never remove an existing record or delay its next check.
        register(db, found, stamp)
        with db:
            db.execute(
                "UPDATE discoveries SET error=?, found=? WHERE started=?",
                (str(error)[:250], len(found), stamp),
            )
        raise


def boundary(now, hour):
    cutoff = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if cutoff > now:
        cutoff -= timedelta(days=1)
    return int(cutoff.timestamp())


def refresh(db, api, cutoff):
    scan(db, api, cutoff)
    last = db.execute(
        "SELECT max(started) FROM discoveries WHERE completed IS NOT NULL"
    ).fetchone()[0]
    if not last or last < cutoff:
        try:
            discover(db, api)
        finally:
            scan(db, api, cutoff)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--once", action="store_true", help="Refresh metadata and discovery once, then exit"
    )
    parser.add_argument(
        "--check-only", action="store_true", help="Check all tracked packages now without discovery"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    hour = int(os.getenv("SYNC_HOUR_UTC", "1"))
    with closing(connect()) as db:
        refresh_search(db)
        if args.check_only:
            return scan(db, RuStore(), int(time.time()) + 1)
        if args.once:
            return refresh(db, RuStore(pages=STATE / "sitemaps"), int(time.time()))
        while True:
            try:
                LOG.info("Checking packages due since %02d:00 UTC", hour)
                cutoff = boundary(datetime.now(UTC), hour)
                refresh(db, RuStore(pages=STATE / "sitemaps"), cutoff)
                # Recompute after long scans or restarts instead of drifting
                # by the duration of a scan every day.
                time.sleep(max(1, min(3600, cutoff + 86400 - time.time())))
            except Exception:
                LOG.exception("Catalog refresh failed. Retrying in 15 minutes")
                time.sleep(900)


if __name__ == "__main__":
    main()

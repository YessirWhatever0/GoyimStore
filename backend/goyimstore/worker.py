"""Consume bounded request files and refresh the F-Droid subset on version changes."""

import logging
import time
from contextlib import closing

from . import media
from .apk import Cache
from .rustore import SIGNER, RuStore, package_name
from .storage import REQUESTS, connect
from .warnings import MIR_PAY

LOG = logging.getLogger(__name__)


def consume(db, cache, requests=REQUESTS):
    """The web process can only request a known package or report an LRU hit."""
    for path in requests.iterdir():
        name = path.name
        if name.startswith("hit-") and SIGNER.fullmatch(name[4:]):
            target = cache.directory / (name[4:] + ".apk")
            if target.is_file():
                target.touch()
        elif name.startswith(("add-", "get-")):
            package, _, version = name[4:].rpartition("_")
            if package_name(package) and version.isdecimal() and len(version) <= 16:
                priority = 0 if name.startswith("get-") else int(time.time())
                with db:
                    db.execute(
                        """
                        INSERT INTO jobs(package,version_id,requested)
                        SELECT package,version_id,? FROM apps
                        WHERE package=? AND version_id=? AND status='available'
                        ON CONFLICT(package) DO UPDATE SET
                            requested=min(jobs.requested,excluded.requested),error=NULL
                            WHERE jobs.retry_at<=unixepoch()
                    """,
                        (priority, package, int(version)),
                    )
        path.unlink(missing_ok=True)


def maintain(db, cache):
    with cache.writer():
        cache.prune(db)
    with db:
        db.execute("""DELETE FROM jobs WHERE NOT EXISTS (
            SELECT 1 FROM apps WHERE apps.package=jobs.package AND
            apps.version_id=jobs.version_id AND apps.status='available'
        )""")
        db.execute(
            """UPDATE jobs SET error=NULL WHERE retry_at<=unixepoch()
                   AND error IS NOT NULL AND (package=? OR package IN (SELECT package FROM artifacts))""",
            (MIR_PAY,),
        )
        # Only packages already requested for F-Droid and the Mir Pay seed
        # are renewed. Eviction itself never schedules a new download.
        db.execute(
            """
            INSERT OR IGNORE INTO jobs(package,version_id,requested)
            SELECT apps.package, apps.version_id, ? FROM apps LEFT JOIN artifacts USING(package)
            WHERE apps.status='available' AND (
                (apps.package=? AND artifacts.package IS NULL) OR
                artifacts.version_id <> apps.version_id
            )
        """,
            (int(time.time()), MIR_PAY),
        )


def work(db, cache, api):
    now = int(time.time())
    job = db.execute(
        """
        SELECT * FROM jobs WHERE error IS NULL AND retry_at<=? ORDER BY requested, rowid LIMIT 1
    """,
        (now,),
    ).fetchone()
    if not job:
        return False
    package = job["package"]
    try:
        sha = cache.prepare(db, api, package, job["version_id"])
        LOG.info("Verified %s %s", package, sha)
        with db:
            db.execute("DELETE FROM jobs WHERE package=?", (package,))
    except Exception as error:
        # Keep a bounded cooldown. A new source version gets a fresh job.
        reason = type(error).__name__
        LOG.warning("Unable to prepare %s (%s)", package, reason)
        with db:
            db.execute(
                "UPDATE jobs SET error=?,retry_at=? WHERE package=?",
                (reason, int(time.time()) + 900, package),
            )
    return True


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cache, api = Cache(), RuStore()
    next_maintenance = next_media = 0
    with closing(connect()) as db:
        while True:
            consume(db, cache)
            if time.monotonic() >= next_maintenance:
                maintain(db, cache)
                next_maintenance = time.monotonic() + 30
            if not work(db, cache, api):
                if time.monotonic() >= next_media and not media.refresh_one(db):
                    next_media = time.monotonic() + 15
                time.sleep(1)


if __name__ == "__main__":
    main()

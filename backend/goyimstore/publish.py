"""Generate signed F-Droid v1/v2 indexes and the separate on-demand catalog."""

import argparse
import hashlib
import html
import json
import logging
import ssl
import subprocess
import tempfile
import time
import zipfile
from contextlib import closing
from pathlib import Path

from . import media
from .storage import CLIENT, CLIENT_DIR, KEYS, REPO, STATE, connect
from .warnings import FEATURES, MIR_PAY, warned_description, warnings_for

LOG = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"
PUBLIC = STATE / "public"
VERSION = 30000
DESCRIPTION = "RuStore apps, checked daily. Treat these builds as closed source. They may contain malicious code."
DESCRIPTION_RU = "Приложения из RuStore с ежедневной проверкой обновлений. Считайте код этих сборок закрытым. Они могут содержать вредоносный код."
CATALOG_FORMAT = 1


def encode(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()


def fingerprint():
    cert = ssl.PEM_cert_to_DER_cert((KEYS / "repo.crt").read_text())
    return hashlib.sha256(cert).hexdigest().upper()


def sign(source, destination):
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as jar:
        jar.write(source, source.name)
    subprocess.run(
        [
            "jarsigner",
            "-keystore",
            str(KEYS / "repo.p12"),
            "-storepass:file",
            str(KEYS / "repo.pass"),
            "-digestalg",
            "SHA-256",
            "-sigalg",
            "SHA256withRSA",
            str(destination),
            "repo",
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        timeout=180,
    )
    subprocess.run(
        ["jarsigner", "-verify", str(destination)],
        check=True,
        stdout=subprocess.DEVNULL,
        timeout=180,
    )


def repository(stamp):
    return dict(
        address=REPO,
        name="GoyimStore",
        description=DESCRIPTION,
        icon="icon.png",
        timestamp=stamp,
        version=VERSION,
    )


def categories(row):
    return [s.replace("_", " ").capitalize() for s in json.loads(row["categories"])][:6]


def app_metadata(row):
    package = row["package"]
    data = {
        "packageName": package,
        "name": row["name"],
        "summary": row["summary"],
        "categories": categories(row),
        "license": "Proprietary" if package == MIR_PAY else "Unknown",
        "antiFeatures": list(warnings_for(package)),
        "webSite": f"https://www.rustore.ru/catalog/app/{package}",
        "added": row["first_seen"] * 1000,
        "lastUpdated": row["changed"] * 1000,
        "suggestedVersionCode": str(row["code"]),
    }
    if row["icon"]:
        data["icon"] = f"{package}_{row['version_id']}.png"
    return data


def verified_entry(row):
    meta = json.loads(row["metadata"])
    app = app_metadata(row)
    descriptions = warned_description(
        row["package"], meta.pop("description"), meta.get("uses-permission", [])
    )
    # Older clients only understand a fixed set of anti-feature labels. Put
    # the policy in plain text where the list and details screen both show it.
    app.update(
        description=descriptions["en-US"],
        authorName=meta.pop("authorName"),
        added=meta.pop("added"),
        lastUpdated=meta.pop("updated"),
    )
    app["summary"] = "Treat as closed source · " + app["summary"]
    app["antiFeatures"] = [t for t in app["antiFeatures"] if t in {"UpstreamNonFree", "NonFreeNet"}]
    locale = {"whatsNew": html.escape(meta.pop("whatsNew")), "description": descriptions["en-US"]}
    if row["screenshots"]:
        locale["phoneScreenshots"] = [
            f"{row['version_id']}_{i}.jpg" for i, _ in enumerate(json.loads(row["screenshots"]))
        ]
    app["localized"] = {"en-US": locale, "ru": {"description": descriptions["ru"]}}
    apk = dict(
        meta,
        packageName=row["package"],
        antiFeatures=list(warnings_for(row["package"], meta.get("uses-permission", []))),
        added=app["lastUpdated"],
        size=row["apk_size"],
        apkName=row["sha256"] + ".apk",
        hash=row["sha256"],
        hashType="sha256",
    )
    return app, apk


def localized(value):
    return {"en-US": value}


def as_v2(app, apk, images=None):
    images = images or {}
    metadata = {
        k: app[k]
        for k in (
            "added",
            "lastUpdated",
            "license",
            "categories",
            "webSite",
            "sourceCode",
            "authorName",
        )
        if app.get(k)
    }
    metadata.update(
        {k: localized(app[k]) for k in ("name", "summary", "description") if app.get(k)}
    )
    metadata["preferredSigner"] = apk["signer"]
    for locale, texts in app.get("localized", {}).items():
        if texts.get("description"):
            metadata.setdefault("description", {})[locale] = texts["description"]
    icon = images.get("/icons/" + app.get("icon", ""))
    if icon:
        metadata["icon"] = localized(icon)
    locale = app.get("localized", {}).get("en-US", {})
    if locale.get("phoneScreenshots"):
        prefix = f"/{app['packageName']}/en-US/phoneScreenshots/"
        shots = [
            images[prefix + name] for name in locale["phoneScreenshots"] if prefix + name in images
        ]
        if shots:
            metadata["screenshots"] = {"phone": localized(shots)}
    manifest = {
        "versionName": apk["versionName"],
        "versionCode": apk["versionCode"],
        "signer": {"sha256": [apk["signer"]]},
        "usesSdk": {key: apk[key] for key in ("minSdkVersion", "targetSdkVersion")},
        "nativecode": apk.get("nativecode", []),
        "usesPermission": [{"name": p} for p, _ in apk.get("uses-permission", [])],
        "features": [{"name": name} for name in apk.get("features", [])],
    }
    version = {
        "added": apk["added"],
        "manifest": manifest,
        "file": {"name": "/" + apk["apkName"], "sha256": apk["hash"], "size": apk["size"]},
    }
    if app["packageName"] != CLIENT:
        version["antiFeatures"] = warnings_for(app["packageName"], apk.get("uses-permission", []))
    if locale.get("whatsNew"):
        version["whatsNew"] = localized(locale["whatsNew"])
    return {"metadata": metadata, "versions": {apk["hash"]: version}}


def write_indexes(work, stamp, entries, images):
    repo = repository(stamp)
    data = {
        "repo": repo,
        "requests": {"install": [], "uninstall": []},
        "apps": [app for app, apk in entries],
        "packages": {app["packageName"]: [apk] for app, apk in entries},
    }
    v1 = work / "index-v1.json"
    v1.write_bytes(encode(data))
    sign(v1, work / "index-v1.jar")
    repo2 = dict(
        repo,
        name={"en-US": repo["name"], "ru": repo["name"]},
        description={"en-US": DESCRIPTION, "ru": DESCRIPTION_RU},
        antiFeatures=FEATURES,
        icon=localized(images["/icons/icon.png"]),
        categories={
            tag: {"name": localized(tag)}
            for tag in sorted({c for app, _ in entries for c in app.get("categories", [])})
        },
    )
    body = encode(
        {
            "repo": repo2,
            "packages": {app["packageName"]: as_v2(app, apk, images) for app, apk in entries},
        }
    )
    (work / "index-v2.json").write_bytes(body)
    entry = {
        "timestamp": stamp,
        "version": VERSION,
        "maxAge": 1,
        "diffs": {},
        "index": {
            "name": "/index-v2.json",
            "size": len(body),
            "numPackages": len(entries),
            "sha256": hashlib.sha256(body).hexdigest(),
        },
    }
    (work / "entry.json").write_bytes(encode(entry))
    sign(work / "entry.json", work / "entry.jar")


def client_entry():
    path = CLIENT_DIR / "release.json"
    if path.exists():
        client = json.loads(path.read_text())
        if client["app"]["packageName"] != CLIENT or client["apk"]["packageName"] != CLIENT:
            raise ValueError("unexpected client release")
        return client["app"], client["apk"]


def native_entry(row):
    """The companion catalog is never advertised as a standard F-Droid index.

    A RuStore download is often a ZIP, and its xxHash is not an APK digest.
    Bind its package, version and signing key to a signed entry instead.
    """
    if row["sha256"]:
        app, apk = verified_entry(row)
        app["summary"] = row["summary"]
        app["description"] = html.escape(json.loads(row["metadata"])["description"])
        app["antiFeatures"] = list(warnings_for(row["package"], apk["uses-permission"]))
        for strings in app.get("localized", {}).values():
            strings.pop("description", None)
        return app, apk
    app = app_metadata(row)
    if row["screenshots"]:
        names = [
            f"{row['version_id']}_{i}.jpg" for i, _ in enumerate(json.loads(row["screenshots"]))
        ]
        if names:
            app["localized"] = {"en-US": {"phoneScreenshots": names}}
    apk = {
        "apkName": f"{row['package']}_{row['version_id']}.rustore",
        "signer": row["signer"],
        "size": row["size"],
        "added": app["lastUpdated"],
        "versionCode": row["code"],
        "versionName": f"#{row['code']}",
        "minSdkVersion": row["min_sdk"],
    }
    return app, apk


def write_catalog(db, work, stamp, client):
    count = 0
    catalog = work / "catalog.json"
    records = db.execute("""
        SELECT apps.*, artifacts.sha256, artifacts.size AS apk_size, artifacts.metadata
        FROM apps LEFT JOIN artifacts USING(package,version_id)
        WHERE apps.status='available' ORDER BY apps.votes DESC, apps.package
    """)
    with catalog.open("wb") as stream:
        stream.write(b'{"repo":' + encode(repository(stamp)) + b',"apps":[')
        for row in records:
            app, apk = native_entry(row)
            if count:
                stream.write(b",")
            stream.write(encode(dict(app, release=apk)))
            count += 1
        if client:
            if count:
                stream.write(b",")
            stream.write(encode(dict(client[0], release=client[1])))
            count += 1
        stream.write(b"]}")
    sign(catalog, work / "catalog.jar")
    return count


def publish(db, force=False):
    PUBLIC.mkdir(parents=True, exist_ok=True)
    records = db.execute("""
        SELECT apps.*, artifacts.sha256, artifacts.size AS apk_size, artifacts.metadata
        FROM artifacts JOIN apps USING(package,version_id)
        WHERE apps.status='available' ORDER BY package
    """)
    entries = [verified_entry(r) for r in records]
    client = client_entry()
    if client:
        entries.append(client)
    catalog_revision = hashlib.sha256(
        encode([REPO, DESCRIPTION, DESCRIPTION_RU, FEATURES, entries])
    ).hexdigest()
    images = media.files(db, STATIC / "icon.png")
    revision = hashlib.sha256(encode([catalog_revision, images])).hexdigest()
    old = {r["name"]: r for r in db.execute("SELECT * FROM publications")}
    stamp = max(int(time.time() * 1000), max((r["timestamp"] + 1 for r in old.values()), default=0))
    files = [
        "fingerprint",
        "index-v1.json",
        "index-v2.json",
        "entry.json",
        "entry.jar",
        "index-v1.jar",
    ]
    if (
        force
        or "fdroid" not in old
        or old["fdroid"]["revision"] != revision
        or not all((PUBLIC / item).is_file() for item in files)
        or db.execute("SELECT count(*) FROM published_apks").fetchone()[0] != len(entries)
    ):
        with tempfile.TemporaryDirectory(dir=STATE) as folder:
            work = Path(folder)
            write_indexes(work, stamp, entries, images)
            (work / "fingerprint").write_text(fingerprint() + "\n")
            for filename in files:
                (work / filename).replace(PUBLIC / filename)
        with db:
            db.execute("DELETE FROM published_apks")
            db.executemany(
                "INSERT INTO published_apks VALUES (?,?)",
                ((app["packageName"], apk["hash"]) for app, apk in entries),
            )
            db.execute(
                "INSERT OR REPLACE INTO publications VALUES('fdroid',?,?,?)",
                (stamp, len(entries), revision),
            )
        LOG.info("Signed %d F-Droid releases with %s", len(entries), fingerprint())

    generation = db.execute("SELECT revision FROM revisions WHERE name='catalog'").fetchone()
    key = f"{CATALOG_FORMAT}-{catalog_revision}-{generation[0] if generation else 0}"
    if (
        not force
        and "catalog" in old
        and old["catalog"]["revision"] == key
        and (PUBLIC / "catalog.jar").exists()
    ):
        return
    with tempfile.TemporaryDirectory(dir=STATE) as folder:
        count = write_catalog(db, Path(folder), stamp, client)
        (Path(folder) / "catalog.jar").replace(PUBLIC / "catalog.jar")
    with db:
        db.execute(
            "INSERT OR REPLACE INTO publications VALUES ('catalog',?,?,?)", (stamp, count, key)
        )
    LOG.info("Signed %d GoyimStore catalog entries", count)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    with closing(connect()) as db:
        if not args.watch:
            return publish(db, force=True)
        while True:
            try:
                publish(db)
            except Exception:
                LOG.exception("Publication failed, keeping the previous snapshot")
            time.sleep(20)


if __name__ == "__main__":
    main()

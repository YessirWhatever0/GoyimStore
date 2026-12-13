"""Public metadata, content-addressed APKs, and redirects to RuStore."""

import io
import json
import re
import time
from contextlib import closing
from functools import lru_cache
from pathlib import Path

import qrcode
import qrcode.image.svg
from flask import Flask, abort, redirect, render_template, request, send_file

from .rustore import SIGNER, RuStore, SourceError, Unavailable, cdn, package_name
from .storage import CLIENT, CLIENT_CERT, CLIENT_DIR, REPO, REQUESTS, STATE, connect
from .warnings import MIR_PAY, warnings_for

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 1024
STATIC = Path(__file__).parent / "static"
PUBLIC = STATE / "public"
APK_TYPE = "application/vnd.android.package-archive"
INDEX = {"index-v1.jar", "index-v1.json", "entry.jar", "entry.json", "index-v2.json", "catalog.jar"}
MAX_QUEUE = 24
WAIT_FOR_APK = 75


def query(sql, *args):
    with closing(connect(readonly=True)) as db:
        return db.execute(sql, args).fetchone()


def available(package, version_id=None):
    if not package_name(package):
        abort(404)
    row = query("SELECT * FROM apps WHERE package=? AND status='available'", package)
    if not row or (version_id is not None and row["version_id"] != version_id):
        abort(404)
    return row


def ticket(row):
    return f"{row['package']}_{row['version_id']}"


def queue(row, refill=False):
    key = ticket(row)
    path = REQUESTS / (("get-" if refill else "add-") + key)
    if path.exists():
        return
    pending = query("SELECT COUNT(*) FROM jobs WHERE error IS NULL")[0]
    waiting = sum(1 for p in REQUESTS.iterdir() if p.name.startswith(("add-", "get-")))
    if pending + waiting >= MAX_QUEUE + (4 if refill else 0):
        abort(429)
    path.touch(exist_ok=True)


def state_for(row):
    package, version = row["package"], row["version_id"]
    result = {
        "package": package,
        "name": row["name"],
        "versionCode": row["code"],
        "versionId": version,
        "checked": row["checked"],
        "signer": row["signer"],
        "archiveUrl": REPO + "/" + ticket(row) + ".rustore",
        "summary": row["summary"],
        "icon": REPO + "/icons/" + ticket(row) + ".png" if row["icon"] else None,
        "warnings": warnings_for(package),
        "status": "available",
    }
    record = query("SELECT * FROM artifacts WHERE package=? AND version_id=?", package, version)
    if record:
        result.update(
            status="verified",
            sha256=record["sha256"],
            size=record["size"],
            warnings=warnings_for(package, json.loads(record["metadata"])["uses-permission"]),
        )
        # An artifact can be verified a few seconds before the next signing run.
        if query(
            "SELECT 1 FROM published_apks WHERE package=? AND sha256=?", package, record["sha256"]
        ):
            result.update(status="published", url=REPO + "/" + record["sha256"] + ".apk")
        return result
    job = query("SELECT * FROM jobs WHERE package=? AND version_id=?", package, version)
    if job and job["retry_at"] > time.time():
        result.update(status="unavailable", retryAt=job["retry_at"])
    elif (job and not job["error"]) or (REQUESTS / ("add-" + ticket(row))).exists():
        result.update(status="queued")
    return result


@app.after_request
def headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' https://static.rustore.ru; "
        "frame-ancestors 'none'; base-uri 'none'; object-src 'none'; form-action 'self'"
    )
    if response.status_code in {429, 503}:
        response.headers["Retry-After"] = "30"
    return response


@app.get("/healthz")
def health():
    info = query("SELECT * FROM publications WHERE name='fdroid'")
    if not info or not (PUBLIC / "index-v1.jar").is_file():
        return {"ready": False}, 503
    return {"ready": True, "packages": info["count"], "timestamp": info["timestamp"]}


@app.get("/api/v1/status")
def status():
    with closing(connect(readonly=True)) as db:
        scan = db.execute(
            """SELECT started,completed,checked,updated FROM scans WHERE completed IS NOT NULL
            ORDER BY completed DESC,id DESC LIMIT 1"""
        ).fetchone()
        discovery = db.execute(
            "SELECT completed,found FROM discoveries WHERE completed IS NOT NULL ORDER BY started DESC LIMIT 1"
        ).fetchone()
        summary = {k: v for k, v in db.execute("SELECT status,count(*) FROM apps GROUP BY status")}
        signed = {k: v for k, v in db.execute("SELECT name,count FROM publications")}
        last_checked = db.execute("SELECT min(checked) FROM apps").fetchone()[0]
        verified = db.execute(
            """SELECT count(*) FROM artifacts JOIN apps USING(package,version_id)
            WHERE status='available'"""
        ).fetchone()[0]
    return {
        "tracked": sum(summary.values()),
        "statuses": summary,
        "signed": signed,
        "verifiedRuStore": verified,
        "oldestCheck": last_checked,
        "lastCheck": dict(scan) if scan else None,
        "discovery": dict(discovery) if discovery else None,
    }


@app.get("/api/v1/apps/<package>")
def details(package):
    return state_for(available(package))


@app.post("/api/v1/apps/<package>/prepare")
def prepare(package):
    if request.headers.get("X-GoyimStore") != "prepare":
        abort(400)
    row = available(package)
    state = state_for(row)
    if state["status"] == "unavailable":
        return state, 409
    if state["status"] == "published":
        return state
    if state["status"] == "available":
        queue(row)
        state.update(status="queued")
    return state, 202


def search(term):
    if not 2 <= len(term) <= 210:
        return []
    with closing(connect(readonly=True)) as db:
        rows = db.execute(
            """SELECT apps.* FROM (
            SELECT package FROM search WHERE instr(folded, ?)
            ORDER BY package=? DESC, votes DESC, package LIMIT 20
        ) AS matches JOIN apps USING(package) WHERE status='available'""",
            (term.casefold(), term),
        )
        return [state_for(row) for row in rows]


@app.get("/api/v1/search")
def find():
    return {"results": search(request.args.get("q", "").strip())}


def client_release():
    release = CLIENT_DIR / "release.json"
    if release.is_file():
        return json.loads(release.read_text())["apk"]


@app.get("/GoyimStore.apk")
def release():
    current = client_release()
    if not current:
        abort(404)
    return send_file(
        CLIENT_DIR / current["apkName"],
        mimetype=APK_TYPE,
        as_attachment=True,
        download_name="GoyimStore.apk",
        conditional=True,
        etag=current["hash"],
    )


@app.get("/GoyimStore.apk.sha256")
def release_checksum():
    current = client_release()
    if not current:
        abort(404)
    return app.response_class(
        f"{current['hash']}  GoyimStore.apk\n",
        mimetype="text/plain",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/.well-known/assetlinks.json")
def asset_links():
    return [
        {
            "relation": ["delegate_permission/common.handle_all_urls"],
            "target": {
                "namespace": "android_app",
                "package_name": CLIENT,
                "sha256_cert_fingerprints": [CLIENT_CERT],
            },
        }
    ]


def pinned_url():
    return REPO + "?fingerprint=" + (PUBLIC / "fingerprint").read_text().strip()


@lru_cache(maxsize=2)
def qr_code(url):
    qr = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, border=4)
    output = io.BytesIO()
    qr.save(output)
    return output.getvalue()


@app.get("/repo.svg")
def qr():
    return app.response_class(qr_code(pinned_url()), mimetype="image/svg+xml")


@app.get("/")
@app.get("/fdroid/")
@app.get("/fdroid/repo")
@app.get("/fdroid/repo/")
@app.get("/app/")
def home():
    url = pinned_url()
    term = request.args.get("q", request.args.get("id", "")).strip()[:210]
    matches = search(term) if term else []
    if not term and query("SELECT 1 FROM apps WHERE package=? AND status='available'", MIR_PAY):
        matches = [state_for(available(MIR_PAY))]
    return render_template(
        "index.html",
        repository=REPO,
        url=url,
        fingerprint=url.split("=")[-1],
        deep_link=url.replace("https:", "fdroidrepos:"),
        apps=matches,
        term=term,
        client=client_release(),
        show_client=term.casefold() in {"goyimstore", CLIENT},
    )


@app.get("/fdroid/repo/<file>")
def file(file):
    if file in INDEX and (PUBLIC / file).is_file():
        return send_file(PUBLIC / file, conditional=True, max_age=0)
    if file.endswith(".rustore"):
        package, _, version = file[:-8].rpartition("_")
        if not version.isdecimal() or len(version) > 16:
            abort(404)
        row = available(package, int(version))
        try:
            link = RuStore().download(row["app_id"], row["code"], row["version_id"])
        except Unavailable:
            abort(409)
        except SourceError:
            abort(503)
        response = redirect(link.url, 307)
        response.headers["Cache-Control"] = "no-store"
        return response
    if not file.endswith(".apk") or not SIGNER.fullmatch(file[:-4]):
        abort(404)
    if (CLIENT_DIR / file).is_file():
        return send_file(
            CLIENT_DIR / file,
            mimetype=APK_TYPE,
            as_attachment=True,
            download_name="GoyimStore.apk",
            conditional=True,
            etag=file[:-4],
        )
    row = query(
        """SELECT package, version_id, artifacts.size FROM artifacts JOIN apps USING(package,version_id)
                   WHERE sha256=? AND status='available'""",
        file[:-4],
    )
    if not row:
        abort(404)
    path = STATE / "cache" / file
    if request.method == "HEAD" and not path.is_file():
        response = app.response_class(mimetype=APK_TYPE)
        response.content_length = row["size"]
        response.set_etag(file[:-4])
        response.headers["Accept-Ranges"] = "bytes"
        return response
    if not path.is_file():
        queue(row, refill=True)
        deadline = time.monotonic() + WAIT_FOR_APK
        while not path.is_file():
            if time.monotonic() >= deadline or query(
                "SELECT 1 FROM jobs WHERE package=? AND retry_at>unixepoch()", row["package"]
            ):
                abort(503)
            time.sleep(0.5)
    (REQUESTS / ("hit-" + file[:-4])).touch()
    try:
        return send_file(
            path,
            mimetype=APK_TYPE,
            as_attachment=True,
            download_name=row["package"] + ".apk",
            conditional=True,
            etag=file[:-4],
        )
    except FileNotFoundError:
        abort(503)


@app.get("/fdroid/repo/<density>/<filename>.png")
def icon(density, filename):
    if not re.fullmatch("icons(?:-(120|160|240|320|480|640))?", density):
        abort(404)
    if filename == "icon":
        return send_file(STATIC / "icon.png", mimetype="image/png")
    package, _, version = filename.rpartition("_")
    if not version.isdecimal() or len(version) > 16:
        abort(404)
    source = available(package, int(version))["icon"]
    if not source:
        abort(404)
    return redirect(cdn(source), 302)


@app.get("/fdroid/repo/<package>/en-US/phoneScreenshots/<int:version>_<int:i>.jpg")
def screenshot(package, version, i):
    urls = json.loads(available(package, version)["screenshots"])
    if i >= len(urls):
        abort(404)
    return redirect(cdn(urls[i]), 302)

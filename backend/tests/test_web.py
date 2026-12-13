import hashlib
import json

from conftest import NOW, PACKAGE

from goyimstore import storage, web, worker
from goyimstore.apk import Cache
from goyimstore.rustore import Download, SourceError, Unavailable

URL = "/api/v1/apps/" + PACKAGE
REPO = "/fdroid/repo/"
HEADERS = {"X-GoyimStore": "prepare"}


def test_repo_brand_search_and_warnings(http, available):
    result = http.get("/api/v1/search", query_string={"q": "отКРЫТЫЙ"}).json
    (match,) = result["results"]
    assert match["package"] == PACKAGE
    assert match["archiveUrl"] == storage.REPO + "/" + PACKAGE + "_901.rustore"
    assert match["signer"] == available["pinned"]
    assert match["status"] == "available"
    assert set(match["warnings"]) == {"ClosedSourceBuild", "UnreviewedBuild"}
    assert http.get("/api/v1/search?q=x").json["results"] == []
    assert http.get(URL).json == match
    assert (
        http.get(REPO + "icons-320/" + PACKAGE + "_901.png").location
        == "https://static.rustore.ru/icon"
    )
    assert (
        http.get(REPO + PACKAGE + "/en-US/phoneScreenshots/901_0.jpg").location
        == "https://static.rustore.ru/shot"
    )
    assert http.get(REPO + PACKAGE + "/en-US/phoneScreenshots/901_1.jpg").status_code == 404
    assert http.get(REPO + "icons/icon.png").mimetype == "image/png"
    assert http.get("/repo.svg").mimetype == "image/svg+xml"
    assert (
        http.get("/.well-known/assetlinks.json").json[0]["target"]["package_name"] == storage.CLIENT
    )
    for route in ["/", "/fdroid/repo", REPO, "/app/"]:
        page = http.get(route, query_string={"id": PACKAGE})
        assert page.status_code == 200 and b"GoyimStore" in page.data
        assert b"Treat as closed source" in page.data and b"Potentially harmful" in page.data
        assert b"Sync repositories" in page.data and b"fingerprint=" + b"A" * 64 in page.data
        assert b"fdroidrepos://" in page.data and b"Download GoyimStore" not in page.data


def test_direct_delivery_never_writes_a_cache_entry(http, db, tmp_path, available, monkeypatch):
    def download(_self, app, code, version):
        assert (app, code, version) == (25, 42, 901)
        return Download("https://static.rustore.ru/file?token=t", 10, "hash")

    monkeypatch.setattr(web.RuStore, "download", download)
    ticket = f"{REPO}{PACKAGE}_901.rustore"
    response = http.get(ticket)
    assert response.status_code == 307 and response.headers["Cache-Control"] == "no-store"
    assert response.location == "https://static.rustore.ru/file?token=t"
    assert not (tmp_path / "cache").exists() and not list(web.REQUESTS.iterdir())
    assert not db.execute("SELECT * FROM artifacts").fetchall()
    for path in [
        ticket.replace("901", "902"),
        REPO + "invalid.rustore",
        REPO + "catalog.sqlite3",
        REPO + "repo.p12",
    ]:
        assert http.get(path).status_code == 404

    def stale(*_):
        raise Unavailable("version changed")

    monkeypatch.setattr(web.RuStore, "download", stale)
    assert http.get(ticket).status_code == 409


def test_post_only_and_spool_is_bounded_validated_and_idempotent(
    http, db, available, tmp_path, monkeypatch
):
    cache = Cache(tmp_path)
    assert http.get(URL + "/prepare").status_code == 405
    assert http.post(URL + "/prepare").status_code == 400
    assert http.post("/api/v1/apps/com.fake/prepare", headers=HEADERS).status_code == 404
    monkeypatch.setattr(web, "MAX_QUEUE", 0)
    assert http.post(URL + "/prepare", headers=HEADERS).status_code == 429
    monkeypatch.setattr(web, "MAX_QUEUE", 1)
    for _ in range(2):
        response = http.post(URL + "/prepare", headers=HEADERS)
        assert response.status_code == 202 and response.json["status"] == "queued"
    assert len(list(web.REQUESTS.iterdir())) == 1
    for bad in ["add-com.unknown_901", "get-" + PACKAGE + "_99", "hit-.."]:
        (web.REQUESTS / bad).touch()
    worker.consume(db, cache, web.REQUESTS)
    assert not list(web.REQUESTS.iterdir())
    assert [tuple(r) for r in db.execute("SELECT package,version_id FROM jobs")] == [(PACKAGE, 901)]

    def offline(*_):
        raise SourceError("down")

    monkeypatch.setattr(cache, "prepare", offline)
    assert worker.work(db, cache, None)
    assert not worker.work(db, cache, None)
    assert http.get(URL).json["status"] == "unavailable"
    assert http.post(URL + "/prepare", headers=HEADERS).status_code == 409


def test_evicted_apk_head_is_lazy_and_get_prioritizes_verified_refill(
    http, db, available, tmp_path
):
    cache = Cache(tmp_path)
    binary = b"1234567890"
    sha = hashlib.sha256(binary).hexdigest()
    filename = sha + ".apk"
    url = REPO + filename
    with db:
        db.execute(
            "INSERT INTO artifacts VALUES (?,?,?,?,?,?)",
            (PACKAGE, 901, sha, len(binary), json.dumps({"uses-permission": []}), NOW),
        )
    assert http.get(URL).json["status"] == "verified"
    head = http.head(url)
    assert head.status_code == 200 and head.content_length == len(binary)
    assert not list(web.REQUESTS.iterdir())
    assert http.get(url).status_code == 503
    worker.consume(db, cache, web.REQUESTS)
    assert db.execute("SELECT requested FROM jobs").fetchone()[0] == 0
    (cache.directory / filename).write_bytes(binary)
    part = http.get(url, headers={"Range": "bytes=3-5"})
    assert part.status_code == 206 and part.data == b"456"
    assert part.get_etag() == (sha, False)
    assert (web.REQUESTS / ("hit-" + sha)).exists()
    assert http.get(url, headers={"If-None-Match": '"' + sha + '"'}).status_code == 304
    with db:
        db.execute("UPDATE apps SET version_id=902")
    assert http.get(url).status_code == 404

import hashlib

import pytest
from conftest import NOW, PACKAGE

from goyimstore import media
from goyimstore.rustore import SourceError


def test_measure_checks_origin_type_length_and_does_not_follow_redirects(monkeypatch):
    class Response:
        status_code = 200
        headers = {"Content-Type": "image/png"}

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def iter_content(self, _):
            yield b"img"
            yield b"data"

    response = Response()

    def get(url, **kwargs):
        assert url == "https://static.rustore.ru/icon"
        assert not kwargs["allow_redirects"] and kwargs["stream"]
        return response

    monkeypatch.setattr(media.requests, "get", get)
    url = "https://static-m.rustore.ru/icon"
    assert media.measure(url) == (hashlib.sha256(b"imgdata").hexdigest(), 7)
    with pytest.raises(SourceError):
        media.measure("https://example.com/icon")
    response.status_code = 302
    with pytest.raises(SourceError):
        media.measure(url)
    response.status_code = 200
    response.headers = {"Content-Type": "text/html"}
    with pytest.raises(SourceError):
        media.measure(url)
    response.headers = {"Content-Type": "image/jpeg"}
    monkeypatch.setattr(media, "MAX_BYTES", 4)
    with pytest.raises(SourceError):
        media.measure(url)


def test_images_only_for_prepared_packages_and_failed_images_can_retry(db, available, monkeypatch):
    def offline(_):
        raise SourceError("offline")

    monkeypatch.setattr(media, "measure", offline)
    monkeypatch.setattr(media.time, "time", lambda: NOW)
    assert not media.refresh_one(db)
    with db:
        db.execute(
            "INSERT INTO artifacts VALUES (?,?,?,?,?,?)",
            (PACKAGE, 901, "f" * 64, 500, "{}", NOW),
        )
    assert media.refresh_one(db) and media.refresh_one(db)
    assert not media.refresh_one(db)
    assert db.execute("SELECT COUNT(*) FROM media WHERE sha256 IS NOT NULL").fetchone()[0] == 0
    monkeypatch.setattr(media.time, "time", lambda: NOW + 3601)
    monkeypatch.setattr(media, "measure", lambda _: ("a" * 64, 10))
    assert media.refresh_one(db)
    assert db.execute("SELECT COUNT(*) FROM media WHERE sha256 IS NOT NULL").fetchone()[0] == 1
    with db:
        db.execute("UPDATE apps SET version_id=902")
    assert not media.refresh_one(db) and not list(media.sources(db))

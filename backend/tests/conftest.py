from contextlib import closing

import pytest

from goyimstore import catalog, publish, storage, web

PACKAGE = "org.example.public_source"
SIGNER = "b" * 64
NOW = 1_780_000_000


def app(package=PACKAGE, **overrides):
    data = {
        "packageName": package,
        "name": "Открытый код",
        "description": "Open source project",
        "price": 0,
        "id": 25,
        "versionCode": 42,
        "versionId": 901,
        "signatures": [SIGNER.upper()],
        "installationSource": "rustore",
        "fileSize": 1000,
        "minSdkVersion": 24,
        "rating": {"votes": 23},
        "categories": ["OPEN_SOURCE"],
        "iconUrl": "https://static-m.rustore.ru/icon",
        "screenshots": [
            {"type": "SCREENSHOT", "url": "https://static.rustore.ru/shot", "ordinal": 0},
            {"type": "SCREENSHOT", "url": "https://example.org/bad", "ordinal": 1},
        ],
    }
    return data | overrides


class Source:
    def __init__(self, *rows):
        self.items = {r["packageName"]: r for r in rows}
        self.calls = []

    def batch(self, names):
        self.calls.append(list(names))
        return [self.items[n] for n in names if n in self.items]


@pytest.fixture
def db(tmp_path):
    with closing(storage.connect(tmp_path)) as db:
        yield db


@pytest.fixture
def available(db):
    catalog.register(db, {PACKAGE: "apps"}, NOW)
    catalog.check_batch(db, Source(app()), [PACKAGE], NOW)
    return db.execute("SELECT * FROM apps WHERE package=?", (PACKAGE,)).fetchone()


@pytest.fixture
def http(tmp_path, monkeypatch, db):
    for subdir in ["requests", "client", "public", "keys"]:
        (tmp_path / subdir).mkdir(exist_ok=True)
    (tmp_path / "public" / "fingerprint").write_text("A" * 64 + "\n")
    for module in (web, publish):
        monkeypatch.setattr(module, "STATE", tmp_path)
        monkeypatch.setattr(module, "PUBLIC", tmp_path / "public")
        monkeypatch.setattr(module, "CLIENT_DIR", tmp_path / "client")
    monkeypatch.setattr(publish, "KEYS", tmp_path / "keys")
    monkeypatch.setattr(web, "REQUESTS", tmp_path / "requests")
    monkeypatch.setattr(web, "connect", lambda **args: storage.connect(tmp_path, **args))
    monkeypatch.setattr(web, "WAIT_FOR_APK", 0)
    monkeypatch.setitem(web.app.config, "TESTING", True)
    return web.app.test_client()

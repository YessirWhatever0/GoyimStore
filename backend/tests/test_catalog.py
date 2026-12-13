import json
from datetime import UTC, datetime
from xml.etree import ElementTree

import pytest
from conftest import NOW, PACKAGE, SIGNER, Source, app

from goyimstore import catalog, storage
from goyimstore.rustore import RuStore, SourceError, Unavailable, cdn, package_name
from goyimstore.warnings import MIR_PAY


def test_recursive_sitemaps_are_scoped_and_deduplicated(db, monkeypatch):
    def xml(tag, urls):
        node = "sitemap" if tag == "sitemapindex" else "url"
        items = "".join(f"<{node}><loc>{url}</loc></{node}>" for url in urls)
        return ElementTree.fromstring(f'<{tag} xmlns="urn:map">{items}</{tag}>')

    origin = "https://www.rustore.ru/catalog/app/"
    pages = {
        "/sitemap.xml": xml(
            "sitemapindex",
            [
                origin + "sitemap-games.xml",
                origin + "sitemap-apps.xml",
                "https://example.org/catalog/app/sitemap-apps-2.xml",
                origin + "sitemap-other.xml",
            ],
        ),
        "/catalog/app/sitemap-apps.xml": xml(
            "sitemapindex",
            [
                origin + "sitemap-apps-1.xml",
                origin + "sitemap-apps.xml",
            ],
        ),
        "/catalog/app/sitemap-apps-1.xml": xml(
            "urlset",
            [
                origin + PACKAGE,
                origin + PACKAGE + "/reviews",
                origin + "bad-name",
                origin + storage.CLIENT,
                "https://example.org/catalog/app/com.example.fake",
            ],
        ),
        "/catalog/app/sitemap-games.xml": xml(
            "urlset", [origin + PACKAGE, origin + "com.example.game"]
        ),
    }
    api = RuStore()
    monkeypatch.setattr(api, "sitemap", pages.__getitem__)
    catalog.discover(db, api, NOW)
    assert dict(db.execute("SELECT package,source FROM apps")) == {
        PACKAGE: "apps",
        "com.example.game": "games",
    }
    assert db.execute("SELECT found FROM discoveries").fetchone()[0] == 2


def test_partial_discovery_preserves_old_and_new_packages(db, available):
    class Incomplete:
        @staticmethod
        def discover():
            yield "apps", {"org.new.example"}
            raise SourceError("source offline")

    with pytest.raises(SourceError):
        catalog.discover(db, Incomplete(), NOW)
    assert dict(db.execute("SELECT package,status FROM apps")) == {
        PACKAGE: "available",
        "org.new.example": "pending",
    }
    assert tuple(db.execute("SELECT completed,found,error FROM discoveries").fetchone()) == (
        None,
        1,
        "source offline",
    )


def test_known_apps_are_checked_before_discovery_and_restarts_resume(db, monkeypatch):
    api = Source(app(), app(MIR_PAY), app("org.example.new"))
    monkeypatch.setattr(catalog.time, "time", lambda: NOW)
    catalog.register(db, {PACKAGE: "apps"}, NOW)

    def discover():
        assert api.calls == [[PACKAGE, MIR_PAY]]
        yield "games", {"org.example.new"}

    api.discover = discover
    catalog.refresh(db, api, NOW)
    catalog.refresh(db, api, NOW)
    assert api.calls == [[PACKAGE, MIR_PAY], ["org.example.new"]]
    assert db.execute("SELECT sum(checked) FROM scans").fetchone()[0] == 3
    assert catalog.boundary(datetime(2026, 12, 14, 0, 59, tzinfo=UTC), 1) == int(
        datetime(2026, 12, 13, 1, tzinfo=UTC).timestamp()
    )
    assert catalog.boundary(datetime(2026, 12, 14, 1, 0, tzinfo=UTC), 1) == int(
        datetime(2026, 12, 14, 1, tzinfo=UTC).timestamp()
    )


def test_version_and_signer_pins_survive_bad_successive_updates(db, available):
    assert available["pinned"] == SIGNER and available["status"] == "available"
    assert json.loads(available["screenshots"]) == ["https://static.rustore.ru/shot"]
    for day, (code, cert, expected) in enumerate(
        [
            (55, SIGNER, "available"),
            (99, "a" * 64, "signer_changed"),
            (43, SIGNER, "rollback"),
            (44, SIGNER, "rollback"),
            (56, SIGNER, "available"),
        ],
        1,
    ):
        source = Source(app(versionCode=code, versionId=901 + day, signatures=[cert]))
        assert catalog.check_batch(db, source, [PACKAGE], NOW + day * 86400) == (1, 1)
        assert tuple(db.execute("SELECT status,pinned FROM apps").fetchone()) == (expected, SIGNER)
        assert db.execute("SELECT COUNT(*) FROM search").fetchone()[0] == (expected == "available")
    assert db.execute("SELECT COUNT(*) FROM history").fetchone()[0] == 6


def test_missing_requires_distinct_days_and_independent_source_check(db, available):
    with pytest.raises(SourceError):
        catalog.check_batch(db, Source(), [PACKAGE], NOW)
    assert db.execute("SELECT misses FROM apps").fetchone()[0] == 0
    source = Source(app(MIR_PAY))
    for stamp in [NOW, NOW + 100]:
        catalog.check_batch(db, source, [PACKAGE], stamp)
        assert tuple(db.execute("SELECT status,misses FROM apps").fetchone()) == ("available", 1)
    catalog.check_batch(db, source, [PACKAGE], NOW + 86400)
    assert tuple(db.execute("SELECT status,misses FROM apps").fetchone()) == ("missing", 2)
    assert not db.execute("SELECT * FROM search").fetchall()
    catalog.check_batch(db, Source(app()), [PACKAGE], NOW + 86401)
    assert tuple(db.execute("SELECT status,misses FROM apps").fetchone()) == ("available", 0)


def test_refresh_partial_search_table(db, available):
    with db:
        db.execute("DELETE FROM search")
    storage.refresh_search(db)
    storage.refresh_search(db)
    assert db.execute("SELECT folded FROM search").fetchone()[0] == "открытый код " + PACKAGE
    assert db.execute("SELECT revision FROM revisions").fetchone()[0] == 1


@pytest.mark.parametrize(
    ("fields", "status"),
    [
        ({"price": 500}, "paid"),
        ({"price": None}, "unavailable"),
        ({"signatures": ["invalid"]}, "unavailable"),
        ({"fileSize": 0}, "unavailable"),
        ({"installationSource": "external"}, "unavailable"),
        ({"preordered": True}, "preorder"),
        ({"versionCode": 43}, "rollback"),
    ],
)
def test_unavailable_packages_are_still_tracked(available, fields, status):
    assert catalog.normalize(app(**fields), available)["status"] == status


def test_download_enforces_origin_and_current_release(monkeypatch):
    api = RuStore()
    reply = {
        "appId": 25,
        "versionCode": 42,
        "versionId": 901,
        "downloadUrls": [
            {"url": "https://static-m.rustore.ru/file?token=abc#fragment", "size": 20}
        ],
    }

    def request(url, data):
        assert data["withoutSplits"] and data["appId"] == 25
        return reply

    monkeypatch.setattr(api, "request", request)
    assert api.download(25, 42, 901).url == "https://static.rustore.ru/file?token=abc"
    with pytest.raises(Unavailable):
        api.download(25, 42, 902)
    reply["downloadUrls"] *= 2
    with pytest.raises(Unavailable):
        api.download(25, 42, 901)
    for url in [
        "http://static.rustore.ru/a",
        "https://static.rustore.ru.evil.org/file",
        "https://evil.org@static.rustore.ru/a",
        "https://static.rustore.ru/\n",
    ]:
        with pytest.raises(SourceError):
            cdn(url)
    assert not any(map(package_name, ["../foo", "a..b", "package", "a.b/..", "a." + "a" * 209]))

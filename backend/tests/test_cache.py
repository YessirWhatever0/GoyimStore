import hashlib
import io
import os
import subprocess
import zipfile

import pytest
import xxhash
from conftest import NOW, PACKAGE, SIGNER, Source, app

from goyimstore import apk, catalog, worker
from goyimstore.rustore import Download, SourceError, Unavailable


def archive(**entries):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as z:
        for name, value in entries.items():
            z.writestr(name, value)
    return output.getvalue()


def source(data):
    return Download("https://static.rustore.ru/object", len(data), xxhash.xxh64(data).hexdigest())


class Response:
    status_code = 200

    def __init__(self, data):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def iter_content(self, size):
        yield self.data[:3]
        yield self.data[3:]


def test_wrapped_and_raw_apks_are_extracted_without_filenames(tmp_path, db, monkeypatch):
    cache = apk.Cache(tmp_path)
    raw = archive(**{"AndroidManifest.xml": b"Android", "classes.dex": b"classes"})
    wrapped = archive(**{"../../release.apk": raw, "baseline.prof": b"data"})
    for data in [raw, wrapped]:
        monkeypatch.setattr(apk.requests, "get", lambda *_, data=data, **kw: Response(data))
        result = cache.fetch(db, source(data), tmp_path)
        assert result.read_bytes() == raw
        assert result.name == "verified.apk"
        result.unlink()
    assert not (tmp_path / "source").exists()
    assert not (tmp_path.parent / "release.apk").exists()


@pytest.mark.parametrize(
    "names", [("base.apk", "extra.apk"), ("release.apk", "app.obb"), ("no_apk",)]
)
def test_split_and_incomplete_packages_are_rejected(tmp_path, db, monkeypatch, names):
    data = archive(**{name: b"test" for name in names})
    monkeypatch.setattr(apk.requests, "get", lambda *_, **kw: Response(data))
    with pytest.raises(Unavailable):
        apk.Cache(tmp_path).fetch(db, source(data), tmp_path)


def test_wrong_length_checksums_and_temporary_space_budget(tmp_path, db, monkeypatch):
    data = archive(**{"release.apk": b"A" * 2048})
    monkeypatch.setattr(apk.requests, "get", lambda *_, **kw: Response(data))
    cache = apk.Cache(tmp_path, 2000)
    for wrong in [source(b"B" * len(data)), source(data[:-1]), source(data + b".")]:
        with pytest.raises(SourceError):
            cache.fetch(db, wrong, tmp_path)
    with pytest.raises(Unavailable):
        cache.fetch(db, source(data), tmp_path)
    assert not (tmp_path / "verified.apk").exists()


def test_eviction_removes_old_versions_then_least_recently_used(tmp_path, db):
    cache = apk.Cache(tmp_path, 20)
    packages = ["org.test." + letter for letter in "abc"]
    catalog.register(db, dict.fromkeys(packages, "apps"), NOW)
    catalog.check_batch(db, Source(*(app(p) for p in packages)), packages, NOW)
    files = []
    for i, name in enumerate(packages):
        sha = f"{i:064x}"
        path = cache.directory / (sha + ".apk")
        path.write_bytes(b"0123456789")
        os.utime(path, (NOW + i, NOW + i))
        files.append(path)
        with db:
            db.execute(
                "INSERT INTO artifacts VALUES (?,?,?,?,?,?)", (name, 901, sha, 10, "{}", NOW)
            )
    (cache.directory / ".work-crashed").mkdir()
    requests = tmp_path / "requests"
    requests.mkdir()
    (requests / ("hit-" + files[0].stem)).touch()
    worker.consume(db, cache, requests)
    worker.maintain(db, cache)
    assert set(cache.directory.iterdir()) == {files[0], files[2]}
    assert not db.execute("SELECT * FROM jobs").fetchall()
    catalog.check_batch(
        db, Source(app(packages[2], versionId=902, versionCode=43)), [packages[2]], NOW + 1
    )
    worker.maintain(db, cache)
    assert list(cache.directory.iterdir()) == [files[0]]
    assert tuple(db.execute("SELECT package,version_id FROM jobs").fetchone()) == (packages[2], 902)
    assert cache.prune(db, 15) == 0
    assert not list(cache.directory.iterdir())


def test_refill_requires_identical_content_and_current_metadata(
    tmp_path, db, available, monkeypatch
):
    cache = apk.Cache(tmp_path)
    binary = b"APK bytes"
    details = app() | {"appId": 25, "signatures": [SIGNER]}

    class Api:
        def details(self, _):
            return details

        def download(self, *_):
            return source(binary)

    def fake_fetch(_db, link, tmp):
        path = tmp / "verified.apk"
        path.write_bytes(binary)
        return path

    monkeypatch.setattr(cache, "fetch", fake_fetch)
    monkeypatch.setattr(apk, "inspect", lambda *args: {"versionName": "1.0", "uses-permission": []})
    digest = cache.prepare(db, Api(), PACKAGE, 901)
    assert digest == hashlib.sha256(binary).hexdigest()
    apk_file = cache.directory / (digest + ".apk")
    apk_file.write_bytes(b"corrupt")
    assert cache.prepare(db, Api(), PACKAGE, 901) == digest
    assert apk_file.read_bytes() == binary
    apk_file.unlink()
    binary = b"changed"
    with pytest.raises(Unavailable, match="different bytes"):
        cache.prepare(db, Api(), PACKAGE, 901)
    details["price"] = 100
    with pytest.raises(Unavailable, match="no longer match"):
        cache.prepare(db, Api(), PACKAGE, 901)
    assert not list(cache.directory.iterdir())
    assert db.execute("SELECT sha256 FROM artifacts").fetchone()[0] == digest


def test_apk_inspection_rejects_mismatched_metadata_or_split(monkeypatch, tmp_path):
    cert = f"Signer #1 certificate SHA-256 digest: {SIGNER}\n"
    manifest = f"package: name='{PACKAGE}' versionCode='42' versionName='1.0'"

    def run(command, **kwargs):
        assert kwargs["check"]
        value = cert if command[0] == "apksigner" else manifest
        return subprocess.CompletedProcess(command, 0, stdout=value.encode())

    monkeypatch.setattr(apk.subprocess, "run", run)
    path = tmp_path / "app.apk"
    assert apk.inspect(path, PACKAGE, 42, SIGNER)["versionName"] == "1.0"
    for package, code, signer in [
        (PACKAGE, 41, SIGNER),
        (PACKAGE, 42, "a" * 64),
        ("org.other", 42, SIGNER),
    ]:
        with pytest.raises(Unavailable):
            apk.inspect(path, package, code, signer)
    manifest += " split='config.arm64'"
    with pytest.raises(Unavailable):
        apk.inspect(path, PACKAGE, 42, SIGNER)

import hashlib
import json
import subprocess
import zipfile

import pytest
from conftest import NOW, PACKAGE, SIGNER

from goyimstore import client, media, publish, storage
from goyimstore.warnings import MIR_PAY, warned_description, warnings_for


def manifest():
    return {
        "signer": SIGNER,
        "versionCode": 42,
        "versionName": "4.2",
        "minSdkVersion": 24,
        "targetSdkVersion": 36,
        "uses-permission": [["android.permission.CAMERA", None]],
        "description": "Open source upstream <script>example()</script>",
        "authorName": "Example",
        "whatsNew": "New features",
        "added": NOW * 1000,
        "updated": NOW * 1000,
    }


def test_oss_upstream_still_receives_build_warnings(available):
    assert set(warnings_for(PACKAGE)) == {"ClosedSourceBuild", "UnreviewedBuild"}
    assert {"ClosedSourceBuild", "UnreviewedBuild", "NonFreeNet", "UpstreamNonFree"} <= set(
        warnings_for(MIR_PAY)
    )
    text = warned_description(PACKAGE, "A public project", [])
    assert "Treat as closed source" in text["en-US"]
    assert "malicious code" in text["en-US"] and "вредоносный код" in text["ru"]
    app, release = publish.native_entry(dict(available) | {"sha256": None})
    assert "ClosedSourceBuild" in app["antiFeatures"]
    assert app["license"] == "Unknown"
    assert "hash" not in release
    assert release["apkName"] == PACKAGE + "_901.rustore"
    assert release["signer"] == SIGNER


def test_sign_real_indexes_and_detect_metadata_changes(db, available, http, tmp_path, monkeypatch):
    keys = tmp_path / "keys"
    password = keys / "repo.pass"
    password.write_text("ephemeral-test-password\n")
    args = ["-alias", "repo", "-storepass:file", str(password), "-keystore", str(keys / "repo.p12")]
    subprocess.run(
        [
            "keytool",
            "-genkeypair",
            "-keyalg",
            "RSA",
            "-keysize",
            "2048",
            "-dname",
            "CN=temporary test key",
            "-validity",
            "1",
            "-storetype",
            "PKCS12",
            *args,
        ],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["keytool", "-exportcert", "-rfc", "-file", str(keys / "repo.crt"), *args],
        check=True,
        capture_output=True,
    )
    sha = "a" * 64
    with db:
        db.execute(
            "INSERT INTO artifacts VALUES (?,?,?,?,?,?)",
            (PACKAGE, 901, sha, 500, json.dumps(manifest()), NOW),
        )
    publish.publish(db)
    public = tmp_path / "public"
    assert (public / "fingerprint").read_text().strip() == publish.fingerprint()
    stamps = dict(db.execute("SELECT name,timestamp FROM publications"))
    assert set(stamps) == {"fdroid", "catalog"}
    with zipfile.ZipFile(public / "index-v1.jar") as jar:
        assert jar.read("index-v1.json") == (public / "index-v1.json").read_bytes()
        v1 = json.loads(jar.read("index-v1.json"))
    assert v1["repo"]["name"] == "GoyimStore" and v1["repo"]["icon"] == "icon.png"
    assert v1["apps"][0]["summary"].startswith("Treat as closed source")
    assert "&lt;script&gt;" in v1["apps"][0]["description"]
    assert "ClosedSourceBuild" in v1["packages"][PACKAGE][0]["antiFeatures"]
    with zipfile.ZipFile(public / "catalog.jar") as jar:
        native = json.loads(jar.read("catalog.json"))
    assert "ClosedSourceBuild" in native["apps"][0]["antiFeatures"]
    assert native["apps"][0]["release"]["hash"] == sha
    with zipfile.ZipFile(public / "entry.jar") as jar:
        entry = json.loads(jar.read("entry.json"))
    index = (public / "index-v2.json").read_bytes()
    assert entry["index"]["sha256"] == hashlib.sha256(index).hexdigest()
    assert entry["index"]["size"] == len(index)
    data = json.loads(index)
    assert data["repo"]["name"]["ru"] == "GoyimStore"
    icon = http.get("/fdroid/repo/icons/icon.png").data
    assert data["repo"]["icon"]["en-US"] == {
        "name": "/icons/icon.png",
        "size": len(icon),
        "sha256": hashlib.sha256(icon).hexdigest(),
    }
    assert "icon" not in data["packages"][PACKAGE]["metadata"]
    assert "screenshots" not in data["packages"][PACKAGE]["metadata"]
    version = data["packages"][PACKAGE]["versions"][sha]
    assert set(version["antiFeatures"]) == {
        "ClosedSourceBuild",
        "UnreviewedBuild",
        "SensitivePermissions",
    }
    assert "camera" in version["antiFeatures"]["SensitivePermissions"]["en-US"]
    assert version["file"]["size"] == 500
    assert version["file"]["name"] == "/" + sha + ".apk"
    publish.publish(db)
    assert dict(db.execute("SELECT name,timestamp FROM publications")) == stamps
    assert http.get("/healthz").json["ready"] is True
    assert http.get("/api/v1/status").json["verifiedRuStore"] == 1
    assert http.get("/api/v1/apps/" + PACKAGE).json["status"] == "published"
    assert http.get("/fdroid/repo/index-v1.jar").status_code == 200
    monkeypatch.setattr(
        media, "measure", lambda url: (hashlib.sha256(url.encode()).hexdigest(), len(url))
    )
    assert media.refresh_one(db) and media.refresh_one(db)
    assert not media.refresh_one(db)
    publish.publish(db)
    public_v2 = json.loads((public / "index-v2.json").read_bytes())
    metadata = public_v2["packages"][PACKAGE]["metadata"]
    for image, url in [
        (metadata["icon"]["en-US"], available["icon"]),
        (metadata["screenshots"]["phone"]["en-US"][0], json.loads(available["screenshots"])[0]),
    ]:
        assert http.get("/fdroid/repo" + image["name"]).location == url
        assert image["sha256"] == hashlib.sha256(url.encode()).hexdigest()
        assert image["size"] == len(url)
    # Artwork changes must not rebuild the larger companion catalog.
    new_stamps = dict(db.execute("SELECT name,timestamp FROM publications"))
    assert new_stamps["catalog"] == stamps["catalog"] and new_stamps["fdroid"] > stamps["fdroid"]
    with db:
        db.execute("UPDATE apps SET status='signer_changed'")
        storage.changed(db)
    publish.publish(db)
    assert dict(db.execute("SELECT name,count FROM publications")) == {"fdroid": 0, "catalog": 0}
    assert not db.execute("SELECT * FROM published_apks").fetchall()
    assert http.get("/fdroid/repo/" + sha + ".apk").status_code == 404


def test_client_signer_is_separate_and_version_must_increase(tmp_path, monkeypatch, http):
    path = tmp_path / "release.apk"
    path.write_bytes(b"client")
    directory = tmp_path / "client"

    def inspect(apk, package, code, signer):
        assert package == storage.CLIENT
        assert signer == storage.CLIENT_CERT.lower().replace(":", "")
        return manifest() | {"versionCode": code, "signer": signer}

    monkeypatch.setattr(client, "inspect", inspect)
    assert http.get("/GoyimStore.apk").status_code == 404
    assert http.get("/GoyimStore.apk.sha256").status_code == 404
    sha = client.install(path, 1, directory)
    assert client.install(path, 1, directory) == sha
    app, apk = publish.client_entry()
    assert "antiFeatures" not in publish.as_v2(app, apk)["versions"][sha]
    assert http.get("/GoyimStore.apk").data == b"client"
    assert http.get("/GoyimStore.apk.sha256").text == f"{sha}  GoyimStore.apk\n"
    for route in ["/app/?id=" + storage.CLIENT, "/?q=GoyimStore"]:
        response = http.get(route)
        assert sha in response.text and "Built by GoyimStore" in response.text
        assert "No matching apps" not in response.text
    assert http.get("/fdroid/repo/" + sha + ".apk").data == b"client"
    path.write_bytes(b"new")
    with pytest.raises(ValueError):
        client.install(path, 1, directory)
    assert client.install(path, 2, directory) != sha
    assert http.get("/GoyimStore.apk").data == b"new"

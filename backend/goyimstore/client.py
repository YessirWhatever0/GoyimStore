"""Install a pre-signed GoyimStore release in the first-party download directory."""

import argparse
import json
import shutil
import tempfile
import time
from pathlib import Path

from .apk import digest, inspect
from .storage import BASE_URL, CLIENT, CLIENT_CERT, CLIENT_DIR


def install(path, code, directory=CLIENT_DIR):
    signer = CLIENT_CERT.replace(":", "").lower()
    apk = inspect(path, CLIENT, code, signer)
    sha = digest(path)
    name = sha + ".apk"
    stamp = int(time.time() * 1000)
    added = stamp
    current = directory / "release.json"
    if current.exists():
        previous = json.loads(current.read_text())
        if previous["apk"]["hash"] == sha:
            return sha
        if code <= previous["apk"]["versionCode"]:
            raise ValueError("Increase versionCode before publishing a different APK")
        added = previous["app"]["added"]
    source = "https://github.com/YessirWhatever0/GoyimStore"
    app = {
        "packageName": CLIENT,
        "name": "GoyimStore",
        "icon": "icon.png",
        "summary": "Browse RuStore and signed F-Droid repositories",
        "description": "A fork of Droid-ify with daily RuStore updates and on-demand downloads. "
        "Treat all RuStore builds as closed source. They may contain malicious code.",
        "added": added,
        "lastUpdated": stamp,
        "categories": ["App Store"],
        "license": "GPL-3.0-or-later",
        "webSite": BASE_URL,
        "sourceCode": source,
        "suggestedVersionCode": str(code),
    }
    apk.update(
        packageName=CLIENT,
        added=stamp,
        size=path.stat().st_size,
        apkName=name,
        hash=sha,
        hashType="sha256",
    )
    with tempfile.TemporaryDirectory(dir=directory) as work:
        file = Path(work) / name
        shutil.copyfile(path, file)
        if digest(file) != sha:
            raise OSError("Release changed while copying")
        file.replace(directory / name)
        meta = Path(work) / "release.json"
        meta.write_text(json.dumps({"app": app, "apk": apk}, ensure_ascii=False))
        meta.replace(current)
    return sha


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=Path)
    parser.add_argument("version_code", type=int)
    args = parser.parse_args()
    print(install(args.apk, args.version_code))


if __name__ == "__main__":
    main()

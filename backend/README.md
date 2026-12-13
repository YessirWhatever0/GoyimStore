# GoyimStore backend

The service uses SQLite, Docker Compose and an existing Traefik reverse proxy. It exposes the website and F-Droid repository on [goyimstore.whtwr.me](https://goyimstore.whtwr.me). The Android app and repository have different signing keys.

## Services

| Service | Responsibility | Persistent access |
| --- | --- | --- |
| `catalog` | Read public sitemaps and batch-check tracked packages at 01:00 UTC every day | Read and write `state` |
| `cache` | Verify on-demand standalone APKs, refresh requested releases and evict files | Read and write `state` and `requests` |
| `publisher` | Sign changed indexes and the companion catalog every 20 seconds when needed, with networking disabled | Write `state`, read `keys` and `client` |
| `web` | Serve the website, JSON, signed indexes, APKs and redirects | Read `state` and `client`, write only the request queue |

The containers run as UID and GID 10001, with read-only root filesystems. The web service has no direct access to either private key. The server never needs the Android private key.

## Deploy

Use the repository's `backend` directory as the Compose project. The existing installation uses `/opt/goyimstore`. On an upgrade, copy the application code, Dockerfile, Compose file and scripts into this directory. Preserve the instance's `keys`, `state`, `requests` and `client` directories.

For a **fresh instance only**, run these commands as an administrator from the deployment directory. They assume Docker Compose, OpenSSL, `setpriv` and a Traefik network called `proxy` already exist.

```sh
install -d -o 10001 -g 10001 -m 0750 state requests client
install -d -o 10001 -g 10001 -m 0700 keys
setpriv --reuid=10001 --regid=10001 --clear-groups ./create-repo-key.sh
```

Record the printed SHA-256 fingerprint. A new key changes the repository identity. Never generate a replacement on an existing installation. Restore the original key from backup.

Traefik needs the `websecure` entrypoint and `letsencrypt` resolver used in [compose.yaml](compose.yaml). For a different domain, update the router host rules and set `PUBLIC_URL` on all services. Also change the pinned address and fingerprint in [Repository.kt](../app/src/main/kotlin/com/looker/droidify/model/Repository.kt), the app-link hosts in the manifest and Deeplinks.kt, and the advertised URLs. A different client signing key also requires changing `CLIENT_CERT` in [storage.py](goyimstore/storage.py).

```sh
docker compose config --quiet
docker compose build catalog web
docker compose up -d --no-build
docker compose ps
docker compose logs --tail=50 catalog cache publisher web
```

On an empty instance the first metadata check seeds Mir Pay. The publisher can create an empty signed index before the first APK arrives. Use [the status endpoint](https://goyimstore.whtwr.me/api/v1/status) to distinguish service readiness from catalog coverage. For an update limited to the website, build and recreate only `web`.

## Discovery and checks

The implementation follows [OpenStore's public API calls](https://codeberg.org/mi6e4ka/openstore/src/commit/d87d1613a3917f1530bdb6d9487e0e3493a9a066/app/src/main/java/dev/mi6e4ka/openstore/data/api/ApiService.kt). It uses the following resources.

| Resource | Purpose |
| --- | --- |
| `https://www.rustore.ru/sitemap.xml` | Walk nested catalog indexes and keep unique Android package names. Ignore unrelated pages and foreign origins. |
| `POST /v2/showcase/store-app` | Check up to 250 package IDs at once, including packages with no version change. |
| `GET /applicationData/overallInfo/{package}` | Check the selected release and fetch detailed metadata before preparing an APK for F-Droid. |
| `POST /v3/showcase/apps/download-link` | Request a fresh standalone download URL for the selected version. |

The API base is `https://backapi.rustore.ru`. There is no account token. Coverage depends on the public sitemap and what RuStore returns for the configured device profile. Private listings and device-specific variants can be missing. Package discovery makes no APK requests.

The catalog checks known IDs first, discovers new IDs, then checks the new ones. A failed discovery cannot remove records. Checks commit in batches, so a restart resumes with the remaining IDs. Interrupted sitemap reads can reuse valid pages for six hours. The worker backs off on throttling and retries a failed run after 15 minutes. A previously available package becomes missing after omissions on two separate UTC days. Known packages stay in the daily check list.

A first-seen signing key is trusted provisionally and pinned. Mir Pay also has a separately configured pin. Version rollbacks and signer changes put packages on hold. Investigate these with the publisher before changing a pin. No signature check proves that a binary is safe or reproducible.

For operations that need a manual refresh, run these from the deployment directory. Avoid starting a second scan during an active one.

```sh
docker compose exec -T cache python3 -m goyimstore.apk --metadata-only ru.nspk.mirpay
docker compose exec -T cache python3 -m goyimstore.apk ru.nspk.mirpay
docker compose exec -T catalog python3 -m goyimstore.catalog --check-only
```

The first command tracks one package. The second also prepares it. The last checks every known ID and skips discovery.

## Indexes and downloads

F-Droid v1 uses `index-v1.jar`. F-Droid v2 uses a signed `entry.jar` containing the SHA-256 and length of `index-v2.json`. Every APK in those indexes has a real SHA-256 and size. The publisher signs with `jarsigner` and checks each JAR before replacing public files. It never modifies or re-signs RuStore APKs.

The v2 index also signs the digest and size of each referenced image. The cache worker streams icons and screenshots for prepared releases when idle and records their hashes. It discards the image bytes and retries failed images after an hour. Until then the publisher omits any unverified images from v2. F-Droid 2.0.3 can preview an index with missing image hashes but rejects it on sync. Check that the **Show apps** screen is populated after adding a repository.

The separate `catalog.jar` is for GoyimStore. It carries a signed package, version and signer for each eligible release. A direct download uses a version-specific `.rustore` path that redirects to a short-lived URL on RuStore's CDN. The app extracts a single APK from a wrapper if necessary and checks it against the signed metadata. RuStore's archive checksum cannot substitute for an APK SHA-256. A direct browser download bypasses the app's checks.

For standard F-Droid clients the cache worker checks the source archive, runs `apksigner verify` and reads the package name, version and manifest with `aapt`. It refuses changed releases, unexpected signing keys, multiple APKs and expansion bundles. The worker can reject paid apps, split-only packages or archives larger than 3 GB even if metadata is available.

The cache limit is 20,000,000,000 bytes, including space reserved for an in-progress archive and extracted APK. Maintenance runs every 30 seconds when the worker is idle. Superseded files go first, then the least recently used files. Metadata and signing keys are outside the APK cache. An evicted APK stays indexed and is fetched again only on demand. A refill must match its original SHA-256. A client may need to retry a large, slow refill. Previously prepared packages and the Mir Pay seed are automatically prepared again when a new release is observed.

## HTTP endpoints

| Method and path | Behavior |
| --- | --- |
| `GET /healthz` | Availability of the signed F-Droid repository |
| `GET /api/v1/status` | Tracked packages by status, published counts, oldest check, last completed check and discovery |
| `GET /api/v1/search?q=mir%20pay` | Up to 20 available results, with Unicode case folding |
| `GET /api/v1/apps/ru.nspk.mirpay` | Current signer, warnings, direct archive URL, preparation status and published APK URL when available |
| `POST /api/v1/apps/{package}/prepare` | Queue an available APK for the shared F-Droid repository. Send the header `X-GoyimStore: prepare`. |
| `GET /fdroid/repo/{sha256}.apk` | Content-addressed APK with byte ranges and conditional requests |
| `GET /GoyimStore.apk` | Current first-party client |
| `GET /GoyimStore.apk.sha256` | SHA-256 checksum of that client in `sha256sum` format |

Preparation returns HTTP 202 while queued or being signed, HTTP 200 after publication, HTTP 409 during a failure cooldown, or HTTP 429 when busy. Poll the app's GET endpoint until its status is `published`. Requests are bounded, deduplicated and limited at Traefik. A public request can add an eligible package to the shared repository, but cannot supply an arbitrary URL or APK.

## Publish the Android client

Prepare a client signing identity on a trusted build machine. Keep `client.p12` (alias `client`) and `client.pass` in `$HOME/.local/share/goyimstore` or set `GOYIMSTORE_CLIENT_KEYS`. The app and keystore passwords must match. The existing client already has a key. Only create a key for a new identity.

Increment the version code whenever the APK changes. Commit the release changes before building so the Git revision embedded in the APK points to the correct sources. From the project root, build and sign the release locally. Pass the intended version code and checksum to the server.

```sh
./release.sh
code=$(awk '/^ *versionCode = / {print $3; exit}' app/build.gradle.kts)
sha=$(cut -d' ' -f1 dist/GoyimStore.apk.sha256)
ssh main "cd /opt/goyimstore && ./publish-client.sh $code $sha" < dist/GoyimStore.apk
```

The isolated import checks the transfer digest, Android package ID, version code and pinned signing certificate. The publisher includes the client in both the standard indexes and companion catalog on the next pass. Confirm the HTTPS download matches the locally signed APK and verify the updated JAR signatures.

## Backups and recovery

Back up `keys/repo.p12`, `keys/repo.pass`, `keys/repo.crt`, `client/` and a consistent copy of `state/catalog.sqlite3`. Use SQLite's backup API for a live database or stop the services before copying the database and WAL files. The database holds signer pins, release history, original hashes, publication timestamps and the list of requested packages. Back up the Android signing material separately and securely. Losing either signing identity can prevent existing users from receiving trusted updates.

Cached APKs and sitemap files can be regenerated. Preserve the directory ownership and access restrictions when restoring. If public indexes need to be rebuilt, stop the publisher, run `docker compose run --rm --no-deps publisher python3 -m goyimstore.publish`, then start the publisher again. Keep the system clock accurate because the client rejects an older signed timestamp.

## Run tests

The backend tests use temporary SQLite databases, a temporary signing key, synthetic packages and mocked upstream responses. They require Python 3.11 or newer and a JDK with `keytool` and `jarsigner`.

```sh
cd backend
python3 -m venv .venv
. .venv/bin/activate
python -m pip install 'Flask>=3,<4' requests qrcode xxhash pytest ruff
python -m pytest -q
ruff check .
ruff format --check .
```

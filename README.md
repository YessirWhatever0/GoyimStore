<p align="center">
  <img src="assets/banner.svg" width="600" alt="GoyimStore">
</p>

# GoyimStore

GoyimStore is an independent Android fork of [Droid-ify](https://github.com/Droid-ify/client). It pairs a searchable RuStore catalog with a signed F-Droid repository. The backend checks for new versions every day.

[Download the Android APK](https://goyimstore.whtwr.me/GoyimStore.apk) · [Search the catalog](https://goyimstore.whtwr.me/#catalog) · [Repository status](https://goyimstore.whtwr.me/api/v1/status)

> **Treat every RuStore build as closed source.** Even if the project publishes its source code, GoyimStore has not verified that the APK matches that source. It may contain malicious code. A valid signature identifies a key and does not guarantee safety. Check the package ID, publisher, signing certificate and permissions before installing.

## Use the Android app

Install GoyimStore on Android 6 or newer. It comes with the GoyimStore repository enabled and its certificate pinned. Other F-Droid repositories are optional. Automatic app updates are off by default.

The first sync downloads a signed catalog. Search by app name or package ID. A version shown with `#` is the Android version code reported by RuStore. Size estimates can differ from the final standalone APK. For direct downloads, the app checks the package ID, version code and signing certificate against the signed catalog before handing the APK to Android. For prepared APKs it also checks the SHA-256 digest.

The Android app ID is `me.whtwr.goyimstore`. Its signing certificate has this SHA-256 fingerprint.

```text
406353BD159A3BEFA72F85EF5DCD0B1EC892E2A67A1FA70BD04F6499C0988722
```

## Add the repository to F-Droid or Droid-ify

[Open the repository with its fingerprint](https://goyimstore.whtwr.me/fdroid/repo?fingerprint=6240C2CF6614C4B8CABB31B93CD2BD53943F1A1CA1C7FFAEB0406E6A46D7ABA5) or scan the QR code on the [store page](https://goyimstore.whtwr.me/).

```text
https://goyimstore.whtwr.me/fdroid/repo
```

The repository signing certificate has this SHA-256 fingerprint.

```text
6240C2CF6614C4B8CABB31B93CD2BD53943F1A1CA1C7FFAEB0406E6A46D7ABA5
```

In Droid-ify, return to the main screen and tap **Sync repositories**. The URL can appear in place of the name until the first successful sync. Reopen **Repositories** to see GoyimStore and the G icon.

In F-Droid, open the app listing and expand **This app has anti-features**. F-Droid 2.0.3 displays the custom warning names and descriptions. Droid-ify 0.7.8 shows the plain-text warning and its built-in anti-feature labels. GoyimStore labels RuStore builds in search results, favorites, app details and notifications for updates, downloads and installations. It asks for confirmation before manual downloads.

Mir Pay (`ru.nspk.mirpay`) is the test package. The standard F-Droid indexes contain only APKs for which the backend has obtained and checked the exact bytes. To add another free app, [find it on the website](https://goyimstore.whtwr.me/#catalog), select **Add to repo**, wait for the signed index, then sync your client. This publishes that package to the shared repository.

## What the repository checks

* Daily discovery reads RuStore's public app and game sitemaps. The backend continues checking known package IDs even if a sitemap is unavailable. Paid, missing, preorder and unusable releases remain tracked. Some packages have no standalone APK.
* Most GoyimStore downloads go straight to RuStore. A separate signed catalog carries the expected package ID, version and signer. The server fetches APKs for the F-Droid subset on demand. A 20 GB cache drops superseded releases and evicts the least recently used files. An evicted APK must match its original digest before it can be served again.
* The first observed signer is pinned for each package. A signer change or version rollback suspends distribution. This trust starts with the information supplied by RuStore. A matching key does not establish the author's identity or rule out harmful code.
* Every RuStore build carries `ClosedSourceBuild` and `UnreviewedBuild` warnings. The F-Droid v2 index includes English and Russian explanations. Older clients may only show standard labels, so the v1 summaries and descriptions include the warning in plain text. The store itself is built from this repository and signed with a separate key.
* Search and downloads contact the store. Direct downloads, icons and screenshots also contact RuStore's CDN. The app does not require a RuStore login. The [backend guide](backend/README.md) describes the API, signing, cache, checks and deployment.

## Build and test

Use JDK 21, the Android SDK with platform 37.1 and build tools 37.0.0, and set `ANDROID_HOME`. The Gradle wrapper is included.

```sh
./gradlew :app:assembleDebug :app:testDebugUnitTest
./gradlew :app:assembleRelease
```

The debug build uses `me.whtwr.goyimstore.debug`. Release builds are unsigned until the operator runs [release.sh](release.sh) with their local signing key. Never commit signing keys, password files or the server database. See [release and deployment instructions](backend/README.md#publish-the-android-client).

## Credits and license

GoyimStore is based on [Droid-ify](https://github.com/Droid-ify/client), copyright © 2026 LooKeR and contributors, with earlier work by [Foxy Droid](https://github.com/kitsunyan/foxy-droid). [OpenStore's API client](https://codeberg.org/mi6e4ka/openstore/src/commit/d87d1613a3917f1530bdb6d9487e0e3493a9a066/app/src/main/java/dev/mi6e4ka/openstore/data/api/ApiService.kt) was used as a reference for RuStore's public API calls.

This program is distributed under [GPL-3.0-or-later](LICENSE), without warranty. The license covers this project. Third-party apps and their artwork remain subject to their own terms. GoyimStore is unaffiliated with RuStore, F-Droid, Droid-ify and the listed app publishers.

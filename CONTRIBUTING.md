# Contributing to GoyimStore

Use the [GoyimStore fork](https://github.com/YessirWhatever0/GoyimStore) for changes involving this store, its backend, signing or branding. For changes to the original project, see [Droid-ify's contribution guide](https://github.com/Droid-ify/client/blob/main/CONTRIBUTING.md).

Describe the user-visible change and how you tested it. Run the [Android tests](README.md#build-and-test) and the [backend tests](backend/README.md#run-tests) for the components you change. Use test signing keys and synthetic metadata in fixtures. Keep APKs, secrets, database snapshots, private URLs and user data out of commits and screenshots.

Keep the warnings on all RuStore builds, including builds of open-source projects. New warnings should identify the evidence for the claim and distinguish permission declarations from observed behavior. When changing the catalog or downloader, test the pinned repository, standard F-Droid indexes, rejected signers, older versions and interrupted downloads.

The Android source namespace remains `com.looker.droidify` so changes from upstream can be integrated. The package users install is `me.whtwr.goyimstore`.

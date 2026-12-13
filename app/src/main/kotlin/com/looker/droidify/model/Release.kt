package com.looker.droidify.model

import androidx.core.net.toUri
import com.looker.droidify.data.encryption.sha256
import com.looker.droidify.data.model.hex

data class Release(
    val selected: Boolean,
    val version: String,
    val versionCode: Long,
    val added: Long,
    val size: Long,
    val minSdkVersion: Int,
    val targetSdkVersion: Int,
    val maxSdkVersion: Int,
    val source: String,
    val release: String,
    val hash: String,
    val hashType: String,
    val signature: String,
    val obbMain: String,
    val obbMainHash: String,
    val obbMainHashType: String,
    val obbPatch: String,
    val obbPatchHash: String,
    val obbPatchHashType: String,
    val permissions: List<String>,
    val features: List<String>,
    val platforms: List<String>,
    val incompatibilities: List<Incompatibility>,
) {
    sealed class Incompatibility {
        object MinSdk : Incompatibility()
        object MaxSdk : Incompatibility()
        object Platform : Incompatibility()
        class Feature(val feature: String) : Incompatibility()
    }

    val identifier: String
        get() = "$versionCode.${hash.ifEmpty { release }}"

    // A filename alone must never opt a third-party repository out of SHA-256 checks.
    fun isDirectDownload(repository: Repository, packageName: String): Boolean {
        if (!repository.isRuStoreApp(packageName) || hash.isNotEmpty() || hashType.isNotEmpty()) return false
        if (!release.startsWith("${packageName}_") || !release.endsWith(".rustore")) return false
        val versionId = release.removePrefix("${packageName}_").removeSuffix(".rustore")
        return versionCode > 0 && versionId.length in 1..16 && versionId.all { it in '0'..'9' } &&
            versionId.toLong() > 0 && signature.matches(Regex("[a-f0-9]{64}"))
    }

    fun getDownloadUrl(repository: Repository): String {
        return repository.address.toUri().buildUpon().appendPath(release).build().toString()
    }

    val cacheFileName: String
        get() = if (hash.isEmpty()) {
            "rustore-${sha256("$release:$versionCode:$signature").hex()}.apk"
        } else {
            "${hash.replace('/', '-')}.apk"
        }
}

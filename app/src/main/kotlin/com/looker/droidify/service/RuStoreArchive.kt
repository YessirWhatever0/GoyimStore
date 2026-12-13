package com.looker.droidify.service

import java.io.File
import java.io.IOException
import java.util.zip.CRC32
import java.util.zip.ZipFile
import kotlin.coroutines.coroutineContext
import kotlinx.coroutines.ensureActive

/**
 * RuStore can deliver a signed APK or a ZIP with one APK and baseline profiles.
 * Never extract paths supplied by the ZIP, or install only part of a bundle.
 * Package, version and signer checks run on the resulting file.
 */
internal object RuStoreArchive {
    const val MAX_BYTES = 3_000_000_000L

    suspend fun unpack(file: File) {
        if (file.length() !in 1..MAX_BYTES) throw IOException("Invalid archive length")
        var output: File? = null
        try {
            ZipFile(file).use { zip ->
                if (zip.getEntry("AndroidManifest.xml") != null) return
                val entries = zip.entries().asSequence()
                val apk = entries.filter {
                    if (it.name.endsWith(".obb", ignoreCase = true)) {
                        throw IOException("Expansion file required")
                    }
                    !it.isDirectory && it.name.endsWith(".apk", ignoreCase = true)
                }.singleOrNull() ?: throw IOException("Standalone APK required")
                if (apk.size !in 1..MAX_BYTES) throw IOException("Invalid APK length")
                val temp = File.createTempFile("goyimstore-", ".apk", file.parentFile)
                output = temp
                val checksum = CRC32()
                var size = 0L
                zip.getInputStream(apk).use { src ->
                    temp.outputStream().use { dst ->
                        val buffer = ByteArray(128 * 1024)
                        while (true) {
                            coroutineContext.ensureActive()
                            val read = src.read(buffer)
                            if (read < 0) break
                            size += read
                            if (size > apk.size) throw IOException("Oversized APK")
                            checksum.update(buffer, 0, read)
                            dst.write(buffer, 0, read)
                        }
                    }
                }
                if (size != apk.size || checksum.value != apk.crc) {
                    throw IOException("Incomplete APK")
                }
            }
            if (output?.renameTo(file) != true) throw IOException("Could not save APK")
        } finally {
            output?.delete()
        }
    }
}

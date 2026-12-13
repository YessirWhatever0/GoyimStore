package com.looker.droidify.data.encryption

import java.io.File
import java.io.InputStream
import java.security.MessageDigest

// Sync and APK verification can run concurrently. A digest belongs to one operation.
fun sha256(data: String): ByteArray = sha256(data.toByteArray())

fun sha256(data: ByteArray): ByteArray = MessageDigest.getInstance("SHA-256").digest(data)

fun sha256(data: File): ByteArray = data.inputStream().use(::sha256)

fun sha256(data: InputStream): ByteArray {
    val digest = MessageDigest.getInstance("SHA-256")
    val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
    var bytesRead = data.read(buffer)
    while (bytesRead >= 0) {
        digest.update(buffer, 0, bytesRead)
        bytesRead = data.read(buffer)
    }
    return digest.digest()
}

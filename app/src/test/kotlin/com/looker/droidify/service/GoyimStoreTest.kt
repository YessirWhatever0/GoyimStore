package com.looker.droidify.service

import com.looker.droidify.data.encryption.sha256
import com.looker.droidify.model.Release
import com.looker.droidify.model.Repository
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNotEquals
import kotlin.test.assertTrue
import kotlinx.coroutines.test.runTest
import org.junit.jupiter.api.io.TempDir

class GoyimStoreTest {
    @TempDir
    lateinit var dir: File

    private val store = Repository.defaultRepositories.single { it.enabled }
    private val sample = Release(
        selected = true, version = "#42", versionCode = 42, added = 0, size = 100,
        minSdkVersion = 23, targetSdkVersion = 0, maxSdkVersion = 0, source = "",
        release = "org.example.app_123.rustore", hash = "", hashType = "",
        signature = "a".repeat(64), obbMain = "", obbMainHash = "", obbMainHashType = "",
        obbPatch = "", obbPatchHash = "", obbPatchHashType = "", permissions = emptyList(),
        features = emptyList(), platforms = emptyList(), incompatibilities = emptyList(),
    )

    @Test
    fun `only the pinned store accepts direct downloads`() {
        val pkg = "org.example.app"
        assertTrue(store.isGoyimStore)
        assertEquals("GoyimStore", store.name)
        assertEquals(store, Repository.newRepository(store.address, "", ""))
        assertTrue(sample.isDirectDownload(store, pkg))
        assertFalse(store.isRuStoreApp(Repository.STORE_PACKAGE))
        assertFalse(sample.isDirectDownload(store.copy(fingerprint = ""), pkg))
        assertFalse(sample.isDirectDownload(store.copy(address = "https://example.org/repo"), pkg))
        assertFalse(sample.isDirectDownload(store, "org.example"))
        assertFalse(sample.copy(release = "org.example.app_../abc.rustore").isDirectDownload(store, pkg))
        assertFalse(sample.copy(signature = "").isDirectDownload(store, pkg))
        assertFalse(sample.copy(hash = "f".repeat(64)).isDirectDownload(store, pkg))
        assertNotEquals(sample.cacheFileName, sample.copy(versionCode = 43).cacheFileName)
        assertNotEquals(sample.cacheFileName, sample.copy(signature = "b".repeat(64)).cacheFileName)
    }

    @Test
    fun `signer must match even if both strings are nonempty`() {
        assertTrue(signerMatches("AB", "ab", true))
        assertFalse(signerMatches("ab", "cd", true))
        assertFalse(signerMatches("ab", "cd", false))
        assertFalse(signerMatches("ab", "", true))
        assertFalse(signerMatches("", "", false))
        assertTrue(signerMatches("ab", "", false))
    }

    private fun archive(vararg entries: String) = File(dir, "test.zip").apply {
        ZipOutputStream(outputStream()).use { zip ->
            entries.forEach { name ->
                zip.putNextEntry(ZipEntry(name))
                zip.write(name.toByteArray())
                zip.closeEntry()
            }
        }
    }

    @Test
    fun `extract exactly one APK to a fixed file and discard baseline profiles`() = runTest {
        val file = archive("profile.prof", "nested/release.apk", "baseline.profm")
        RuStoreArchive.unpack(file)
        assertEquals("nested/release.apk", file.readText())
        assertEquals(listOf(file), dir.listFiles()?.toList())
    }

    @Test
    fun `plain APK passes through unchanged`() = runTest {
        val file = archive("AndroidManifest.xml", "classes.dex")
        val before = sha256(file)
        RuStoreArchive.unpack(file)
        assertContentEquals(before, sha256(file))
    }

    @Test
    fun `incomplete and split releases cannot reach the installer`() = runTest {
        for (files in listOf(
            arrayOf("base.apk", "config.en.apk"),
            arrayOf("base.apk", "main.obb"),
            arrayOf("missing.prof"),
        )) {
            val file = archive(*files)
            assertFailsWith<IOException> { RuStoreArchive.unpack(file) }
            assertEquals(listOf(file), dir.listFiles()?.toList())
        }
    }

    @Test
    fun `hashing a second file during a stream does not corrupt its digest`() {
        val stream = object : InputStream() {
            var next = 0
            override fun read(): Int {
                if (next == 9000) sha256("another operation")
                return if (next++ < 20000) 42 else -1
            }
        }
        assertContentEquals(sha256(ByteArray(20000) { 42 }), sha256(stream))
    }
}

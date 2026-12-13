package com.looker.droidify.network

import com.looker.droidify.model.Repository
import com.looker.droidify.network.header.inRange
import java.io.File
import java.io.IOException
import java.net.ConnectException
import java.net.HttpURLConnection.HTTP_NOT_MODIFIED
import java.net.SocketTimeoutException
import java.util.concurrent.TimeUnit
import kotlin.coroutines.cancellation.CancellationException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.withContext
import okhttp3.Headers
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okio.BufferedSink
import okio.BufferedSource
import okio.appendingSink
import okio.buffer
import okio.sink

internal class OkHttpDownloader(
    private val client: OkHttpClient,
    private val dispatcher: CoroutineDispatcher,
) : Downloader {
    // An evicted, content-addressed APK can take up to 75 seconds to re-verify.
    private val refillClient by lazy { client.newBuilder().readTimeout(90, TimeUnit.SECONDS).build() }

    override suspend fun headCall(
        url: String,
        headers: Headers.Builder.() -> Unit,
    ): NetworkResponse = withContext(dispatcher) {
        val headRequest = request(url, headers)
            .head()
            .build()
        client.newCall(headRequest).execute().use { it.asNetworkResponse() }
    }

    override suspend fun downloadToFile(
        url: String,
        target: File,
        headers: Headers.Builder.() -> Unit,
        block: ProgressListener?,
    ): NetworkResponse = withContext(dispatcher) {
        try {
            val fileSize = target.length()
            val request = request(url) {
                if (fileSize > 0) inRange(fileSize)
                headers()
            }.build()
            val downloadClient = if (url.startsWith(Repository.STORE_ADDRESS + "/") && url.endsWith(".apk")) {
                refillClient
            } else {
                client
            }
            downloadClient.newCall(request).execute().use { response ->
                val networkResponse = response.asNetworkResponse()
                if (networkResponse !is NetworkResponse.Success) return@use networkResponse

                if (response.code == HTTP_NOT_MODIFIED) return@use networkResponse
                val resume = response.code == 206
                if (resume && response.header("Content-Range")?.startsWith("bytes $fileSize-") != true) {
                    target.delete()
                    throw IOException("Unexpected download range")
                }
                // A server or redirected CDN may ignore the Range request and send the full file.
                val destination = if (resume) target.appendingSink() else target.sink()
                destination.buffer().use { sink ->
                    response.body.source().copyTo(
                        sink = sink,
                        alreadyRead = if (resume) fileSize else 0L,
                        contentLength = response.body.contentLength().takeIf { it >= 0 },
                        block = block,
                    )
                }
                networkResponse
            }
        } catch (e: SocketTimeoutException) {
            NetworkResponse.Error.SocketTimeout(e)
        } catch (e: ConnectException) {
            NetworkResponse.Error.ConnectionTimeout(e)
        } catch (e: IOException) {
            NetworkResponse.Error.IO(e)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            NetworkResponse.Error.Unknown(e)
        }
    }

    private suspend fun BufferedSource.copyTo(
        sink: BufferedSink,
        alreadyRead: Long,
        contentLength: Long?,
        block: ProgressListener?,
    ) = withContext(dispatcher) {
        var totalRead = 0L
        while (true) {
            val read = read(sink.buffer, DEFAULT_BUFFER_SIZE.toLong())
            if (read == -1L) break
            sink.emitCompleteSegments()
            totalRead += read
            block?.invoke(
                DataSize(totalRead + alreadyRead),
                contentLength?.let { DataSize(it + alreadyRead) },
            )
        }
    }

    private fun request(
        url: String,
        headers: Headers.Builder.() -> Unit,
    ): Request.Builder = Request.Builder()
        .url(url)
        .headers(Headers.Builder().apply(headers).build())
}

private fun Response.asNetworkResponse(): NetworkResponse =
    if (isSuccessful || code == HTTP_NOT_MODIFIED) {
        NetworkResponse.Success(code, headers.getDate("Last-Modified"), header("ETag"))
    } else {
        NetworkResponse.Error.Http(code)
    }

/** HTTP client for the server's `/api/ide` routes (no IDE APIs: the caller passes an `HttpClient` with the IDE's proxy). */
package io.github.aminmh.developerassistant.core

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.future.await
import kotlinx.coroutines.runInterruptible
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.SerializationException
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.decodeFromJsonElement
import java.io.IOException
import java.net.URI
import java.net.URLEncoder
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.nio.charset.StandardCharsets.UTF_8
import java.time.Duration
import kotlin.time.Duration.Companion.seconds

class ApiError(val status: Int, message: String) : IOException(message)

/** The token itself was refused, so trying again cannot help. */
fun isTokenRejected(error: Throwable?) = error is ApiError && error.status == 401

interface DeliveryApi {
    /** Events newer than `after`. With `waitSeconds` the server holds the request until a change arrives (at most 25 s). */
    suspend fun events(project: String, after: Long, waitSeconds: Int): List<ChangeEvent>

    /** Read the live stream until it ends (returns) or fails (throws). */
    suspend fun stream(projects: List<String>, onOpen: suspend () -> Unit, onEvent: suspend (ChangeEvent) -> Unit)
}

@Serializable
data class Me(val projects: List<String>? = null)

@Serializable
private data class Matches(val projects: List<String> = emptyList())

class DeveloperAssistantApi(
    baseUrl: String,
    private val token: String,
    private val http: HttpClient,
    private val log: (String) -> Unit = {},
) : DeliveryApi {
    private val base = "${baseUrl.trim().trimEnd('/')}/api/ide"

    suspend fun me(): Me = wireJson.decodeFromJsonElement(request("/me"))

    /** The next tasks suggested to the token's owner, in every project they can open. */
    suspend fun nextTasks(): List<NextTask> = wireJson.decodeFromJsonElement<NextTasks>(request("/next-tasks")).tasks

    suspend fun matchProjects(remote: String): List<String> =
        wireJson.decodeFromJsonElement<Matches>(request("/projects/match?remote=${encode(withoutCredentials(remote))}")).projects

    override suspend fun events(project: String, after: Long, waitSeconds: Int): List<ChangeEvent> {
        val wait = if (waitSeconds > 0) "&wait=$waitSeconds" else ""
        val answer = request("/projects/${encode(project)}/events?after=$after&updates=1$wait", timeoutSeconds = waitSeconds + 20)
        return ((answer as? JsonObject)?.get("events") as? JsonArray).orEmpty().mapNotNull(::readEvent)
    }

    suspend fun eventDetail(project: String, eventId: String): EventDetail =
        wireJson.decodeFromJsonElement(request("/projects/${encode(project)}/events/${encode(eventId)}", timeoutSeconds = 90))

    suspend fun acknowledge(project: String, eventId: String) {
        request("/projects/${encode(project)}/events/${encode(eventId)}/ack", body = body())
    }

    suspend fun contracts(project: String): Contracts = wireJson.decodeFromJsonElement(request("/projects/${encode(project)}/contracts"))

    /** Judge a contract file against the committed version. The server stores nothing. */
    suspend fun previewDraft(project: String, sourceId: String, content: String): DraftPreview = wireJson.decodeFromJsonElement(
        request("/projects/${encode(project)}/contracts/${encode(sourceId)}/drafts/preview", body("content" to content), timeoutSeconds = 90))

    /** Warn the consumers of a contract about an uncommitted change. */
    suspend fun shareDraft(project: String, sourceId: String, content: String, branch: String?, baseCommit: String?) {
        request("/projects/${encode(project)}/contracts/${encode(sourceId)}/drafts",
            body("content" to content, "branch" to branch, "base_commit" to baseCommit), timeoutSeconds = 90)
    }

    suspend fun generate(sourceId: String, versionId: String, target: String): GeneratedClient = wireJson.decodeFromJsonElement(
        request("/contracts/sources/${encode(sourceId)}/versions/${encode(versionId)}/generate", body("target" to target), timeoutSeconds = 60))

    suspend fun contractPatch(project: String, eventId: String): ContractPatch = wireJson.decodeFromJsonElement(
        request("/projects/${encode(project)}/events/${encode(eventId)}/contract-patch", body(), timeoutSeconds = 190))

    override suspend fun stream(projects: List<String>, onOpen: suspend () -> Unit, onEvent: suspend (ChangeEvent) -> Unit) {
        val response = send(builder("/events/stream?projects=${encode(projects.joinToString(","))}&updates=1")
            .header("Accept", "text/event-stream").build(), HttpResponse.BodyHandlers.ofInputStream())
        response.body().use { body ->
            if (response.statusCode() != 200) throw failure(response.statusCode(), runInterruptible(Dispatchers.IO) { body.readNBytes(MAX_ERROR).toString(UTF_8) })
            val parser = SseParser()
            val reader = body.reader(UTF_8)
            val buffer = CharArray(8192)
            while (true) {
                val count = try { runInterruptible(Dispatchers.IO) { reader.read(buffer) } } catch (error: IOException) {
                    currentCoroutineContext().ensureActive()       // closed because we were cancelled, not because it broke
                    throw error
                }
                if (count < 0) return
                for (message in parser.push(String(buffer, 0, count))) when (message.event) {
                    "connected" -> onOpen()
                    "contract.changed" -> try { readEvent(wireJson.parseToJsonElement(message.data)) } catch (error: SerializationException) {
                        unreadable(error)
                    }?.let { onEvent(it) }
                }
            }
        }
    }

    /**
     * A client that can sign in to a proxy treats a 401 without a `WWW-Authenticate` header as a broken answer. The server
     * sends none: it is the token that was refused.
     */
    private suspend fun <T> send(request: HttpRequest, handler: HttpResponse.BodyHandler<T>): HttpResponse<T> = try {
        http.sendAsync(request, handler).await()
    } catch (error: IOException) {
        if (error.message.orEmpty().contains("header missing for response code 401")) throw ApiError(401, "The IDE token was refused.")
        throw error
    }

    /** One event that cannot be read does not hide the others. */
    private fun readEvent(row: JsonElement): ChangeEvent? =
        try { wireJson.decodeFromJsonElement<ChangeEvent>(row) } catch (error: IllegalArgumentException) { unreadable(error) }

    private fun unreadable(error: Exception): ChangeEvent? {
        log("A change could not be read and was skipped: ${error.message?.lineSequence()?.first()}")
        return null
    }

    private fun builder(path: String): HttpRequest.Builder = try {
        HttpRequest.newBuilder(URI.create(base + path)).header("Authorization", "Bearer $token")
    } catch (error: IllegalArgumentException) { throw IOException("The server address is not valid: ${error.message}") }

    private suspend fun request(path: String, body: JsonElement? = null, timeoutSeconds: Int = 30): JsonElement {
        val request = builder(path).header("Accept", "application/json").timeout(Duration.ofSeconds(timeoutSeconds.toLong()))
        if (body != null) request.header("Content-Type", "application/json").POST(HttpRequest.BodyPublishers.ofString(body.toString()))
        val response = try {
            withTimeout(timeoutSeconds.seconds) { send(request.build(), HttpResponse.BodyHandlers.ofString()) }
        } catch (error: TimeoutCancellationException) { throw IOException("The server did not answer in time.", error) }
        if (response.statusCode() !in 200..299) throw failure(response.statusCode(), response.body())
        return try { wireJson.parseToJsonElement(response.body()) } catch (_: SerializationException) {
            throw IOException("The answer is not from Developer Assistant. Check the server address.")
        }
    }

    /** Redirects are not followed: they would send the token to an address the user did not choose. */
    private fun failure(status: Int, body: String): ApiError {
        val answer = try { wireJson.parseToJsonElement(body) as? JsonObject } catch (_: SerializationException) { null }
        val said = listOf("detail", "error").firstNotNullOfOrNull { (answer?.get(it) as? JsonPrimitive)?.contentOrNull }
        return ApiError(status, said ?: if (status in 300..399) "The server redirects to another address. Set that address in the settings."
            else "Request failed ($status).")
    }

    private companion object {
        const val MAX_ERROR = 64 * 1024
        fun body(vararg fields: Pair<String, String?>) = JsonObject(fields.mapNotNull { (name, value) -> value?.let { name to JsonPrimitive(it) } }.toMap())
        fun encode(value: String): String = URLEncoder.encode(value, UTF_8).replace("+", "%20")
    }
}

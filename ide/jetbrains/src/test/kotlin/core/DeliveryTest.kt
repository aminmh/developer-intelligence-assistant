package io.github.aminmh.developerassistant.core

import com.sun.net.httpserver.HttpExchange
import com.sun.net.httpserver.HttpServer
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.http.HttpClient
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.Executors

private fun delivered(project: String, seq: Long) = ChangeEvent(seq = seq, eventId = "ce_${project}_$seq", consumerProjectId = project, maxSeverity = Severity.BREAKING)

private suspend fun until(message: () -> String, condition: () -> Boolean) {
    repeat(2000) { if (condition()) return; delay(2) }
    fail("timed out: ${message()}")
}

/** A server whose stream is held back (or works), and whose long polls wait until something happens. */
private class FakeApi : DeliveryApi {
    val stored = HashMap<String, List<ChangeEvent>>()
    val errors = HashMap<String, Int>()
    val requests = ArrayList<Pair<String, Long>>()
    val streams = ArrayList<List<String>>()
    var streamWorks = false
    var streamStatus: Int? = null
    private val held = HashMap<String, CompletableDeferred<Unit>>()
    private var sink: (suspend (ChangeEvent) -> Unit)? = null
    private var streamEnd = CompletableDeferred<Unit>()

    fun holding(project: String) = project in held

    suspend fun push(event: ChangeEvent) {
        stored.merge(event.project, listOf(event)) { old, new -> old + new }
        sink?.invoke(event)
        held.remove(event.project)?.complete(Unit)
    }

    fun fail(project: String, status: Int) { errors[project] = status; held.remove(project)?.complete(Unit) }

    fun endStream() { sink = null; streamEnd.complete(Unit) }

    override suspend fun events(project: String, after: Long, waitSeconds: Int): List<ChangeEvent> {
        requests += project to after
        fun news() = stored[project].orEmpty().filter { it.seq > after }.reversed()
        if (waitSeconds > 0 && project !in errors && news().isEmpty()) CompletableDeferred<Unit>().also { held[project] = it }.await()
        errors[project]?.let { throw ApiError(it, "status $it") }
        return news()
    }

    override suspend fun stream(projects: List<String>, onOpen: suspend () -> Unit, onEvent: suspend (ChangeEvent) -> Unit) {
        streams += projects
        streamStatus?.let { throw ApiError(it, "status $it") }
        streamEnd = CompletableDeferred()
        if (streamWorks) { sink = onEvent; onOpen() }
        streamEnd.await()
    }
}

private class Recorder : DeliveryHost {
    val shown = CopyOnWriteArrayList<Pair<String, Boolean>>()
    val lost = CopyOnWriteArrayList<String>()
    @Volatile var rejected = 0
    override fun onEvents(events: List<ChangeEvent>, notify: Boolean) { events.forEach { shown += it.eventId to notify } }
    override fun onChange() {}
    override fun onAccessLost(project: String) { lost += project }
    override fun onTokenRejected() { rejected++ }
}

class DeliveryTest {
    private val fast = DeliveryTimes(watchdogMs = 5, pollMs = 15, backoffMs = { 5 })

    @Test
    fun `shared delivery cases`() = SharedCases.runAll("delivery.json") { case, _ -> runBlocking { play(case) } }

    private suspend fun play(case: JsonObject) = withContext(Dispatchers.Default.limitedParallelism(1)) {
        val api = FakeApi()
        api.streamWorks = case.text("stream") == "true"
        api.streamStatus = case.number("streamStatus")
        fun event(row: JsonElement) = row.jsonObject.let { delivered(it.text("project")!!, it["seq"]!!.jsonPrimitive.long) }
        (case["stored"] as? JsonArray).orEmpty().forEach { api.push(event(it)) }
        (case["errors"] as? JsonObject).orEmpty().forEach { (project, status) -> api.errors[project] = status.jsonPrimitive.int }
        val host = Recorder()
        val thisThread = coroutineContext[kotlin.coroutines.ContinuationInterceptor] as CoroutineDispatcher
        // A working stream must not be mistaken for a silent one on a slow computer.
        val delivery = Delivery(api, host, case.texts("projects"),
            if (api.streamWorks) DeliveryTimes(watchdogMs = 2000, pollMs = 15, backoffMs = { 5 }) else fast, thisThread)
        var marked = 0
        fun strings(values: List<String>) = JsonArray(values.map(::JsonPrimitive))
        fun actual(name: String, wanted: JsonElement): JsonElement = when (name) {
            "holding" -> JsonArray(wanted.jsonArray.filter { api.holding(it.jsonPrimitive.content) })
            "shown" -> JsonArray(host.shown.map { (id, notify) -> JsonArray(listOf(JsonPrimitive(id), JsonPrimitive(notify))) })
            "live" -> JsonPrimitive(delivery.live)
            "mode" -> JsonPrimitive(if (delivery.longPolling) "longpoll" else "stream")
            "states" -> JsonObject(wanted.jsonObject.mapValues { (state, _) -> strings(delivery.inState(ProjectState.valueOf(state.uppercase()))) })
            "lost" -> strings(host.lost)
            "rejected" -> JsonPrimitive(host.rejected)
            "streams" -> JsonArray(api.streams.map(::strings))
            "lastStream" -> strings(api.streams.last())
            "quiet" -> JsonArray(wanted.jsonArray.filter { project -> api.requests.drop(marked).none { it.first == project.jsonPrimitive.content } })
            "asked" -> wanted.jsonArray.takeIf { api.requests.contains(it[0].jsonPrimitive.content to it[1].jsonPrimitive.long) } ?: JsonArray(emptyList())
            else -> error("unknown condition $name")
        }
        fun actual(wanted: JsonObject) = JsonObject(wanted.mapValues { (name, value) -> actual(name, value) })
        val running = launch { delivery.run() }
        for (step in case["steps"]!!.jsonArray) for ((action, value) in step.jsonObject) when (action) {
            "until" -> until({ "$value, got ${actual(value.jsonObject)}" }) { actual(value.jsonObject) == value }
            "check" -> assertEquals(value, actual(value.jsonObject))
            "push" -> api.push(event(value))
            "fail" -> api.fail(value.jsonObject.text("project")!!, value.jsonObject.number("status")!!)
            "recover" -> api.errors.clear()
            "allowStream" -> api.streamStatus = null
            "endStream" -> api.endStream()
            "mark" -> marked = api.requests.size
            "wait" -> delay(value.jsonPrimitive.long)
            else -> error("unknown step $action")
        }
        running.cancelAndJoin()
    }

    @Test
    fun `connects by itself when a real server appears, and reads its stream`() = runBlocking {
        val port = ServerSocket(0).use { it.localPort }              // free now: the first requests are refused
        val streams = CopyOnWriteArrayList<HttpExchange>()
        val asked = CopyOnWriteArrayList<String>()
        val logged = CopyOnWriteArrayList<String>()
        val server = lazy {
            HttpServer.create(InetSocketAddress("127.0.0.1", port), 0).apply {
                executor = Executors.newCachedThreadPool()
                createContext("/api/ide") { exchange ->
                    asked += "${exchange.requestURI} ${exchange.requestHeaders.getFirst("Authorization")}"
                    if (exchange.requestURI.path.endsWith("/stream")) {
                        exchange.sendResponseHeaders(200, 0)
                        exchange.responseBody.apply { write("event: connected\ndata: {}\n\n".toByteArray()); flush() }
                        streams += exchange
                    } else {
                        val body = (if (exchange.requestURI.path.endsWith("/me")) """{"projects":["web"]}"""
                            else """{"events":[{"seq":"not a number"},{"seq":3,"event_id":"ce_3","consumer_project_id":"web","kind":"new kind","future":1}]}""").toByteArray()
                        exchange.sendResponseHeaders(200, body.size.toLong())
                        exchange.responseBody.use { it.write(body) }
                    }
                }
                start()
            }
        }
        val client = HttpClient.newHttpClient()
        val api = DeveloperAssistantApi("http://127.0.0.1:$port/", "ide_test", client) { logged += it }
        try {
            var failures = 0
            val me = retryUntilReachable(fast, onUnreachable = { if (++failures == 2) server.value }) { api.me() }
            assertEquals(listOf("web"), me.projects)
            assertTrue(failures >= 2)
            val host = Recorder()
            val delivery = Delivery(api, host, me.projects!!)
            val running = launch(Dispatchers.Default) { delivery.run() }
            until({ "history, got ${host.shown}" }) { delivery.live && host.shown.contains("ce_3" to false) }
            assertTrue("the unreadable event is logged, the other one shown", logged.any { "skipped" in it })
            streams.last().responseBody.apply {
                write("event: contract.changed\ndata: {broken\n\nevent: contract.changed\ndata: {\"seq\":4,\"event_id\":\"ce_4\",\"consumer_project_id\":\"web\"}\n\n".toByteArray())
                flush()
            }
            until({ "the pushed event, got ${host.shown}" }) { host.shown.contains("ce_4" to true) }
            assertTrue(asked.all { it.endsWith("Bearer ide_test") })
            assertTrue(asked.filter { "/events" in it }.all { "updates=1" in it })
            val before = System.nanoTime()
            running.cancelAndJoin()                                  // the blocked read must not hold it back
            assertTrue((System.nanoTime() - before) / 1_000_000 < 2000)
        } finally {
            streams.forEach { it.close() }
            if (server.isInitialized()) { server.value.stop(0); (server.value.executor as java.util.concurrent.ExecutorService).shutdownNow() }
            client.shutdownNow()
        }
    }
}

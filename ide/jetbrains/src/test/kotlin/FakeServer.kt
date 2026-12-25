package io.github.aminmh.developerassistant

import com.sun.net.httpserver.HttpExchange
import com.sun.net.httpserver.HttpServer
import java.net.InetSocketAddress
import java.net.URLDecoder
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors

/** The `/api/ide` routes that the plugin uses, over real HTTP. */
class FakeServer : AutoCloseable {
    val asked = CopyOnWriteArrayList<String>()
    val matches = ConcurrentHashMap<String, String>()
    val events = CopyOnWriteArrayList<String>()
    val details = ConcurrentHashMap<String, String>()

    /** Answers by the end of the path, for example `/contracts`. */
    val answers = ConcurrentHashMap<String, String>()
    val posted = CopyOnWriteArrayList<Pair<String, String>>()
    @Volatile var mine = "null"
    @Volatile var meStatus = 200
    @Volatile var ackStatus = 200
    private val streams = CopyOnWriteArrayList<HttpExchange>()
    private val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
    val address get() = "http://127.0.0.1:${server.address.port}"

    init {
        server.executor = Executors.newCachedThreadPool()
        server.createContext("/") { exchange ->
            val path = exchange.requestURI.path
            asked += "${exchange.requestMethod} ${exchange.requestURI} ${exchange.requestHeaders.getFirst("Authorization")}"
            if (exchange.requestMethod == "POST") posted += path to exchange.requestBody.readBytes().decodeToString()
            val set = answers.entries.firstOrNull { path.endsWith(it.key) }
            when {
                set != null -> answer(exchange, 200, set.value)
                path == "/api/ide/me" -> answer(exchange, meStatus, if (meStatus == 200) """{"projects":$mine}""" else """{"error":"no"}""")
                path == "/api/ide/projects/match" -> {
                    val remote = URLDecoder.decode(exchange.requestURI.rawQuery.substringAfter("remote="), "UTF-8")
                    answer(exchange, 200, """{"projects":[${matches[remote]?.let { "\"$it\"" } ?: ""}]}""")
                }
                path.endsWith("/stream") -> {
                    exchange.sendResponseHeaders(200, 0)
                    exchange.responseBody.apply { write("event: connected\ndata: {}\n\n".toByteArray()); flush() }
                    streams += exchange
                }
                path.endsWith("/ack") -> answer(exchange, ackStatus, if (ackStatus == 200) "{}" else """{"error":"The database is <b>busy</b>."}""")
                path.endsWith("/events") -> answer(exchange, 200, """{"events":[${events.joinToString(",")}]}""")
                else -> details[path.substringAfterLast('/')]?.let { answer(exchange, 200, it) } ?: answer(exchange, 404, """{"error":"Not found."}""")
            }
        }
        server.start()
    }

    fun push(event: String) = streams.forEach {
        it.responseBody.apply { write("event: contract.changed\ndata: ${event.replace("\n", " ")}\n\n".toByteArray()); flush() }
    }

    val connected get() = streams.isNotEmpty()

    private fun answer(exchange: HttpExchange, status: Int, body: String) {
        val bytes = body.toByteArray()
        exchange.sendResponseHeaders(status, bytes.size.toLong())
        exchange.responseBody.use { it.write(bytes) }
    }

    override fun close() {
        streams.forEach { it.close() }
        server.stop(0)
        (server.executor as ExecutorService).shutdownNow()
    }
}

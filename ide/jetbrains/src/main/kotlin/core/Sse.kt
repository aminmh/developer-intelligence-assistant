/** Minimal server-sent events parser (no IDE APIs). */
package io.github.aminmh.developerassistant.core

data class SseMessage(val id: String?, val event: String, val data: String)

/** Feed it text as it arrives; it returns every message that is complete. Comments (`: keep-alive`) are ignored. */
class SseParser {
    private var buffer = ""

    fun push(chunk: String): List<SseMessage> {
        buffer += chunk.replace("\r\n", "\n").replace('\r', '\n')
        val blocks = buffer.split("\n\n")
        buffer = blocks.last()
        return blocks.dropLast(1).mapNotNull(::parse)
    }

    private fun parse(block: String): SseMessage? {
        val fields = block.split('\n').filter { it.isNotEmpty() && !it.startsWith(':') }
            .map { it.substringBefore(':') to it.substringAfter(':', "").removePrefix(" ") }
        fun last(name: String) = fields.lastOrNull { it.first == name }?.second
        val data = fields.filter { it.first == "data" }.map { it.second }
        val id = last("id")
        return if (data.isEmpty() && id == null) null else SseMessage(id, last("event") ?: "message", data.joinToString("\n"))
    }
}

package io.github.aminmh.developerassistant.core

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.decodeFromJsonElement
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Test

class SharedCasesTest {
    @Test
    fun `every shared case file is known`() =
        assertEquals(listOf("anchor.json", "delivery.json", "events.json", "marks.json", "next_tasks.json", "sse.json", "texts.json"), SharedCases.names())

    @Test
    fun anchor() = SharedCases.runAll("anchor.json") { case, _ ->
        val actual: JsonElement = when {
            "needles" in case -> list(pathNeedles(case.text("needles")!!))
            "find" in case -> anchorRequest(case.text("text")!!, case.number("line"), case.text("find")!!)?.let {
                buildJsonObject { put("line", it.line); put("startColumn", it.startColumn); put("endColumn", it.endColumn); put("exact", it.exact) }
            } ?: JsonNull
            else -> JsonPrimitive(operationLine(case.text("text")!!, case.text("operation")!!))
        }
        assertEquals(case["expect"], actual)
    }

    @Test
    fun sse() = SharedCases.runAll("sse.json") { case, _ ->
        val parser = SseParser()
        assertEquals(case["expect"], JsonArray(case.texts("chunks").map { chunk ->
            JsonArray(parser.push(chunk).map { message ->
                buildJsonObject { message.id?.let { put("id", it) }; put("event", message.event); put("data", message.data) }
            })
        }))
    }

    @Test
    fun events() = SharedCases.runAll("events.json") { case, file ->
        val list = EventList()
        case["steps"]!!.jsonArray.map { it.jsonObject }.forEachIndexed { index, step ->
            val at = "step ${index + 1}"
            val threshold = if (step.text("threshold") == "breaking") Severity.BREAKING else Severity.RISKY
            when {
                "add" in step -> assertEquals(at, step.text("expect"), list.add(SharedCases.event(file, step["add"])).name.lowercase())
                "acknowledge" in step -> list.acknowledge(step.text("acknowledge")!!)
                else -> assertEquals(at, step.texts("expect"), when (step.text("list")) {
                    "all" -> list.all()
                    "open" -> list.open(threshold)
                    "confirmed" -> list.confirmed(threshold)
                    "acknowledged" -> list.all().filter { it.seen }
                    else -> error("unknown list")
                }.map { it.eventId })
            }
        }
    }

    @Test
    fun texts() = SharedCases.runAll("texts.json") { case, file ->
        val event = SharedCases.event(file, case["event"])
        val contract = case.text("contract")
        val actual: JsonElement = when (val call = case.text("call")) {
            "title" -> JsonPrimitive(title(event, contract))
            "describe" -> JsonPrimitive(describe(event, contract))
            "originLine" -> JsonPrimitive(originLine(event))
            "projectOf" -> JsonPrimitive(event.project)
            "shownSeverity" -> JsonPrimitive(event.shownSeverity?.word)
            "commands" -> list(commandsFor(event))
            "status" -> status(case["state"]!!.jsonObject, file)
            "callSitesNote" -> JsonPrimitive(callSitesNote(case["from"]?.takeIf { it !is JsonNull }?.let { wireJson.decodeFromJsonElement<CallSitesFrom>(it) },
                case.text("head")))
            "staleMocks" -> staleMocks(case, file)
            "draftSummary" -> JsonPrimitive(draftSummary(wireJson.decodeFromJsonElement(case["preview"]!!), contract!!))
            "withoutCredentials" -> JsonPrimitive(withoutCredentials(case.text("remote")!!))
            "staysInside" -> JsonPrimitive(staysInside(case.text("path")!!))
            "clientIsBehind" -> JsonPrimitive(clientIsBehind(case.text("made"), case.text("followed")))
            else -> error("unknown call $call")
        }
        assertEquals(case["expect"], actual)
    }

    @Test
    fun marks() = SharedCases.runAll("marks.json") { case, file ->
        val details = case["details"]!!.jsonArray.map { it.jsonObject }.map { row ->
            wireJson.decodeFromJsonElement<EventDetail>(JsonObject(row + ("event" to JsonObject(file["event"]!!.jsonObject + row["event"]!!.jsonObject))))
                .copy(contract = Contract("cs_1", "Pets API"))
        }
        assertEquals(case["expect"], JsonArray(marksOf(details).map {
            buildJsonObject {
                put("projectId", it.projectId); put("file", it.file); put("line", it.line); put("request", it.request)
                put("level", it.level.name.lowercase()); put("message", it.message); put("eventId", it.eventId); put("operation", it.operation)
            }
        }))
    }

    @Test
    fun nextTasks() = SharedCases.runAll("next_tasks.json") { case, file ->
        fun task(changes: JsonObject?) = wireJson.decodeFromJsonElement<NextTask>(JsonObject(file["task"]!!.jsonObject + changes.orEmpty()))
        val task = task(case["task"] as? JsonObject)
        val actual: JsonElement = when (val call = case.text("call")) {
            "text" -> JsonPrimitive(nextTaskText(task))
            "link" -> JsonPrimitive(nextTaskLink(case.text("server")!!, task))
            "news" -> nextTaskNews(case.texts("listed").map { task.copy(nextId = it) }, case.texts("known")).let { news ->
                buildJsonObject { put("tell", list(news.tell.map { it.nextId })); put("known", list(news.known)) }
            }
            else -> error("unknown call $call")
        }
        assertEquals(case["expect"], actual)
    }

    private fun status(state: JsonObject, file: JsonObject): JsonElement {
        val line = statusLine(ConnectionState(state["open"]!!.jsonArray.map { SharedCases.event(file, it) }, state.number("reviewing")!!,
            state.texts("projects"), state.text("live") == "true", state.text("mode") == "longpoll", state.texts("unreachable"), state.texts("forbidden")))
        return buildJsonObject { put("level", line.level?.word ?: "ok"); put("text", line.text); put("tooltip", line.tooltip) }
    }

    private fun staleMocks(case: JsonObject, file: JsonObject): JsonElement {
        val details = case["details"]!!.jsonArray.map { it.jsonObject }.map { row ->
            EventDetail(SharedCases.event(file, buildJsonObject { put("seq", row["seq"]!!); put("event_id", "ce_${row.text("seq")}"); put("kind", row["kind"]!!) }),
                contract = Contract("cs_1", case.text("contract")!!), staleMocks = wireJson.decodeFromJsonElement(row["mocks"]!!))
        }
        return JsonArray(staleMockWarnings(details).map {
            buildJsonObject { put("projectId", it.projectId); put("file", it.file); put("line", it.line); put("eventId", it.eventId); put("message", it.message) }
        })
    }

    private fun list(values: List<String>) = JsonArray(values.map(::JsonPrimitive))
}

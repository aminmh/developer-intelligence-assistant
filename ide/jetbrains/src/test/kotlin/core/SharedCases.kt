/** Reads the cases both IDE clients share (ide/shared/cases). To change behavior, change a case first. */
package io.github.aminmh.developerassistant.core

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.decodeFromJsonElement
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertTrue
import java.io.File

object SharedCases {
    private val folder = File(System.getProperty("shared.cases"))
    fun names(): List<String> = folder.list()!!.sorted()

    /** Runs every case of a file and reports all that fail, by name. */
    fun runAll(name: String, run: (case: JsonObject, file: JsonObject) -> Unit) {
        val file = wireJson.parseToJsonElement(File(folder, name).readText()).jsonObject
        val cases = file["cases"]!!.jsonArray
        assertTrue("$name has no cases", cases.isNotEmpty())
        val failures = cases.mapNotNull { row ->
            try { run(row.jsonObject, file); null } catch (error: Throwable) { "${row.jsonObject.text("name")}: $error" }
        }
        assertTrue("$name\n${failures.joinToString("\n")}", failures.isEmpty())
    }

    /** The file's `event` with the fields that a case changes. */
    fun event(file: JsonObject, changes: JsonElement?): ChangeEvent =
        wireJson.decodeFromJsonElement(JsonObject(file["event"]!!.jsonObject + (changes as? JsonObject).orEmpty()))
}

fun JsonObject.text(name: String): String? = this[name]?.takeIf { it !is JsonNull }?.jsonPrimitive?.contentOrNull
fun JsonObject.number(name: String): Int? = text(name)?.toInt()
fun JsonObject.texts(name: String): List<String> = (this[name] as? JsonArray).orEmpty().map { it.jsonPrimitive.content }

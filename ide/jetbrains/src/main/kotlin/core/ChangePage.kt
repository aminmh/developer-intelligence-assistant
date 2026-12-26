/** The details page of one change as HTML, and what the user may be told about it (no IDE APIs). */
package io.github.aminmh.developerassistant.core

import java.net.URI
import java.net.URISyntaxException

/** Text from the server is shown as text: commit messages and contract descriptions are written by other people. */
fun escape(text: String): String = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\"", "&quot;").replace("'", "&#39;")

/** Whether a new or updated event deserves a notification. The caller makes sure that each event gets one at most once. */
fun shouldNotify(event: ChangeEvent, threshold: Severity, drafts: Boolean, branches: Boolean): Boolean =
    !event.seen && !event.underReview && event.review != Review.CLEARED && atLeast(event.shownSeverity, threshold) &&
        (drafts || event.kind != EventKind.DRAFT) && (branches || event.lane.isNullOrEmpty())

private val TOKEN = Regex("^ide_[0-9a-f]{24}\\.[A-Za-z0-9_-]{43}$")

fun isIdeToken(value: String): Boolean = TOKEN.matches(value)

/** Why a server address cannot be used; null when it can. */
fun addressProblem(address: String): String? {
    val uri = try { URI(address.trim()) } catch (_: URISyntaxException) { return "This is not an address." }
    return when {
        uri.scheme != "http" && uri.scheme != "https" -> "The address starts with http:// or https://."
        uri.host.isNullOrEmpty() -> "This is not an address."
        uri.userInfo != null -> "Leave the user name and password out of the address."
        else -> null
    }
}

/** `failure`: why the details could not be loaded. `loading`: they are still on their way. */
fun changePage(event: ChangeEvent, detail: EventDetail?, freshness: String? = null, failure: String? = null, loading: Boolean = false): String = buildString {
    fun line(tag: String, text: String) { append("<$tag>").append(text).append("</$tag>\n") }
    fun note(text: String) = line("p", "<i>${escape(text)}</i>")
    fun rows(rows: List<String>) { if (rows.isNotEmpty()) line("ul", rows.joinToString("") { "<li>$it</li>" }) }
    fun code(text: String) = "<code>${escape(text)}</code>"
    fun item(item: ChangeItem) = "<b>${item.severity.word}</b> ${escape(item.message)}${if (item.pointer.isEmpty()) "" else " ${code(item.pointer)}"}"
    fun place(file: String, line: Int?) = code("$file${line?.let { ":$it" } ?: ""}")

    line("h2", escape(title(event, detail?.contract?.name)))
    if (event.review == Review.PENDING) note("AI review of the back-end code is running. This page changes when it ends.")
    if (event.kind == EventKind.DRAFT) note("Draft: this change is not committed yet and may still change. It closes when it is committed.")
    val origin = event.origin
    rows(listOfNotNull(
        "When: ${escape(localTime(event.createdAt))}",
        origin?.let { "Who: ${escape(originLine(event).ifEmpty { "unknown" })}" },
        origin?.subject?.ifEmpty { null }?.let { "Commit: “${escape(it)}”" },
        "Severity: ${event.shownSeverity?.word ?: "none"} (${event.summary.breaking} breaking, ${event.summary.risky} risky, ${event.summary.safe} safe)",
        "Project: ${escape(event.project)}${if (event.kind == EventKind.USAGE) " (consumer: ${escape(event.consumerProjectId)})" else ""}",
        "You have acknowledged this change.".takeIf { event.seen },
    ))
    if (detail == null) {
        rows(event.headline.map(::item))
        if (failure != null) note("The details could not be loaded: $failure") else if (loading) note("Loading the details…")
        return@buildString
    }
    for (entry in detail.entries) {
        line("h3", "${escape(entry.operation)}: ${entry.severity.word}")
        rows(entry.items.map(::item))
        entry.handler?.let { line("p", "Handled in ${place(it.file, it.line)}") }
        if (entry.calls.isNotEmpty()) {
            line("p", if (event.kind == EventKind.USAGE) "Called from ${escape(event.consumerProjectId)}:" else "Used here:")
            rows(entry.calls.map { "${place(it.file, it.line)} ${escape(it.symbol)} ${code(it.request)}" })
        } else if (event.kind != EventKind.USAGE) note("No request in this project uses this operation.")
    }
    rows(detail.event.items.filter { it.operation.isNullOrEmpty() }.map(::item))
    detail.staleMocks.forEach { line("p", "Test mock ${place(it.file, it.line)} no longer matches: ${escape(it.problem)}") }
    (detail.notes + listOfNotNull(freshness)).forEach(::note)
}

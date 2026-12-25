/** Which lines get a warning for a set of changes, and what it says (no IDE APIs). The same logic is in ide/vscode/src/marks.ts. */
package io.github.aminmh.developerassistant.core

/** INFO: AI review is running and may find no effect. */
enum class MarkLevel { BREAKING, RISKY, INFO }

data class Mark(
    val projectId: String,
    val file: String,
    /** One-based, as the server reported it. */
    val line: Int?,
    /** The request to look for near that line; null: the line itself is meant (a handler or a test mock). */
    val request: String?,
    val level: MarkLevel,
    val message: String,
    val eventId: String,
    /** Null for test mocks. */
    val operation: String?,
)

/**
 * When two events touch the same call, only the newer one is marked: it describes the contract the code will meet next.
 * What AI review may still withdraw comes last, so it never hides a certain change of the same call.
 */
fun marksOf(details: List<EventDetail>): List<Mark> {
    val marks = LinkedHashMap<Any, Mark>()
    for (detail in details.sortedWith(compareBy<EventDetail> { it.event.underReview }.thenByDescending { it.event.seq })) {
        val event = detail.event
        for (entry in detail.entries.filter { it.severity != Severity.SAFE }) {
            fun mark(file: String, line: Int?, request: String?, level: MarkLevel, reasons: List<ChangeItem>) = Mark(event.project, file, line, request,
                if (event.underReview) MarkLevel.INFO else level,
                "${title(event, detail.contract.name)} — ${entry.operation}: ${reasons.joinToString(" ") { it.message }.ifEmpty { "the operation changed." }}",
                event.eventId, entry.operation)
            if (event.kind == EventKind.USAGE || detail.recipientRole == Role.PROVIDER) {
                // Usage events and the provider's own code changes: the provider code that answers the operation.
                entry.handler?.let { marks.putIfAbsent(listOf(event.project, it.file, entry.operation), mark(it.file, it.line, null, MarkLevel.RISKY, entry.items)) }
                continue
            }
            val level = if (event.atMostRisky(entry.severity) == Severity.BREAKING) MarkLevel.BREAKING else MarkLevel.RISKY
            for (call in entry.calls) marks.putIfAbsent(listOf(event.project, call.file, call.line, entry.operation),
                mark(call.file, call.line, call.request, level, entry.items.filter { it.severity != Severity.SAFE }))
        }
    }
    return marks.values + staleMockWarnings(details).map { Mark(it.projectId, it.file, it.line, null, MarkLevel.RISKY, it.message, it.eventId, null) }
}

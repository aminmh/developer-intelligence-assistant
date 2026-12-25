/** Shapes the Developer Assistant server sends, the texts made from them, and the in-memory event list (no IDE APIs). */
package io.github.aminmh.developerassistant.core

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import java.time.DateTimeException
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/** Unknown fields are ignored, and an unknown value of an enum becomes the field's default: the server may be newer. */
val wireJson = Json { ignoreUnknownKeys = true; coerceInputValues = true; explicitNulls = false }

@Serializable
enum class Severity {
    @SerialName("breaking") BREAKING,
    @SerialName("risky") RISKY,
    @SerialName("safe") SAFE;

    val word get() = name.lowercase()
}

/** CONTRACT, CODE, DRAFT: the provider side changed, sent to consumers. USAGE: a consumer's use changed, sent to providers. */
@Serializable
enum class EventKind {
    @SerialName("contract") CONTRACT,
    @SerialName("code") CODE,
    @SerialName("usage") USAGE,
    @SerialName("draft") DRAFT,
}

/** AI review of a back-end code change: running, ended, or ended without finding an effect. */
@Serializable
enum class Review {
    @SerialName("pending") PENDING,
    @SerialName("done") DONE,
    @SerialName("cleared") CLEARED,
}

@Serializable
enum class Role {
    @SerialName("consumer") CONSUMER,
    @SerialName("provider") PROVIDER,
}

@Serializable
data class ChangeItem(
    val severity: Severity = Severity.RISKY,
    val code: String = "",
    val operation: String? = null,
    val pointer: String = "",
    val message: String = "",
)

@Serializable
data class Summary(val breaking: Int = 0, val risky: Int = 0, val safe: Int = 0)

/** Who caused an event: the commit's author, branch and time, or a draft's author. */
@Serializable
data class Origin(
    val author: String? = null,
    val branch: String? = null,
    @SerialName("commit_sha") val commitSha: String? = null,
    @SerialName("committed_at") val committedAt: String? = null,
    val subject: String? = null,
    @SerialName("pushed_by") val pushedBy: String? = null,
    val draft: Boolean = false,
) {
    val who get() = author?.ifEmpty { null } ?: pushedBy?.ifEmpty { null }
}

/** One change event as listed or pushed: the most severe items only (`headline`); a detail has all of them (`items`). */
@Serializable
data class ChangeEvent(
    val seq: Long,
    @SerialName("event_id") val eventId: String,
    @SerialName("source_id") val sourceId: String = "",
    @SerialName("consumer_project_id") val consumerProjectId: String = "",
    @SerialName("recipient_project_id") val recipientProjectId: String? = null,
    @SerialName("recipient_role") val recipientRole: Role? = null,
    val origin: Origin? = null,
    /** Set when the change was made on a branch other than the one the contract tracks (not merged yet). */
    val lane: String? = null,
    val kind: EventKind = EventKind.CONTRACT,
    @SerialName("to_version_id") val toVersionId: String? = null,
    @SerialName("max_severity") val maxSeverity: Severity? = null,
    val summary: Summary = Summary(),
    val headline: List<ChangeItem> = emptyList(),
    val items: List<ChangeItem> = emptyList(),
    @SerialName("created_at") val createdAt: String = "",
    val acknowledged: Boolean? = null,
    val review: Review? = null,
) {
    /** The project this event was listed or pushed for (older servers name only the consumer). */
    val project get() = recipientProjectId?.ifEmpty { null } ?: consumerProjectId

    /** The severity to show: drafts and changes on another branch are heads-ups, never more than risky. */
    val shownSeverity get() = atMostRisky(maxSeverity)

    fun atMostRisky(severity: Severity?): Severity? =
        if ((kind == EventKind.DRAFT || !lane.isNullOrEmpty()) && severity == Severity.BREAKING) Severity.RISKY else severity

    /** Only a possibility so far: the review may find no effect. It is shown, but never announced or counted. */
    val underReview get() = review == Review.PENDING && maxSeverity != Severity.BREAKING

    val seen get() = acknowledged == true

    /** Typed client code can be generated only from an event that names a contract version. */
    val canRegenerate get() = !toVersionId.isNullOrEmpty() && (kind == EventKind.CONTRACT || kind == EventKind.CODE)

    val canProposeContractPatch get() = kind == EventKind.CODE && recipientRole == Role.PROVIDER
}

/** A request in consumer code. `projectId` is set when it lives in another project (usage events). */
@Serializable
data class ImpactCall(
    val file: String = "",
    val line: Int? = null,
    val symbol: String = "",
    val request: String = "",
    @SerialName("project_id") val projectId: String? = null,
    val operation: String? = null,
)

@Serializable
data class Handler(val file: String = "", val line: Int? = null)

@Serializable
data class ImpactEntry(
    val operation: String = "",
    val severity: Severity = Severity.RISKY,
    val items: List<ChangeItem> = emptyList(),
    val calls: List<ImpactCall> = emptyList(),
    /** The provider file whose code answers the operation. */
    val handler: Handler? = null,
)

/** The consumer revision a detail's call sites were read from. */
@Serializable
data class CallSitesFrom(
    @SerialName("commit_sha") val commitSha: String? = null,
    val branch: String? = null,
    @SerialName("indexed_at") val indexedAt: String? = null,
)

@Serializable
data class Contract(@SerialName("source_id") val sourceId: String = "", val name: String = "")

/** A test mock of the consumer that the new contract version no longer agrees with. */
@Serializable
data class StaleMock(
    val file: String = "",
    val test: String = "",
    val line: Int = 1,
    val operation: String = "",
    val fields: List<String> = emptyList(),
    val problem: String = "",
)

@Serializable
data class EventDetail(
    val event: ChangeEvent,
    @SerialName("call_sites_from") val callSitesFrom: CallSitesFrom? = null,
    @SerialName("recipient_role") val recipientRole: Role? = null,
    val contract: Contract = Contract(),
    val entries: List<ImpactEntry> = emptyList(),
    val notes: List<String> = emptyList(),
    @SerialName("stale_mocks") val staleMocks: List<StaleMock> = emptyList(),
)

// ── texts ───────────────────────────────────────────────────────────────────

private fun plural(count: Int, word: String) = "$count $word${if (count == 1) "" else "s"}"

/** What kind of change it was, in a few words. */
fun title(event: ChangeEvent, contract: String? = null): String {
    val named = contract?.ifEmpty { null }
    val base = when (event.kind) {
        EventKind.CODE -> if (event.recipientRole == Role.PROVIDER) "Your code changed; ${named ?: "the contract"} was not updated"
            else "Back-end code changed"
        EventKind.DRAFT -> "Draft: ${named ?: "An API contract"} (not committed)"
        EventKind.USAGE -> "${event.consumerProjectId} changed how it uses ${named ?: "the API"}"
        EventKind.CONTRACT -> "${named ?: "An API contract"} changed"
    } + if (event.underReview) " (AI review running)" else ""
    return if (event.lane.isNullOrEmpty()) base else "$base on branch ${event.lane} (not merged)"
}

/** One line for a notification: "Pets API changed (by Amin on main): tag was removed. (+2 more)". */
fun describe(event: ChangeEvent, contract: String? = null): String {
    val by = event.origin?.who?.let { who -> " (by $who${event.origin.branch?.ifEmpty { null }?.let { " on $it" } ?: ""})" } ?: ""
    val what = title(event, contract) + by
    val first = event.headline.firstOrNull() ?: return "$what."
    val more = event.summary.breaking + event.summary.risky - 1
    return "$what: ${first.message}${if (more > 0) " (+$more more)" else ""}"
}

private val SHORT_TIME = DateTimeFormatter.ofPattern("d MMM HH:mm")

/** A server time in the user's time zone; the text itself when it is not a time. */
fun localTime(value: String): String = try {
    OffsetDateTime.parse(value.trim().replace(' ', 'T').let { if (it.contains(Regex("(Z|[+-]\\d\\d:?\\d\\d)$"))) it else "${it}Z" })
        .atZoneSameInstant(ZoneId.systemDefault()).format(SHORT_TIME)
} catch (_: DateTimeException) { value }

/** "by Amin · release.5.6.0 · a81f12c · 29 Nov 14:45"; empty when the server said nothing about it. */
fun originLine(event: ChangeEvent): String {
    val origin = event.origin ?: return ""
    val pusher = origin.pushedBy?.takeIf { it.isNotEmpty() && it != origin.who }
    val time = origin.committedAt?.ifEmpty { null } ?: event.createdAt.takeIf { origin.draft }
    return listOfNotNull(origin.who?.let { "by $it${if (pusher != null) " (pushed by $pusher)" else ""}" }, origin.branch, origin.commitSha?.take(7),
        time?.let(::localTime)).filter { it.isNotEmpty() }.joinToString(" · ")
}

/** The commands that work for an event, by the names both clients use. */
fun commandsFor(event: ChangeEvent): List<String> = listOfNotNull("showChange", "acknowledge".takeUnless { event.seen },
    "regenerateClient".takeIf { event.canRegenerate }, "proposeContractPatch".takeIf { event.canProposeContractPatch })

data class ConnectionState(
    val open: List<ChangeEvent>,
    val reviewing: Int,
    val projects: List<String>,
    val live: Boolean,
    val longPolling: Boolean,
    val unreachable: List<String>,
    val forbidden: List<String>,
)

/** `level` is null when nothing is open. */
data class StatusLine(val level: Severity?, val text: String, val tooltip: String)

/** Status bar text and tooltip. Projects that cannot be reached are named; the others stay connected. */
fun statusLine(state: ConnectionState): StatusLine {
    val reached = state.projects - state.unreachable.toSet() - state.forbidden.toSet()
    val connection = when {
        !state.live -> "Reconnecting (checking every 2 minutes)"
        state.longPolling -> "Live (long polling: this network or tunnel holds back streamed updates)"
        else -> "Live"
    }
    return StatusLine(
        if (state.open.any { it.shownSeverity == Severity.BREAKING }) Severity.BREAKING else Severity.RISKY.takeIf { state.open.isNotEmpty() },
        "API ${if (state.open.isEmpty()) "OK" else plural(state.open.size, "change")}" +
            if (state.unreachable.isEmpty()) "" else " · ${state.unreachable.joinToString()} unreachable",
        listOfNotNull("Developer Assistant",
            "AI review running for ${plural(state.reviewing, "more change")}".takeIf { state.reviewing > 0 },
            "${reached.joinToString()}: $connection".takeIf { reached.isNotEmpty() },
            "${state.unreachable.joinToString()}: could not be reached, trying again automatically".takeIf { state.unreachable.isNotEmpty() },
            "${state.forbidden.joinToString()}: you no longer have access".takeIf { state.forbidden.isNotEmpty() }).joinToString("\n"))
}

/** A note when the call sites come from another commit than the developer's checkout; null when they match or nothing is known. */
fun callSitesNote(from: CallSitesFrom?, localHead: String?): String? {
    val indexed = from?.commitSha?.ifEmpty { null } ?: return null
    if (localHead.isNullOrEmpty() || indexed == localHead) return null
    val branch = from.branch?.ifEmpty { null }?.let { " on $it" } ?: ""
    val time = from.indexedAt?.ifEmpty { null }?.let { ", indexed ${it.replace('T', ' ').take(16)}" } ?: ""
    return "Call sites come from commit ${indexed.take(7)}$branch$time; your checkout is at ${localHead.take(7)}. " +
        "Lines are re-found in your files, but calls added since then are not checked."
}

data class MockWarning(val projectId: String, val file: String, val line: Int, val message: String, val eventId: String)

/** One warning per stale mock line, newest event first; a line warned by a newer event is skipped. */
fun staleMockWarnings(details: List<EventDetail>): List<MockWarning> = details.sortedByDescending { it.event.seq }
    .filter { it.event.kind == EventKind.CONTRACT }
    .flatMap { detail ->
        detail.staleMocks.map { mock ->
            val fields = if (mock.fields.isEmpty()) "" else " (${mock.fields.joinToString()})"
            MockWarning(detail.event.project, mock.file, mock.line, "This mock of ${mock.operation} no longer matches ${detail.contract.name}$fields: " +
                "${mock.problem}. Test \"${mock.test}\" may pass while the real API differs.", detail.event.eventId)
        }
    }.distinctBy { it.file to it.line }

// ── the event list ──────────────────────────────────────────────────────────

/** What an arriving event did to the list; SAME when the client already had it. */
enum class Arrival { NEW, UPDATED, REMOVED, SAME }

/**
 * The events the client knows about. They arrive from three places (the first listing, the live stream, polling after a
 * disconnect) and may repeat; `add` keeps the copy with the highest `seq`: an event gets a new `seq` when its review ends.
 */
class EventList {
    private val byId = LinkedHashMap<String, ChangeEvent>()

    /** Events whose review found nothing, by the `seq` they were withdrawn at: an older copy may still arrive. */
    private val withdrawn = HashMap<String, Long>()

    @Synchronized
    fun add(event: ChangeEvent): Arrival {
        val known = byId[event.eventId]
        if (event.seq < maxOf(known?.seq ?: 0, withdrawn[event.eventId] ?: 0)) return Arrival.SAME
        if (event.review == Review.CLEARED) {
            withdrawn[event.eventId] = event.seq
            return if (byId.remove(event.eventId) != null) Arrival.REMOVED else Arrival.SAME
        }
        byId[event.eventId] = event.copy(acknowledged = event.acknowledged ?: known?.acknowledged ?: false)
        return when {
            known == null -> Arrival.NEW
            event.seq > known.seq -> Arrival.UPDATED
            else -> Arrival.SAME
        }
    }

    @Synchronized
    fun acknowledge(eventId: String) { byId.computeIfPresent(eventId) { _, event -> event.copy(acknowledged = true) } }

    @Synchronized
    fun get(eventId: String): ChangeEvent? = byId[eventId]

    /** Newest first. */
    @Synchronized
    fun all(): List<ChangeEvent> = byId.values.sortedByDescending { it.seq }

    /** Unacknowledged events at or above `threshold`, newest first. */
    fun open(threshold: Severity): List<ChangeEvent> = all().filter { !it.seen && atLeast(it.shownSeverity, threshold) }

    /** The open events that are certain enough to count and announce. */
    fun confirmed(threshold: Severity): List<ChangeEvent> = open(threshold).filterNot { it.underReview }

    @Synchronized
    fun clear() { byId.clear(); withdrawn.clear() }
}

fun atLeast(severity: Severity?, threshold: Severity): Boolean = severity != null && severity <= threshold

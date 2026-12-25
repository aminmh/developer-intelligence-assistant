/**
 * How change events reach the IDE: the first connection, the live stream, and long-polling (no IDE APIs).
 *
 * Spec: .archcore/api-alerts-and-requests/api-change-alert-delivery.spec.md (clauses 1-6). The same logic is in
 * ide/vscode/src/delivery.ts; ide/shared/cases/delivery.json holds both to the same behavior.
 */
package io.github.aminmh.developerassistant.core

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.joinAll
import kotlinx.coroutines.launch
import kotlinx.coroutines.selects.select
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.util.concurrent.ConcurrentHashMap

const val LONG_POLL_SECONDS = 25

/** CONNECTING until the first answer; FORBIDDEN is final until the client reconnects. */
enum class ProjectState { CONNECTING, LIVE, UNREACHABLE, FORBIDDEN }

/** What the IDE does with news. Called from one coroutine at a time; must not block. */
interface DeliveryHost {
    /** Events of one project, oldest first; they may repeat. `notify` is false for what existed before the start. */
    fun onEvents(events: List<ChangeEvent>, notify: Boolean)

    /** The connection or a project's state changed. */
    fun onChange()
    fun onAccessLost(project: String)
    fun onTokenRejected()
}

class DeliveryTimes(
    /** How long the live stream may stay silent before the client switches to long-polling. */
    val watchdogMs: Long = 10_000,
    /** How often to ask again while the stream is down, or for a project that did not answer. */
    val pollMs: Long = 2 * 60_000,
    val backoffMs: (failures: Int) -> Long = { failures -> minOf(60_000L, 1000L shl minOf(failures, 6)) },
)

/** Run the first exchange until it succeeds, waiting longer after each failure (at most 60 s). Throws only when the token is refused. */
suspend fun <T> retryUntilReachable(times: DeliveryTimes = DeliveryTimes(), onUnreachable: (Exception) -> Unit, attempt: suspend () -> T): T {
    var failures = 0
    while (true) {
        try { return attempt() } catch (error: CancellationException) { throw error } catch (error: Exception) {
            if (isTokenRejected(error)) throw error
            onUnreachable(error)
            delay(times.backoffMs(++failures))
        }
    }
}

/** Every project has its own cursor and state, so one that is slow, unreachable or forbidden never holds back the others. */
class Delivery(
    private val api: DeliveryApi,
    private val host: DeliveryHost,
    projects: List<String>,
    private val times: DeliveryTimes = DeliveryTimes(),
    /** Runs one thing at a time, so the fields below need no locks. */
    private val oneAtATime: CoroutineDispatcher = Dispatchers.Default.limitedParallelism(1),
) {
    @Volatile var longPolling = false
        private set
    @Volatile private var streamOpen = false
    private val order = projects.distinct()
    private val states = ConcurrentHashMap(order.associateWith { ProjectState.CONNECTING })
    private val cursors = HashMap<String, Long>()
    private var work: Job? = null

    /** Whether changes arrive as they happen for every project that can be reached. */
    val live get() = if (longPolling) inState(ProjectState.LIVE).isNotEmpty() else streamOpen

    fun inState(state: ProjectState): List<String> = order.filter { states[it] == state }

    private fun active() = order.filter { states[it] != ProjectState.FORBIDDEN }

    /** Load what exists, then keep listening until cancelled, or until the token is refused. */
    suspend fun run() = withContext(oneAtATime) {
        val all = launch {
            launch { catchUp(active()) }                             // a slow project does not hold back the others
            launch {
                while (!longPolling) {                               // long-polling retries by itself
                    delay(times.pollMs)
                    if (!longPolling) launch { catchUp(if (streamOpen) inState(ProjectState.UNREACHABLE) else active()) }
                }
            }
            launch { listen() }
        }
        work = all
        all.join()
    }

    // ── answers ─────────────────────────────────────────────────────────────

    private fun received(project: String, events: List<ChangeEvent>) {
        val known = cursors[project]
        cursors[project] = maxOf(known ?: 0, events.maxOfOrNull { it.seq } ?: 0)
        setState(project, ProjectState.LIVE)
        // A project's first answer is its history: list it without announcing every old change.
        if (events.isNotEmpty()) host.onEvents(events.sortedBy { it.seq }, known != null)
    }

    /** Records a failed request of one project. Returns false when asking again is pointless. */
    private fun failed(project: String, error: Exception): Boolean {
        when {
            isTokenRejected(error) -> {
                if (work?.isActive != true) return false
                work?.cancel()
                host.onTokenRejected()
                return false
            }
            error is ApiError && error.status == 403 -> {
                if (setState(project, ProjectState.FORBIDDEN)) host.onAccessLost(project)
                return false
            }
        }
        setState(project, ProjectState.UNREACHABLE)
        return true
    }

    private fun setState(project: String, state: ProjectState): Boolean {
        if (states.put(project, state) == state) return false
        host.onChange()
        return true
    }

    /** Ask each project once for what it has after its cursor; each answer is shown as it arrives. */
    private suspend fun catchUp(projects: List<String>) = coroutineScope {
        projects.map { project ->
            launch {
                try { received(project, api.events(project, cursors[project] ?: 0, 0)) }
                catch (error: CancellationException) { throw error }
                catch (error: Exception) { failed(project, error) }
            }
        }.joinAll()
    }

    // ── live stream ─────────────────────────────────────────────────────────

    private suspend fun listen() = coroutineScope {
        var attempt = 0
        while (true) {
            val projects = active().ifEmpty { return@coroutineScope }
            val opened = CompletableDeferred<Unit>()
            var failure: Exception? = null
            val stream = launch {
                try {
                    api.stream(projects, onOpen = {
                        opened.complete(Unit)
                        attempt = 0
                        streamOpen = true
                        host.onChange()
                        this@coroutineScope.launch { catchUp(projects) }   // anything pushed while reconnecting
                    }, onEvent = ::pushed)
                } catch (error: CancellationException) { throw error } catch (error: Exception) { failure = error }
            }
            // Some tunnels deliver the stream's headers but hold back its data. If the stream does not say "connected" in
            // time, stop trusting it and long-poll instead.
            val answered = withTimeoutOrNull(times.watchdogMs) { select { opened.onAwait {}; stream.onJoin {} } }
            if (answered == null) {
                stream.cancel()
                longPoll(this)
                return@coroutineScope
            }
            stream.join()
            failure?.takeIf(::isTokenRejected)?.let { failed(projects.first(), it); return@coroutineScope }
            if (streamOpen) { streamOpen = false; host.onChange() }
            // The stream is refused as a whole when one project is not allowed: ask each one, to drop only that one.
            if ((failure as? ApiError)?.status == 403) catchUp(projects)
            delay(times.backoffMs(attempt++))
        }
    }

    private fun pushed(event: ChangeEvent) {
        if (states[event.project] == ProjectState.FORBIDDEN) return
        // Without a first answer the cursor stays unset, so the project's history is still asked for.
        cursors.computeIfPresent(event.project) { _, known -> maxOf(known, event.seq) }
        host.onEvents(listOf(event), true)
    }

    // ── long-polling ────────────────────────────────────────────────────────

    /** One loop per project: the server holds each request until a change arrives. */
    private fun longPoll(scope: CoroutineScope) {
        longPolling = true
        host.onChange()
        for (project in active()) scope.launch {
            var failures = 0
            while (true) {
                val cursor = cursors[project]
                try {
                    received(project, api.events(project, cursor ?: 0, if (cursor == null) 0 else LONG_POLL_SECONDS))
                    failures = 0
                } catch (error: CancellationException) { throw error } catch (error: Exception) {
                    if (!failed(project, error)) return@launch
                    delay(times.backoffMs(++failures))
                }
            }
        }
    }
}

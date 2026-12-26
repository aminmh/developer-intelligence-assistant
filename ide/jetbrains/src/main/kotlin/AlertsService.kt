package io.github.aminmh.developerassistant

import com.intellij.ide.BrowserUtil
import com.intellij.ide.trustedProjects.TrustedProjects
import com.intellij.ide.trustedProjects.TrustedProjectsListener
import com.intellij.notification.Notification
import com.intellij.notification.NotificationAction
import com.intellij.notification.NotificationGroupManager
import com.intellij.notification.NotificationType
import com.intellij.openapi.application.EDT
import com.intellij.openapi.application.readAction
import com.intellij.openapi.components.Service
import com.intellij.openapi.components.service
import com.intellij.openapi.components.serviceIfCreated
import com.intellij.openapi.diagnostic.logger
import com.intellij.openapi.project.Project
import com.intellij.openapi.project.ProjectManager
import com.intellij.openapi.roots.ProjectRootManager
import com.intellij.openapi.startup.ProjectActivity
import com.intellij.openapi.vfs.LocalFileSystem
import com.intellij.openapi.vfs.VirtualFile
import com.intellij.util.net.JdkProxyProvider
import com.intellij.util.net.ssl.CertificateManager
import io.github.aminmh.developerassistant.core.ApiError
import io.github.aminmh.developerassistant.core.Arrival
import io.github.aminmh.developerassistant.core.ChangeEvent
import io.github.aminmh.developerassistant.core.ConnectionState
import io.github.aminmh.developerassistant.core.Delivery
import io.github.aminmh.developerassistant.core.DeliveryHost
import io.github.aminmh.developerassistant.core.DeveloperAssistantApi
import io.github.aminmh.developerassistant.core.EventDetail
import io.github.aminmh.developerassistant.core.EventList
import io.github.aminmh.developerassistant.core.ProjectState
import io.github.aminmh.developerassistant.core.Severity
import io.github.aminmh.developerassistant.core.StatusLine
import io.github.aminmh.developerassistant.core.callSitesNote
import io.github.aminmh.developerassistant.core.describe
import io.github.aminmh.developerassistant.core.escape
import io.github.aminmh.developerassistant.core.nextTaskLink
import io.github.aminmh.developerassistant.core.nextTaskNews
import io.github.aminmh.developerassistant.core.nextTaskText
import io.github.aminmh.developerassistant.core.marksOf
import io.github.aminmh.developerassistant.core.readGit
import io.github.aminmh.developerassistant.core.retryUntilReachable
import io.github.aminmh.developerassistant.core.shouldNotify
import io.github.aminmh.developerassistant.core.statusLine
import io.github.aminmh.developerassistant.settings.AlertSettings
import io.github.aminmh.developerassistant.settings.ProjectChoice
import io.github.aminmh.developerassistant.settings.TokenStore
import io.github.aminmh.developerassistant.ui.AffectedLines
import io.github.aminmh.developerassistant.ui.Commands
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext
import java.net.http.HttpClient
import java.nio.file.Path
import java.time.Duration
import java.util.concurrent.ConcurrentHashMap

/** Where the connection is. Everything but READY is explained in the tool window, with a way to go on. */
enum class Phase { STARTING, UNTRUSTED, SIGNED_OUT, TOKEN_REJECTED, UNREACHABLE, NO_PROJECT, READY }

/** What the tool window and the status bar show: replaced as a whole, never changed. */
data class AlertsView(
    val phase: Phase = Phase.STARTING,
    val message: String? = null,
    /** Newest first. */
    val events: List<ChangeEvent> = emptyList(),
    val details: Map<String, EventDetail> = emptyMap(),
    /** Per event: a note when its calls come from another commit than the checkout. */
    val freshness: Map<String, String> = emptyMap(),
    /** Per event: why its details could not be loaded. */
    val failures: Map<String, String> = emptyMap(),
    val unreachable: List<String> = emptyList(),
    /** The number of new changes, without those that AI review may still withdraw. */
    val waiting: Int = 0,
    val status: StatusLine? = null,
)

/** One IDE project's connection to the server: signs in, finds its project IDs, receives changes, and tells the UI. */
@Service(Service.Level.PROJECT)
class AlertsService(private val project: Project, private val scope: CoroutineScope) : DeliveryHost {
    /** Lives from finding the projects until the next restart. */
    class Session(val api: DeveloperAssistantApi, val roots: Map<String, List<VirtualFile>>) {
        @Volatile internal var delivery: Delivery? = null
    }

    /** A request to show an event; a new object each time, so the same event can be asked for again. */
    class Shown(val eventId: String)

    private val log = logger<AlertsService>()
    private val events = EventList()
    private val details = ConcurrentHashMap<String, EventDetail>()
    private val freshness = ConcurrentHashMap<String, String>()
    private val failures = ConcurrentHashMap<String, String>()

    /** Events the developer was told about, so a review that ends later, or a reconnect, does not repeat the message. */
    private val announced = ConcurrentHashMap.newKeySet<String>()
    private val notifications = ConcurrentHashMap<String, Notification>()
    private val starts = Channel<Unit>(Channel.CONFLATED)
    private val refreshes = Channel<Unit>(Channel.CONFLATED)
    private val detailRequests = Semaphore(6)
    @Volatile private var session: Session? = null
    private var phase = Phase.STARTING
    private var message: String? = null
    private val current = MutableStateFlow(AlertsView())
    private val asked = MutableStateFlow<Shown?>(null)

    val view: StateFlow<AlertsView> = current.asStateFlow()
    val shown: StateFlow<Shown?> = asked.asStateFlow()
    val connection: Session? get() = session
    val projects: List<String> get() = session?.roots?.keys?.toList().orEmpty()

    init {
        // A restart cancels the running session and waits for its end, so two never overlap.
        scope.launch(Dispatchers.Default) { starts.receiveAsFlow().collectLatest { run() } }
    }

    /** Connect, or connect again with the present settings. */
    fun restart() { starts.trySend(Unit) }

    // ── one session ─────────────────────────────────────────────────────────

    private suspend fun run() {
        session = null
        events.clear(); details.clear(); freshness.clear(); failures.clear()
        project.service<AffectedLines>().show(emptyList())
        project.service<DraftCheck>().clear()
        if (!TrustedProjects.isProjectTrusted(project)) return show(Phase.UNTRUSTED)
        show(Phase.STARTING)
        val token = withContext(Dispatchers.IO) { TokenStore.read() }
            ?: return show(Phase.SIGNED_OUT, "The IDE's password store did not keep your token.".takeIf { AlertSettings.get().state.signedIn })
        val client = ideHttpClient()
        try {
            val api = DeveloperAssistantApi(AlertSettings.get().serverUrl, token, client, log::warn)
            val roots = retryUntilReachable(onUnreachable = { show(Phase.UNREACHABLE, reason(it)) }) { findProjects(api) }
            val session = Session(api, roots).also { session = it }
            if (roots.isEmpty()) {
                show(Phase.NO_PROJECT)
                watchNextTasks(api)                                  // they do not depend on the checkout
            } else coroutineScope {
                launch { watchNextTasks(api) }
                launch { for (request in refreshes) refresh(session) }
                launch { readContracts(session) }
                val delivery = Delivery(api, this@AlertsService, roots.keys.toList()).also { session.delivery = it }
                show(Phase.READY)
                delivery.run()
            }
            awaitCancellation()                                      // the details stay readable when nothing is left to listen to
        } catch (error: ApiError) {
            show(Phase.TOKEN_REJECTED)                               // the only error that is not tried again
        } catch (error: CancellationException) { throw error } catch (error: Exception) {
            log.warn("The connection ended with an unexpected error", error)
            show(Phase.UNREACHABLE, reason(error))
            delay(RESTART_AFTER_MS)
            restart()
        } finally { client.shutdownNow() }
    }

    /** Tells the user about the task DIA suggests next, now and every few minutes. The user takes or skips it in the browser. */
    private suspend fun watchNextTasks(api: DeveloperAssistantApi) {
        while (true) {
            if (AlertSettings.get().state.notifyNextTasks) try {
                val listed = api.nextTasks()
                val news = AlertSettings.get().toldNextTasks { known -> nextTaskNews(listed, known).let { it.known to it.tell } }
                for (task in news) {
                    val link = nextTaskLink(AlertSettings.get().serverUrl, task)
                    tell(nextTaskText(task), NotificationType.INFORMATION,
                        *listOfNotNull(link?.let { NotificationAction.createSimpleExpiring("Open in DIA") { BrowserUtil.browse(it) } }).toTypedArray())
                }
            } catch (error: CancellationException) { throw error } catch (error: Exception) {
                log.debug("No next tasks: ${error.message}")         // an older server, Planning switched off, or a teammate token
            }
            delay(NEXT_TASKS_EVERY_MS)
        }
    }

    /** Which contract files are served from here, and whether generated client code fell behind. Alerts work without either. */
    private suspend fun readContracts(session: Session) {
        for (id in session.roots.keys) try {
            val contracts = session.api.contracts(id)
            project.service<DraftCheck>().serve(session, id, contracts)
            project.service<ClientCode>().checkGenerated(contracts)
        } catch (error: CancellationException) { throw error } catch (error: Exception) { log.warn("The contracts of $id could not be read: ${error.message}") }
    }

    /** Chosen IDs, else a teammate token's own projects, else what the Git remotes belong to; with the folders that hold the code. */
    private suspend fun findProjects(api: DeveloperAssistantApi): Map<String, List<VirtualFile>> {
        val scoped = api.me().projects.orEmpty()
        val folders = folders()
        val checkouts = withContext(Dispatchers.IO) { folders.mapNotNull { folder -> nioPath(folder)?.let(::readGit)?.let { it to folder } } }
        fun around(root: Path, folder: VirtualFile) = listOfNotNull(LocalFileSystem.getInstance().refreshAndFindFileByNioFile(root), folder)
        val chosen = project.service<ProjectChoice>().ids.ifEmpty { scoped }
        if (chosen.isNotEmpty()) {
            val roots = withContext(Dispatchers.IO) { (checkouts.flatMap { (git, folder) -> around(git.root, folder) } + folders).distinct() }
            return chosen.associateWith { roots }
        }
        val found = LinkedHashMap<String, MutableSet<VirtualFile>>()
        var unreachable: Exception? = null
        for ((git, folder) in checkouts) for (remote in git.remotes) {
            try {
                for (id in api.matchProjects(remote)) found.getOrPut(id) { LinkedHashSet() } += withContext(Dispatchers.IO) { around(git.root, folder) }
            } catch (error: CancellationException) { throw error } catch (error: Exception) {
                if (error is ApiError && error.status == 401) throw error
                if (error !is ApiError || error.status >= 500) unreachable = error      // otherwise the match is optional
            }
        }
        if (found.isEmpty()) unreachable?.let { throw it }
        return found.mapValues { it.value.toList() }
    }

    private suspend fun folders(): List<VirtualFile> {
        val base = project.basePath?.let { LocalFileSystem.getInstance().findFileByPath(it) }
        return (listOfNotNull(base) + readAction { ProjectRootManager.getInstance(project).contentRoots.toList() }).distinct()
    }

    // ── news ────────────────────────────────────────────────────────────────

    override fun onEvents(events: List<ChangeEvent>, notify: Boolean) {
        for (event in events) try { receive(event, notify) } catch (error: CancellationException) { throw error } catch (error: Exception) {
            log.warn("Change ${event.eventId} could not be shown", error)       // and go on with the others
        }
        refreshes.trySend(Unit)
        publish()
    }

    private fun receive(event: ChangeEvent, notify: Boolean) {
        val arrival = events.add(event)
        if (arrival == Arrival.SAME) return
        if (arrival != Arrival.NEW) forget(event.eventId)            // what was read about the earlier copy is outdated
        if (arrival == Arrival.REMOVED) notifications.remove(event.eventId)?.expire()
        else if (notify) events.get(event.eventId)?.let(::announce)
    }

    override fun onChange() = publish()

    override fun onAccessLost(project: String) = tell("You no longer have access to project $project.")

    override fun onTokenRejected() = show(Phase.TOKEN_REJECTED)

    private fun forget(eventId: String) { details.remove(eventId); freshness.remove(eventId); failures.remove(eventId) }

    private fun announce(event: ChangeEvent) {
        val settings = AlertSettings.get().state
        if (!shouldNotify(event, settings.notifyOn, settings.notifyDrafts, settings.notifyBranches) || !announced.add(event.eventId)) return
        val breaking = event.shownSeverity == Severity.BREAKING
        val notification = NotificationGroupManager.getInstance()
            .getNotificationGroup(if (breaking) "Developer Assistant: breaking changes" else "Developer Assistant")
            .createNotification("API change", escape(describe(event, details[event.eventId]?.contract?.name)),
                if (breaking) NotificationType.ERROR else NotificationType.WARNING)
            .addAction(NotificationAction.create("Show what changed") { _, shown ->
                shown.hideBalloon()                                  // it would cover the details; it stays in the notification list
                showChange(event.eventId)
            })
            .addAction(NotificationAction.createSimple("Acknowledge") { acknowledge(event.eventId) })
        if (event.canProposeContractPatch) notification.addAction(NotificationAction.createSimple("Propose contract update") {
            project.service<ClientCode>().proposeUpdate(event.eventId)
        })
        notifications[event.eventId] = notification
        notification.whenExpired { notifications.remove(event.eventId, notification) }
        notification.notify(project)
    }

    /** A plain message, with what can be done about it. */
    fun tell(text: String, type: NotificationType = NotificationType.WARNING, vararg actions: NotificationAction) {
        val notification = NotificationGroupManager.getInstance().getNotificationGroup("Developer Assistant").createNotification("Developer Assistant", escape(text), type)
        actions.forEach(notification::addAction)
        notification.notify(project)
    }

    /** Load what the open changes affect and mark it. One at a time, so an earlier round never puts back old marks. */
    private suspend fun refresh(session: Session) {
        val loaded = coroutineScope { events.open(Severity.RISKY).map { async { load(session, it) } }.awaitAll() }.filterNotNull()
        project.service<AffectedLines>().show(marksOf(loaded).map { AffectedLines.Placed(session.roots[it.projectId].orEmpty(), it) })
        publish()
    }

    private suspend fun load(session: Session, event: ChangeEvent): EventDetail? {
        details[event.eventId]?.let { return it }
        return try {
            val detail = detailRequests.withPermit { session.api.eventDetail(event.project, event.eventId) }
            val now = events.get(event.eventId)
            if (now == null || detail.event.seq < now.seq) return null           // replaced while it was being read
            val folder = session.roots[event.project]?.firstNotNullOfOrNull(::nioPath)
            val head = folder?.let { withContext(Dispatchers.IO) { readGit(it) } }?.commit
            callSitesNote(detail.callSitesFrom, head)?.let { freshness[event.eventId] = it }
            failures.remove(event.eventId)
            details[event.eventId] = detail
            detail
        } catch (error: CancellationException) { throw error } catch (error: Exception) {
            failures[event.eventId] = reason(error)
            null
        }
    }

    // ── what the user asks for ──────────────────────────────────────────────

    /** Load an event's details for the tool window, again after a failure. */
    fun loadDetails(eventId: String) {
        val session = session ?: return
        val event = events.get(eventId) ?: return
        if (details.containsKey(eventId)) return
        scope.launch(Dispatchers.Default) { load(session, event); publish() }
    }

    /** Opens the tool window at the change. */
    fun showChange(eventId: String) {
        asked.value = Shown(eventId)
        scope.launch(Dispatchers.EDT) { Commands.openToolWindow(project) }
    }

    /** The change stays new when the server cannot be told. */
    fun acknowledge(eventId: String) {
        val session = session ?: return
        val event = events.get(eventId) ?: return
        scope.launch(Dispatchers.Default) {
            try { session.api.acknowledge(event.project, eventId) } catch (error: CancellationException) { throw error } catch (error: Exception) {
                tell("The change could not be acknowledged: ${reason(error)}")
                return@launch
            }
            events.acknowledge(eventId)
            notifications.remove(eventId)?.expire()
            refreshes.trySend(Unit)
            publish()
        }
    }

    fun event(eventId: String): ChangeEvent? = events.get(eventId)

    /** The folders that hold the code of a server project. */
    fun rootsOf(projectId: String): List<VirtualFile> = session?.roots?.get(projectId).orEmpty()

    // ── state ───────────────────────────────────────────────────────────────

    private fun show(phase: Phase, message: String? = null) = synchronized(this) {
        this.phase = phase
        this.message = message
        publish()
    }

    /** Built and set under one lock, so an older view never replaces a newer one. */
    private fun publish() = synchronized(this) {
        val delivery = session?.delivery
        val unreachable = delivery?.inState(ProjectState.UNREACHABLE).orEmpty()
        val waiting = events.confirmed(Severity.RISKY)
        current.value = AlertsView(phase, message, events.all(), details.toMap(), freshness.toMap(), failures.toMap(), unreachable, waiting.size,
            delivery?.takeIf { phase == Phase.READY }?.let {
                statusLine(ConnectionState(waiting, events.open(Severity.RISKY).count { event -> event.underReview }, projects, it.live, it.longPolling,
                    unreachable, it.inState(ProjectState.FORBIDDEN)))
            })
    }

    companion object {
        private const val RESTART_AFTER_MS = 60_000L
        private const val NEXT_TASKS_EVERY_MS = 5 * 60_000L

        /** After a change that concerns every project: the server address or the token. */
        fun restartAll() = ProjectManager.getInstance().openProjects.forEach { it.serviceIfCreated<AlertsService>()?.restart() }

        private fun reason(error: Exception) = error.message?.ifEmpty { null } ?: error.javaClass.simpleName

        private fun nioPath(file: VirtualFile): Path? = file.fileSystem.getNioPath(file)

        /** Uses the proxy, its sign-in, and the certificates of the IDE's settings. Never follows a redirect: it would carry the token along. */
        private fun ideHttpClient(): HttpClient {
            val proxy = JdkProxyProvider.getInstance()
            return HttpClient.newBuilder().version(HttpClient.Version.HTTP_1_1).connectTimeout(Duration.ofSeconds(10)).proxy(proxy.proxySelector)
                .authenticator(proxy.authenticator).sslContext(CertificateManager.getInstance().sslContext).followRedirects(HttpClient.Redirect.NEVER).build()
        }
    }
}

/** Connects when a project opens. */
class AlertsStartup : ProjectActivity {
    override suspend fun execute(project: Project) = project.service<AlertsService>().restart()
}

/** Connects when the user begins to trust an open project, and stops when they no longer do. */
class TrustListener : TrustedProjectsListener {
    override fun onProjectTrusted(project: Project) { project.serviceIfCreated<AlertsService>()?.restart() }
    override fun onProjectUntrusted(project: Project) { project.serviceIfCreated<AlertsService>()?.restart() }
}

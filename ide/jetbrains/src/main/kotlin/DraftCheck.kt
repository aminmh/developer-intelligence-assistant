package io.github.aminmh.developerassistant

import com.intellij.codeInsight.daemon.DaemonCodeAnalyzer
import com.intellij.notification.NotificationAction
import com.intellij.notification.NotificationType
import com.intellij.openapi.Disposable
import com.intellij.openapi.application.ApplicationManager
import com.intellij.openapi.application.EDT
import com.intellij.openapi.components.Service
import com.intellij.openapi.components.service
import com.intellij.openapi.diagnostic.logger
import com.intellij.openapi.editor.Document
import com.intellij.openapi.fileEditor.FileDocumentManager
import com.intellij.openapi.fileEditor.FileDocumentManagerListener
import com.intellij.openapi.project.Project
import com.intellij.openapi.vfs.VirtualFile
import io.github.aminmh.developerassistant.core.ContractSource
import io.github.aminmh.developerassistant.core.Contracts
import io.github.aminmh.developerassistant.core.DraftPreview
import io.github.aminmh.developerassistant.core.Severity
import io.github.aminmh.developerassistant.core.draftSummary
import io.github.aminmh.developerassistant.core.readGit
import io.github.aminmh.developerassistant.core.staysInside
import io.github.aminmh.developerassistant.settings.AlertSettings
import io.github.aminmh.developerassistant.ui.DraftDialog
import io.github.aminmh.developerassistant.ui.confirmed
import io.github.aminmh.developerassistant.ui.onDisk
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.util.concurrent.ConcurrentHashMap

/**
 * For back-end developers: when the contract file of a project they serve is saved, the server judges it against the
 * committed version. It stores nothing until the developer chooses "Warn consumers".
 */
@Service(Service.Level.PROJECT)
class DraftCheck(private val project: Project, private val scope: CoroutineScope) : Disposable {
    private class Served(val session: AlertsService.Session, val projectId: String, val source: ContractSource)

    /** A checked text of a contract file that would affect consumers. */
    class Draft(val name: String, val content: String, val preview: DraftPreview)

    private val log = logger<DraftCheck>()
    private val served = ConcurrentHashMap<VirtualFile, Served>()
    private val drafts = ConcurrentHashMap<VirtualFile, Draft>()
    private val checks = ConcurrentHashMap<VirtualFile, Job>()

    /** Drafts the developer was told about, so saving the same text again says nothing. */
    private val announced = ConcurrentHashMap.newKeySet<String>()

    init {
        ApplicationManager.getApplication().messageBus.connect(this).subscribe(FileDocumentManagerListener.TOPIC, object : FileDocumentManagerListener {
            override fun beforeDocumentSaving(document: Document) {
                val file = FileDocumentManager.getInstance().getFile(document) ?: return
                if (served.containsKey(file) && AlertSettings.get().state.checkDrafts) check(file, document.text, asked = false)
            }
        })
    }

    override fun dispose() = Unit

    fun serves(file: VirtualFile) = served.containsKey(file)

    fun draftOf(file: VirtualFile): Draft? = drafts[file]

    /** Forget everything of the last connection. */
    fun clear() {
        served.clear()
        checks.values.forEach { it.cancel() }
        checks.clear()
        if (drafts.isNotEmpty()) { drafts.clear(); mark() }
    }

    suspend fun serve(session: AlertsService.Session, projectId: String, contracts: Contracts) {
        for ((path, source) in contracts.servedFiles(projectId)) {
            if (!staysInside(path)) continue
            val file = session.roots[projectId].orEmpty().firstNotNullOfOrNull { it.onDisk(path) } ?: continue
            served[file] = Served(session, projectId, source)
        }
    }

    /** What the menu entry does: check the present text now, and always answer. */
    fun checkNow(file: VirtualFile) {
        FileDocumentManager.getInstance().getDocument(file)?.let { check(file, it.text, asked = true) }
    }

    private fun check(file: VirtualFile, text: String, asked: Boolean) {
        val target = served[file] ?: return
        checks.compute(file) { _, running ->
            running?.cancel()                                        // only the newest text counts
            scope.launch(Dispatchers.Default) {
                if (!asked) delay(DEBOUNCE_MS)
                judge(file, target, text, asked)
            }
        }
    }

    private suspend fun judge(file: VirtualFile, target: Served, text: String, asked: Boolean) {
        val alerts = project.service<AlertsService>()
        val name = target.source.name
        val preview = try { target.session.api.previewDraft(target.projectId, target.source.sourceId, text) }
        catch (error: CancellationException) { throw error } catch (error: Exception) {
            log.warn("The contract draft could not be checked: ${error.message}")
            if (asked) alerts.tell("$name could not be checked: ${error.message}")
            return
        }
        if (preview.unchanged || preview.items.all { it.severity == Severity.SAFE }) {
            if (drafts.remove(file) != null) mark()
            if (asked) alerts.tell(if (preview.unchanged) "$name matches the committed contract." else "This change to $name is safe for consumers.", NotificationType.INFORMATION)
            return
        }
        drafts[file] = Draft(name, text, preview)
        mark()
        if (!announced.add(preview.draftHash) && !asked) return
        alerts.tell(draftSummary(preview, name), if (preview.maxSeverity == Severity.BREAKING) NotificationType.WARNING else NotificationType.INFORMATION,
            NotificationAction.createSimpleExpiring("Show what it breaks") { showImpact(file) },
            NotificationAction.createSimpleExpiring("Warn consumers") { share(file) })
    }

    private fun mark() = DaemonCodeAnalyzer.getInstance(project).restart("Developer Assistant: contract draft")

    fun showImpact(file: VirtualFile) {
        val draft = drafts[file] ?: return
        scope.launch(Dispatchers.EDT) { if (DraftDialog(project, draft).confirmed()) share(file, draft) }
    }

    /** Send the checked text, not a newer one that nobody judged. */
    fun share(file: VirtualFile, draft: Draft? = drafts[file]) {
        val target = served[file]
        val alerts = project.service<AlertsService>()
        if (draft == null || target == null) return alerts.tell("Save the contract file first, so that there is a checked draft to share.")
        scope.launch(Dispatchers.Default) {
            val git = withContext(Dispatchers.IO) { file.parent?.let { it.fileSystem.getNioPath(it) }?.let(::readGit) }
            try { target.session.api.shareDraft(target.projectId, target.source.sourceId, draft.content, git?.branch, git?.commit) }
            catch (error: CancellationException) { throw error } catch (error: Exception) {
                return@launch alerts.tell("The draft was not shared: ${error.message}")
            }
            alerts.tell("Consumers of ${draft.name} were warned about your draft. It closes when the change is committed, or after 72 hours.", NotificationType.INFORMATION)
        }
    }

    private companion object { const val DEBOUNCE_MS = 1500L }
}

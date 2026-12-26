package io.github.aminmh.developerassistant

import com.intellij.notification.NotificationAction
import com.intellij.notification.NotificationType
import com.intellij.openapi.application.EDT
import com.intellij.openapi.application.readAction
import com.intellij.openapi.command.WriteCommandAction
import com.intellij.openapi.components.Service
import com.intellij.openapi.components.service
import com.intellij.openapi.diagnostic.logger
import com.intellij.openapi.fileEditor.FileDocumentManager
import com.intellij.openapi.fileEditor.OpenFileDescriptor
import com.intellij.openapi.project.Project
import com.intellij.openapi.project.guessProjectDir
import com.intellij.openapi.util.text.StringUtil
import com.intellij.openapi.vfs.VfsUtil
import com.intellij.openapi.vfs.VfsUtilCore
import com.intellij.openapi.vfs.VirtualFile
import com.intellij.platform.ide.progress.withBackgroundProgress
import com.intellij.testFramework.LightVirtualFile
import com.intellij.util.ThrowableRunnable
import io.github.aminmh.developerassistant.core.CLIENT_MANIFEST
import io.github.aminmh.developerassistant.core.ClientManifest
import io.github.aminmh.developerassistant.core.Contracts
import io.github.aminmh.developerassistant.core.GeneratedFile
import io.github.aminmh.developerassistant.core.clientIsBehind
import io.github.aminmh.developerassistant.core.patchText
import io.github.aminmh.developerassistant.core.staysInside
import io.github.aminmh.developerassistant.core.wireJson
import io.github.aminmh.developerassistant.settings.ProjectChoice
import io.github.aminmh.developerassistant.ui.FileChange
import io.github.aminmh.developerassistant.ui.GenerateDialog
import io.github.aminmh.developerassistant.ui.ReviewDialog
import io.github.aminmh.developerassistant.ui.confirmed
import io.github.aminmh.developerassistant.ui.onDisk
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerializationException
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import java.io.IOException
import java.time.Instant
import java.util.concurrent.ConcurrentHashMap

/** Client code generated from a contract, and contract updates proposed for changed back-end code. Neither changes a file on its own. */
@Service(Service.Level.PROJECT)
class ClientCode(private val project: Project, private val scope: CoroutineScope) {
    private val log = logger<ClientCode>()
    private val alerts get() = project.service<AlertsService>()

    /** Contracts whose outdated client was mentioned since the project was opened. */
    private val mentioned = ConcurrentHashMap.newKeySet<String>()

    /** Generate client code from the version a change leads to, show the differences, and write it when the developer confirms. */
    fun regenerate(eventId: String) {
        val event = alerts.event(eventId)?.takeIf { it.canRegenerate } ?: return
        val choice = project.service<ProjectChoice>()
        scope.launch(Dispatchers.EDT) {
            val dialog = GenerateDialog(project, choice.clientKind, choice.clientFolder)
            if (!dialog.confirmed()) return@launch
            choice.clientKind = dialog.kind
            choice.clientFolder = dialog.folder
            if (!generate(event.sourceId, event.toVersionId!!, dialog.kind, dialog.folder) || alerts.event(eventId)?.seen != false) return@launch
            alerts.tell("Review the generated files, then acknowledge the change.", NotificationType.INFORMATION,
                NotificationAction.createSimpleExpiring("Acknowledge") { alerts.acknowledge(eventId) })
        }
    }

    /** True when files were written. */
    private suspend fun generate(sourceId: String, versionId: String, kind: String, folder: String): Boolean {
        try {
            val api = alerts.connection?.api ?: throw IOException("There is no connection to Developer Assistant.")
            val root = project.guessProjectDir() ?: throw IOException("This IDE project has no folder.")
            val client = withBackgroundProgress(project, "Generating client code") { api.generate(sourceId, versionId, kind) }
            client.files.firstOrNull { !staysInside(it.path) }?.let { throw IOException("The server named a file outside the folder: ${it.path}") }
            if (client.files.isEmpty()) throw IOException("This contract version has nothing to generate.")
            val changes = client.files.map { generated ->
                val present = root.onDisk("$folder/${generated.path}")
                FileChange(generated.path, present?.let { readAction { textOf(it) } }, StringUtil.convertLineSeparators(generated.content))
            }
            return withContext(Dispatchers.EDT) {
                if (!ReviewDialog(project, folder, changes, client.notes).confirmed()) return@withContext false
                val manifest = MANIFEST.encodeToString(ClientManifest(sourceId, versionId, kind, Instant.now().toString())) + "\n"
                val files = changes.filter { it.before != it.after }.map { GeneratedFile(it.path, it.after) } + GeneratedFile(CLIENT_MANIFEST, manifest)
                WriteCommandAction.writeCommandAction(project).withName("Generate API Client").run(ThrowableRunnable<IOException> {
                    for (file in files) write(root, "$folder/${file.path}", file.content)
                })
                true
            }
        } catch (error: CancellationException) { throw error } catch (error: Exception) {
            log.warn("Client code was not generated: ${error.message}")
            alerts.tell("Client code was not generated: ${error.message}")
            return false
        }
    }

    private fun textOf(file: VirtualFile): String = FileDocumentManager.getInstance().getDocument(file)?.text ?: VfsUtilCore.loadText(file)

    private fun write(root: VirtualFile, path: String, text: String) {
        val folder = VfsUtil.createDirectoryIfMissing(root, path.substringBeforeLast('/')) ?: throw IOException("The folder of $path could not be created.")
        val file = folder.findChild(path.substringAfterLast('/')) ?: folder.createChildData(this, path.substringAfterLast('/'))
        val documents = FileDocumentManager.getInstance()
        val document = documents.getDocument(file) ?: return VfsUtil.saveText(file, text)
        document.setText(text)                                       // so that Undo works, and an open editor shows it
        documents.saveDocument(document)
    }

    /** Say once when code that was generated here is older than the contract version the project follows now. */
    suspend fun checkGenerated(contracts: Contracts) {
        val folder = project.service<ProjectChoice>().clientFolder
        val file = project.guessProjectDir()?.onDisk("$folder/$CLIENT_MANIFEST") ?: return
        val made = try { wireJson.decodeFromString<ClientManifest>(readAction { textOf(file) }) } catch (_: SerializationException) { return } catch (_: IOException) { return }
        val followed = contracts.followedVersion(made.sourceId)
        if (followed == null || !clientIsBehind(made.versionId, followed) || !mentioned.add(made.sourceId)) return
        alerts.tell("The generated API client in $folder is from an older contract version.", NotificationType.WARNING,
            NotificationAction.createSimpleExpiring("Regenerate") { scope.launch(Dispatchers.Default) { generate(made.sourceId, followed, made.target, folder) } })
    }

    /** Ask the AI for the contract update that matches changed back-end code, and open it as a text that belongs to no file. */
    fun proposeUpdate(eventId: String) {
        val event = alerts.event(eventId)?.takeIf { it.canProposeContractPatch } ?: return
        scope.launch(Dispatchers.Default) {
            val patch = try {
                val api = alerts.connection?.api ?: throw IOException("There is no connection to Developer Assistant.")
                withBackgroundProgress(project, "Asking the AI for the matching contract update") { api.contractPatch(event.project, eventId) }
            } catch (error: CancellationException) { throw error } catch (error: Exception) {
                return@launch alerts.tell("No contract update was proposed: ${error.message}")
            }
            val target = readAction { OpenFileDescriptor(project, LightVirtualFile("proposed-contract-update.yaml", patchText(patch))) }
            withContext(Dispatchers.EDT) { target.navigate(true) }
        }
    }

    private companion object { val MANIFEST = Json { prettyPrint = true } }
}

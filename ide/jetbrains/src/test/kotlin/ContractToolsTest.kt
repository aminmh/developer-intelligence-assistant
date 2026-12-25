package io.github.aminmh.developerassistant

import com.intellij.lang.annotation.HighlightSeverity
import com.intellij.notification.Notification
import com.intellij.notification.Notifications
import com.intellij.openapi.command.WriteCommandAction
import com.intellij.openapi.components.service
import com.intellij.openapi.fileEditor.FileDocumentManager
import com.intellij.openapi.fileEditor.FileEditorManager
import com.intellij.openapi.ui.DialogWrapper
import com.intellij.openapi.vfs.LocalFileSystem
import com.intellij.testFramework.LightVirtualFile
import com.intellij.testFramework.PlatformTestUtil
import com.intellij.testFramework.fixtures.BasePlatformTestCase
import com.intellij.ui.UiInterceptors
import io.github.aminmh.developerassistant.settings.AlertSettings
import io.github.aminmh.developerassistant.settings.ProjectChoice
import io.github.aminmh.developerassistant.settings.TokenStore
import io.github.aminmh.developerassistant.ui.AffectedCallInspection
import io.github.aminmh.developerassistant.ui.GenerateDialog
import io.github.aminmh.developerassistant.ui.ReviewDialog
import io.github.aminmh.developerassistant.ui.onDisk
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.GlobalScope
import kotlinx.coroutines.async
import java.nio.file.Files
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.io.path.createDirectories
import kotlin.io.path.writeText

private const val SERVED = """{"sources":[{"source_id":"cs_1","kind":"repo_path","name":"Pets API","project_id":"web","config":{"path":"openapi.yaml"}},
    {"source_id":"cs_2","kind":"repo_path","name":"Outside","project_id":"web","config":{"path":"../other.yaml"}}]}"""
private const val BREAKS = """{"draft_hash":"h1","unchanged":false,"max_severity":"breaking","summary":{"breaking":1,"risky":0,"safe":0},
    "items":[{"severity":"breaking","code":"x","operation":"GET /pets","pointer":"","message":"tag was removed."}],
    "consumers":[{"project_id":"shop","call_count":1,"calls":[{"file":"a.ts","line":2,"symbol":"load","request":"GET /pets","operation":"GET /pets"}]}]}"""
private const val YAML = "openapi: 3.0.0\npaths:\n  /pets:\n    get:\n      summary: list\n"

/** The parts that generate, propose and check: nothing is shared or written before the developer says so. */
class ContractToolsTest : BasePlatformTestCase() {
    private lateinit var server: FakeServer
    private val told = CopyOnWriteArrayList<Notification>()
    private val alerts get() = project.service<AlertsService>()

    override fun setUp() {
        super.setUp()
        server = FakeServer()
        AlertSettings.get().serverUrl = server.address
        TokenStore.save("ide_${"0".repeat(24)}.${"a".repeat(43)}")
        project.service<ProjectChoice>().ids = listOf("web")
        project.messageBus.connect(testRootDisposable).subscribe(Notifications.TOPIC, object : Notifications {
            override fun notify(notification: Notification) { if (notification.groupId.startsWith("Developer Assistant")) told += notification }
        })
        myFixture.enableInspections(AffectedCallInspection())
    }

    override fun tearDown() {
        try {
            TokenStore.save(null)
            alerts.restart()
            until("signed out") { alerts.view.value.phase == Phase.SIGNED_OUT }
            AlertSettings.get().loadState(AlertSettings.Values())
            project.service<ProjectChoice>().loadState(ProjectChoice.Values())
            server.close()
        } catch (error: Throwable) { addSuppressedException(error) } finally { super.tearDown() }
    }

    private fun until(what: String, condition: () -> Boolean) =
        PlatformTestUtil.waitWithEventsDispatching({ "$what, told ${told.map { it.content }}, asked ${server.asked}" }, condition, 8)

    private fun connect() {
        alerts.restart()
        until("connected") { alerts.view.value.phase == Phase.READY && server.asked.any { "/contracts " in it } }
    }

    private fun posts(end: String) = server.posted.filter { it.first.endsWith(end) }

    private fun <T : DialogWrapper> answer(type: Class<T>, code: Int, look: (T) -> Unit = {}) =
        UiInterceptors.register(object : UiInterceptors.UiInterceptor<T>(type) {
            override fun doIntercept(component: T) { look(component); component.close(code) }
        })

    private fun Notification.press(label: String) = Notification.fire(this, actions.single { it.templateText == label }, null)

    private fun event(kind: String, more: String = "") = """{"seq":1,"event_id":"ce_1","source_id":"cs_1","consumer_project_id":"web","kind":"$kind","to_version_id":"cv_2",
        "max_severity":"breaking","summary":{"breaking":1,"risky":0,"safe":0},"created_at":"2026-12-25T10:00:00Z","headline":[]$more}"""

    private fun arrive(kind: String, more: String = "") {
        server.events += event(kind, more)
        connect()
        until("the event") { alerts.event("ce_1") != null }
    }

    private fun text(path: String) = myFixture.findFileInTempDir(path)?.let { FileDocumentManager.getInstance().getDocument(it)?.text }

    fun `test saving a contract checks it, and only the developer shares it`() {
        val file = myFixture.addFileToProject("openapi.yaml", YAML).virtualFile
        myFixture.configureFromExistingVirtualFile(file)
        server.answers["/contracts"] = SERVED
        server.answers["/drafts/preview"] = BREAKS
        server.answers["/drafts"] = "{}"
        connect()
        until("served") { project.service<DraftCheck>().serves(file) }
        fun save(text: String) {
            WriteCommandAction.runWriteCommandAction(project) { myFixture.editor.document.setText(text) }
            FileDocumentManager.getInstance().saveAllDocuments()
        }
        save("$YAML# draft\n")
        until("told") { told.isNotEmpty() }
        assertEquals("Your uncommitted change to Pets API affects 1 call in shop.", told.single().content)
        assertTrue(posts("/drafts/preview").single().second.contains("# draft"))
        val mark = myFixture.doHighlighting().single { it.description.orEmpty().startsWith("Uncommitted change to GET /pets") }
        assertEquals(HighlightSeverity.WARNING, mark.severity)
        assertEquals(3, myFixture.editor.document.getLineNumber(mark.startOffset))
        assertEmpty(posts("/drafts"))

        save("$YAML# draft again\n")
        until("checked again") { posts("/drafts/preview").size == 2 }
        until("the second text") { project.service<DraftCheck>().draftOf(file)!!.content.contains("again") }
        assertEquals("the same finding is not announced twice", 1, told.size)

        told.single().press("Warn consumers")
        until("shared") { posts("/drafts").size == 1 && told.size == 2 }
        assertTrue(posts("/drafts").single().second.contains("# draft again"))

        server.answers["/drafts/preview"] = """{"draft_hash":"h0","unchanged":true}"""
        save(YAML)
        until("no mark") { project.service<DraftCheck>().draftOf(file) == null }
        assertEmpty(myFixture.doHighlighting().filter { it.description.orEmpty().startsWith("Uncommitted") })

        AlertSettings.get().state.checkDrafts = false
        val before = posts("/drafts/preview").size
        save("$YAML# off\n")
        PlatformTestUtil.waitWithEventsDispatching("a while", System.currentTimeMillis().let { start -> { System.currentTimeMillis() - start > 1800 } }, 5)
        assertEquals(before, posts("/drafts/preview").size)
    }

    fun `test generated code is written only after the differences were confirmed`() {
        myFixture.addFileToProject("src/api/generated/pet.ts", "old\n")
        server.answers["/generate"] = """{"files":[{"path":"pet.ts","content":"new\n"},{"path":"models/tag.ts","content":"tag\n"}],"notes":["A <b>note</b>"]}"""
        arrive("contract")
        val code = project.service<ClientCode>()
        var seen = emptyList<Pair<String, String?>>()
        answer(GenerateDialog::class.java, DialogWrapper.OK_EXIT_CODE) { it.kind = "vue" }
        answer(ReviewDialog::class.java, DialogWrapper.CANCEL_EXIT_CODE) { dialog -> seen = dialog.changes.map { it.path to it.before } }
        code.regenerate("ce_1")
        until("shown") { seen.isNotEmpty() }
        assertEquals(listOf("pet.ts" to "old\n", "models/tag.ts" to null), seen)
        assertTrue(posts("/generate").single().second.contains("\"vue\""))
        assertEquals("old\n", text("src/api/generated/pet.ts"))
        assertNull(text("src/api/generated/models/tag.ts"))

        answer(GenerateDialog::class.java, DialogWrapper.OK_EXIT_CODE)
        answer(ReviewDialog::class.java, DialogWrapper.OK_EXIT_CODE)
        code.regenerate("ce_1")
        until("written") { text("src/api/generated/pet.ts") == "new\n" && told.any { it.content.startsWith("Review the generated files") } }
        assertEquals("tag\n", text("src/api/generated/models/tag.ts"))
        assertTrue(text("src/api/generated/.developer-assistant.json")!!.contains("\"version_id\": \"cv_2\""))
    }

    fun `test a generated file outside the folder stops everything`() {
        server.answers["/generate"] = """{"files":[{"path":"ok.ts","content":"x"},{"path":"../../evil.ts","content":"x"}]}"""
        arrive("contract")
        answer(GenerateDialog::class.java, DialogWrapper.OK_EXIT_CODE)
        project.service<ClientCode>().regenerate("ce_1")
        until("refused") { told.any { "outside the folder" in it.content } }
        assertNull(text("src/api/generated/ok.ts"))
    }

    @OptIn(kotlinx.coroutines.DelicateCoroutinesApi::class, kotlinx.coroutines.ExperimentalCoroutinesApi::class)
    fun `test a folder that something else made is seen as it is on disk`() {
        val folder = Files.createTempDirectory("dia")
        try {
            val root = LocalFileSystem.getInstance().refreshAndFindFileByNioFile(folder)!!
            root.children
            folder.resolve("src/api").createDirectories().resolve("pet.ts").writeText("old")
            assertNull("the IDE does not know it yet", root.findFileByRelativePath("src/api/pet.ts"))
            val found = GlobalScope.async(Dispatchers.Default) { root.onDisk("src/api/pet.ts") to root.onDisk("src/api/no.ts") }
            until("looked") { found.isCompleted }
            assertEquals("pet.ts" to null, found.getCompleted().let { it.first?.name to it.second })
        } finally { folder.toFile().deleteRecursively() }
    }

    fun `test an outdated client is mentioned once, also after a new connection`() {
        myFixture.addFileToProject("src/api/generated/.developer-assistant.json", """{"source_id":"cs_9","version_id":"cv_1","target":"react","generated_at":"x"}""")
        server.answers["/contracts"] = """{"attachments":[{"source_id":"cs_9","role":"consumer","resolved_version":{"version_id":"cv_2"}}]}"""
        connect()
        until("told") { told.isNotEmpty() }
        assertEquals("The generated API client in src/api/generated is from an older contract version.", told.single().content)
        val before = server.asked.count { "/contracts " in it }
        alerts.restart()
        until("read again") { server.asked.count { "/contracts " in it } > before && alerts.view.value.phase == Phase.READY }
        PlatformTestUtil.dispatchAllEventsInIdeEventQueue()
        assertEquals(1, told.size)
    }

    fun `test a proposed contract update opens as a text of its own`() {
        myFixture.addFileToProject("openapi.yaml", YAML)
        server.answers["/contracts"] = SERVED
        server.answers["/contract-patch"] = """{"event_id":"ce_1","operations":["GET /pets"],"patch_yaml":"paths:\n  /pets: {}","explanation":"One\npaths: evil","note":"Review it."}"""
        arrive("code", ""","recipient_role":"provider"""")
        project.service<ClientCode>().proposeUpdate("ce_1")
        until("opened") { FileEditorManager.getInstance(project).selectedFiles.any { it is LightVirtualFile } }
        val opened = FileEditorManager.getInstance(project).selectedFiles.single { it is LightVirtualFile }
        assertEquals("# Proposed contract update for GET /pets\n# One\n# paths: evil\n# Review it.\n\npaths:\n  /pets: {}\n", FileDocumentManager.getInstance().getDocument(opened)!!.text)
        assertEquals(YAML, text("openapi.yaml"))
    }
}

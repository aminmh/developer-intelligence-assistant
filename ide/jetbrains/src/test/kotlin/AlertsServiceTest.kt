package io.github.aminmh.developerassistant

import com.intellij.ide.trustedProjects.TrustedProjects
import com.intellij.lang.annotation.HighlightSeverity
import com.intellij.notification.Notification
import com.intellij.notification.Notifications
import com.intellij.openapi.components.service
import com.intellij.openapi.fileEditor.FileEditorManager
import com.intellij.testFramework.PlatformTestUtil
import com.intellij.testFramework.fixtures.BasePlatformTestCase
import com.intellij.util.net.ProxyConfiguration
import com.intellij.util.net.ProxySettings
import io.github.aminmh.developerassistant.core.Severity
import io.github.aminmh.developerassistant.settings.AlertSettings
import io.github.aminmh.developerassistant.settings.DEFAULT_SERVER
import io.github.aminmh.developerassistant.settings.ProjectChoice
import io.github.aminmh.developerassistant.settings.TokenStore
import io.github.aminmh.developerassistant.ui.AffectedCallInspection
import io.github.aminmh.developerassistant.ui.ChangesPanel
import io.github.aminmh.developerassistant.ui.Place
import io.github.aminmh.developerassistant.ui.rowOf
import io.github.aminmh.developerassistant.ui.rowsOf
import io.github.aminmh.developerassistant.ui.statusOf
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.GlobalScope
import kotlinx.coroutines.async
import java.nio.file.Files
import java.nio.file.Path
import java.util.concurrent.CopyOnWriteArrayList
import javax.swing.tree.DefaultMutableTreeNode
import kotlin.io.path.createDirectories
import kotlin.io.path.writeText

private val TOKEN = "ide_${"0".repeat(24)}.${"a".repeat(43)}"

class AlertsServiceTest : BasePlatformTestCase() {
    private lateinit var server: FakeServer
    private val told = CopyOnWriteArrayList<Notification>()
    private val alerts get() = project.service<AlertsService>()
    private val view get() = alerts.view.value

    override fun setUp() {
        super.setUp()
        server = FakeServer()
        AlertSettings.get().serverUrl = server.address
        TokenStore.save(TOKEN)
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
            until("signed out") { view.phase == Phase.SIGNED_OUT }
            AlertSettings.get().loadState(AlertSettings.Values())
            project.service<ProjectChoice>().ids = emptyList()
            server.close()
        } catch (error: Throwable) { addSuppressedException(error) } finally { super.tearDown() }
    }

    private fun until(what: String, condition: () -> Boolean) = PlatformTestUtil.waitWithEventsDispatching({ "$what, got $view, told ${told.map { it.content }}" }, condition, 5)

    private fun event(seq: Int, id: String = "ce_$seq", more: String = "") = """{"seq":$seq,"event_id":"$id","source_id":"cs_1","consumer_project_id":"web",
        "kind":"contract","to_version_id":"cv_2","max_severity":"breaking","summary":{"breaking":1,"risky":0,"safe":0},"created_at":"2026-12-25T10:00:00Z",
        "headline":[{"severity":"breaking","code":"x","operation":"GET /pets","pointer":"","message":"tag was removed."}]$more}"""

    private fun detail(event: String, line: Int = 1) = """{"event":$event,"contract":{"source_id":"cs_1","name":"Pets API"},"notes":[],"entries":[{"operation":"GET /pets",
        "severity":"breaking","items":[{"severity":"breaking","code":"x","operation":"GET /pets","pointer":"","message":"tag was removed."}],
        "calls":[{"file":"src/pets.ts","line":$line,"symbol":"load","request":"GET /pets"},{"file":"src/gone.ts","line":3,"symbol":"old","request":"GET /pets"}]}]}"""

    private fun connect() {
        alerts.restart()
        until("connected") { view.phase == Phase.READY && server.connected && view.status?.tooltip?.contains("Live") == true }
    }

    private fun marks() = myFixture.doHighlighting().filter { it.description.orEmpty().contains("GET /pets") }

    fun `test a suggested next task is told once, also after a restart`() {
        server.answers["/next-tasks"] = """{"tasks":[{"project_id":"web","next_id":"nxt_1","issue_key":"SHOP-12","title":"Add <the> cart page","reason":"","merge":null}]}"""
        connect()
        until("the next task") { told.size == 1 }
        assertEquals("Your next task could be SHOP-12: Add &lt;the&gt; cart page.", told[0].content)
        assertEquals(listOf("Open in DIA"), told[0].actions.map { it.templatePresentation.text })
        val asked = server.asked.count { "/next-tasks" in it }
        connect()
        until("a new start asks again") { server.asked.count { "/next-tasks" in it } > asked }
        PlatformTestUtil.dispatchAllEventsInIdeEventQueue()
        assertEquals(1, told.size)
    }

    fun `test a change is announced once, marked, opened and acknowledged`() {
        val file = myFixture.addFileToProject("src/pets.ts", "// moved\n\nexport const load = () => fetch('/pets');\n")
        myFixture.configureFromExistingVirtualFile(file.virtualFile)
        server.events += event(1, more = ""","acknowledged":true""")
        connect()
        until("the history") { view.events.map { it.eventId } == listOf("ce_1") }
        assertEmpty(told)
        assertEquals(0, view.waiting)

        server.details["ce_2"] = detail(event(2))
        server.push(event(2))
        until("the details") { view.details.containsKey("ce_2") }
        until("the notification") { told.isNotEmpty() }
        assertEquals(1, told.size)
        assertEquals("Developer Assistant: breaking changes", told.single().groupId)
        assertEquals("API 1 change", statusOf(view).text)
        assertEquals(Severity.BREAKING, statusOf(view).level)
        val mark = marks().single()
        assertEquals(HighlightSeverity.ERROR, mark.severity)
        assertEquals(2, myFixture.editor.document.getLineNumber(mark.startOffset))
        myFixture.editor.caretModel.moveToOffset(mark.startOffset)
        assertContainsElements(myFixture.availableIntentions.map { it.text }, "Show what changed", "Acknowledge this API change")

        server.push(event(2))
        server.push(event(3, id = "ce_2"))                          // the same event again, then a newer copy of it
        until("the newer copy") { view.events.first().seq == 3L }
        assertEquals(1, told.size)

        server.details["ce_2"] = detail(event(3, id = "ce_2"))
        server.ackStatus = 503
        alerts.acknowledge("ce_2")
        until("the reason") { told.size == 2 }
        assertEquals("The change could not be acknowledged: The database is &lt;b&gt;busy&lt;/b&gt;.", told.last().content)
        assertEquals(1, view.waiting)

        server.ackStatus = 200
        alerts.acknowledge("ce_2")
        until("acknowledged") { view.waiting == 0 && marks().isEmpty() }
        assertTrue(told.first().isExpired)
        assertEquals("API OK", statusOf(view).text)
    }

    fun `test a change that the review withdraws leaves no trace`() {
        myFixture.configureFromExistingVirtualFile(myFixture.addFileToProject("src/pets.ts", "fetch('/pets');\n").virtualFile)
        connect()
        val pending = event(5, id = "ce_5", more = ""","review":"pending"""").replace("\"contract\"", "\"code\"").replace("\"max_severity\":\"breaking\"", "\"max_severity\":\"risky\"")
        server.details["ce_5"] = detail(pending)
        server.push(pending)
        until("a weak mark") { marks().singleOrNull()?.severity == HighlightSeverity.WEAK_WARNING }
        assertEquals(0, view.waiting)
        server.push(pending.replace("\"seq\":5", "\"seq\":6").replace("\"pending\"", "\"cleared\""))
        until("withdrawn") { view.events.isEmpty() && marks().isEmpty() }
        assertEmpty(told)
    }

    fun `test the settings decide what is announced`() {
        AlertSettings.get().state.notifyOn = Severity.BREAKING
        AlertSettings.get().state.notifyDrafts = false
        connect()
        server.push(event(1).replace("\"max_severity\":\"breaking\"", "\"max_severity\":\"risky\""))
        server.push(event(2).replace("\"contract\"", "\"draft\""))
        server.push(event(3, more = ""","lane":"feature/x""""))
        server.push(event(4))
        until("all listed, the last one announced") { view.events.size == 4 && told.isNotEmpty() }
        assertEquals(1, told.size)
    }

    fun `test a refused token stops, and one that the password store lost is asked for again`() {
        server.meStatus = 401
        alerts.restart()
        until("refused") { view.phase == Phase.TOKEN_REJECTED }
        val asked = server.asked.size
        PlatformTestUtil.waitWithEventsDispatching("a while", { false.also { Thread.sleep(5) } || server.asked.size > asked || waited(300) }, 5)
        assertEquals(asked, server.asked.size)
        TokenStore.save(null)
        AlertSettings.get().state.signedIn = true
        alerts.restart()
        until("the reason") { view.phase == Phase.SIGNED_OUT && view.message == "The IDE's password store did not keep your token." }
    }

    private var waitingSince = 0L
    private fun waited(ms: Long): Boolean {
        if (waitingSince == 0L) waitingSince = System.currentTimeMillis()
        return System.currentTimeMillis() - waitingSince > ms
    }

    fun `test a server that is down is reported and tried again`() {
        AlertSettings.get().serverUrl = "http://127.0.0.1:1"
        alerts.restart()
        until("unreachable") { view.phase == Phase.UNREACHABLE && view.message != null }
        AlertSettings.get().serverUrl = server.address
        connect()
    }

    fun `test the project comes from the Git remote, a teammate token, or the user`() {
        project.service<ProjectChoice>().ids = emptyList()
        alerts.restart()
        until("no project") { view.phase == Phase.NO_PROJECT }
        server.mine = """["shop"]"""
        alerts.restart()
        until("the token's project") { view.phase == Phase.READY && alerts.projects == listOf("shop") }
        server.mine = "null"
        val base = Path.of(project.basePath!!).createDirectories()
        val git = base.resolve(".git").createDirectories()
        try {
            git.resolve("HEAD").writeText("ref: refs/heads/main\n")
            git.resolve("config").writeText("[remote \"origin\"]\n\turl = https://me:pw@git.example/shop/web.git\n")
            server.matches["https://git.example/shop/web.git"] = "matched"
            alerts.restart()
            until("the remote's project") { view.phase == Phase.READY && alerts.projects == listOf("matched") }
            assertTrue(server.asked.none { "pw" in it })
        } finally { git.toFile().deleteRecursively() }
    }

    fun `test requests go through the proxy of the IDE's settings`() {
        val settings = ProxySettings.getInstance()
        val before = settings.getProxyConfiguration()
        settings.setProxyConfiguration(ProxyConfiguration.proxy(ProxyConfiguration.ProxyProtocol.HTTP, "127.0.0.1", server.address.substringAfterLast(':').toInt(), ""))
        AlertSettings.get().serverUrl = "http://dia.invalid"          // exists only behind the proxy
        try { connect() } finally { settings.setProxyConfiguration(before) }
        assertTrue(server.asked.first(), server.asked.any { "dia.invalid" in it })
    }

    fun `test an untrusted project sends nothing`() {
        TrustedProjects.setProjectTrusted(project, false)
        try {
            alerts.restart()
            until("untrusted") { view.phase == Phase.UNTRUSTED }
            assertEmpty(server.asked)
        } finally { TrustedProjects.setProjectTrusted(project, true) }
        until("connected without being asked") { view.phase == Phase.READY }
    }

    @OptIn(kotlinx.coroutines.DelicateCoroutinesApi::class, kotlinx.coroutines.ExperimentalCoroutinesApi::class)
    fun `test the tool window lists, explains and opens`() {
        val file = myFixture.addFileToProject("src/pets.ts", "\n\nexport const load = () => fetch('/pets');\n")
        val hostile = event(2, more = ""","origin":{"author":"Mallory","subject":"<a href='http://bad.example'>open</a>"}""")
        server.events += listOf(event(1, more = ""","acknowledged":true"""), hostile)
        server.details["ce_2"] = detail(hostile)
        var count = -1
        val panel = ChangesPanel(project) { count = it }
        com.intellij.openapi.util.Disposer.register(testRootDisposable, panel)
        connect()
        until("the rows") { count == 1 && view.details.containsKey("ce_2") }
        val top = rowsOf(view).children().toList().map { rowOf(it)!! }
        assertEquals(listOf("Pets API changed", "Seen"), top.map { it.text })
        assertEquals("1", top.last().description)

        alerts.showChange("ce_2")
        until("the page") { panel.page.text.contains("bad.example") }
        assertFalse(panel.page.text, panel.page.text.contains("<a href"))
        assertEquals("ce_2", panel.selected()?.key)
        assertTrue("rows are visible", panel.tree.rowCount >= 6)
        val rows = (panel.tree.model.root as DefaultMutableTreeNode).preorderEnumeration().toList().mapNotNull { rowOf(it)?.text }
        assertContainsElements(rows, "GET /pets", "src/pets.ts:1", "src/gone.ts:3")

        val opened = GlobalScope.async(Dispatchers.Default) { panel.open(Place("web", "src/pets.ts", 1, "GET /pets")) to panel.open(Place("web", "src/gone.ts", 3, "GET /pets")) }
        until("opened") { opened.isCompleted }
        assertEquals(true to false, opened.getCompleted())
        val editor = FileEditorManager.getInstance(project).selectedTextEditor!!
        assertEquals(file.virtualFile, editor.virtualFile)
        assertEquals(2, editor.caretModel.logicalPosition.line)
        assertEquals("src/gone.ts is not in this IDE project.", told.last().content)

        alerts.acknowledge("ce_2")
        until("all seen") { count == 0 }
        assertEquals("only the closed group is left", 1, panel.tree.rowCount)
        assertNull(panel.selected())
    }
}

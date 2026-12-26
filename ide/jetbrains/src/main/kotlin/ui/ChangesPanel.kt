package io.github.aminmh.developerassistant.ui

import com.intellij.openapi.Disposable
import com.intellij.openapi.actionSystem.ActionManager
import com.intellij.openapi.actionSystem.ActionUpdateThread
import com.intellij.openapi.actionSystem.AnActionEvent
import com.intellij.openapi.actionSystem.DefaultActionGroup
import com.intellij.openapi.application.EDT
import com.intellij.openapi.application.readAction
import com.intellij.openapi.components.service
import com.intellij.openapi.fileEditor.FileDocumentManager
import com.intellij.openapi.fileEditor.OpenFileDescriptor
import com.intellij.openapi.project.DumbAware
import com.intellij.openapi.project.DumbAwareAction
import com.intellij.openapi.project.Project
import com.intellij.openapi.ui.SimpleToolWindowPanel
import com.intellij.openapi.wm.ToolWindow
import com.intellij.openapi.wm.ToolWindowFactory
import com.intellij.ui.DoubleClickListener
import com.intellij.ui.OnePixelSplitter
import com.intellij.ui.PopupHandler
import com.intellij.ui.ScrollPaneFactory
import com.intellij.ui.SimpleTextAttributes
import com.intellij.ui.TreeUIHelper
import com.intellij.ui.content.ContentFactory
import com.intellij.ui.treeStructure.Tree
import com.intellij.util.ui.HTMLEditorKitBuilder
import com.intellij.util.ui.JBUI
import com.intellij.util.ui.tree.TreeUtil
import io.github.aminmh.developerassistant.AlertsService
import io.github.aminmh.developerassistant.AlertsView
import io.github.aminmh.developerassistant.ClientCode
import io.github.aminmh.developerassistant.Phase
import io.github.aminmh.developerassistant.core.anchorRequest
import io.github.aminmh.developerassistant.core.changePage
import io.github.aminmh.developerassistant.core.commandsFor
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.filterNotNull
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.awt.event.KeyAdapter
import java.awt.event.KeyEvent
import java.awt.event.MouseEvent
import javax.swing.JEditorPane
import javax.swing.event.TreeExpansionEvent
import javax.swing.event.TreeExpansionListener
import javax.swing.tree.DefaultMutableTreeNode
import javax.swing.tree.DefaultTreeModel
import javax.swing.tree.TreePath
import javax.swing.tree.TreeSelectionModel

class ChangesToolWindow : ToolWindowFactory, DumbAware {
    override fun createToolWindowContent(project: Project, toolWindow: ToolWindow) {
        val panel = ChangesPanel(project) { waiting -> toolWindow.setTitle(if (waiting == 0) "" else "$waiting new") }
        val content = ContentFactory.getInstance().createContent(panel, null, false)
        content.setDisposer(panel)
        content.preferredFocusableComponent = panel.tree
        toolWindow.contentManager.addContent(content)
    }
}

/** The list of changes with the details of the selected one beside it. */
class ChangesPanel(private val project: Project, private val onCount: (Int) -> Unit) : SimpleToolWindowPanel(false, true), Disposable {
    private val alerts = project.service<AlertsService>()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.EDT)
    private var view = AlertsView()
    private var building = false
    private val model = DefaultTreeModel(DefaultMutableTreeNode())
    val tree = Tree(model)
    val page = JEditorPane().apply {
        editorKit = HTMLEditorKitBuilder().withWordWrapViewFactory().build()
        isEditable = false
        border = JBUI.Borders.empty(4, 12)
    }

    init {
        tree.isRootVisible = false
        tree.showsRootHandles = true
        tree.selectionModel.selectionMode = TreeSelectionModel.SINGLE_TREE_SELECTION
        tree.cellRenderer = RowRenderer()
        TreeUIHelper.getInstance().installTreeSpeedSearch(tree, { path -> rowOf(path.lastPathComponent)?.text.orEmpty() }, true)
        tree.addTreeSelectionListener { if (!building) showPage(scrollToTop = true) }
        tree.addTreeExpansionListener(object : TreeExpansionListener {
            override fun treeExpanded(event: TreeExpansionEvent) {
                val node = event.path.lastPathComponent as DefaultMutableTreeNode
                val row = rowOf(node) ?: return
                if (building || row.key != row.event?.eventId) return
                alerts.loadDetails(row.event.eventId)
                // The affected calls are what the reader looks for, so its operations open with a change.
                for (operation in node.children()) tree.expandPath(event.path.pathByAddingChild(operation))
            }
            override fun treeCollapsed(event: TreeExpansionEvent) = Unit
        })
        object : DoubleClickListener() {
            override fun onDoubleClick(event: MouseEvent) = tree.getPathForLocation(event.x, event.y) != null && openSelected()
        }.installOn(tree)
        tree.addKeyListener(object : KeyAdapter() {
            override fun keyPressed(event: KeyEvent) { if (event.keyCode == KeyEvent.VK_ENTER && openSelected()) event.consume() }
        })
        PopupHandler.installPopupMenu(tree, DefaultActionGroup(
            ForEvent("Acknowledge", "acknowledge") { alerts.acknowledge(it) },
            ForEvent("Regenerate API Client…", "regenerateClient") { project.service<ClientCode>().regenerate(it) },
            ForEvent("Propose Contract Update", "proposeContractPatch") { project.service<ClientCode>().proposeUpdate(it) },
        ), "DeveloperAssistantChanges")

        val splitter = OnePixelSplitter(false, "DeveloperAssistant.changes", 0.5f)
        splitter.firstComponent = ScrollPaneFactory.createScrollPane(tree, true)
        splitter.secondComponent = ScrollPaneFactory.createScrollPane(page, true)
        setContent(splitter)
        val actions = ActionManager.getInstance()
        toolbar = actions.createActionToolbar("DeveloperAssistantChanges", actions.getAction("DeveloperAssistant.ToolWindow") as DefaultActionGroup, false)
            .also { it.targetComponent = this }.component

        scope.launch { alerts.view.collect(::show) }
        scope.launch { alerts.shown.filterNotNull().collect { select(it.eventId) } }
    }

    override fun dispose() = scope.cancel()

    // ── list ────────────────────────────────────────────────────────────────

    /** Build the rows again, keeping open and selected what was. */
    fun show(next: AlertsView) {
        view = next
        building = true
        try {
            val open = TreeUtil.collectExpandedPaths(tree).mapNotNull { rowOf(it.lastPathComponent)?.key }.toSet()
            val known = nodes().mapNotNull { rowOf(it)?.key }.toSet()
            val selected = selected()?.key
            model.setRoot(rowsOf(next))
            tree.expandPath(TreePath(model.root))
            for (node in nodes()) {
                val row = rowOf(node) ?: continue
                val parent = node.parent as DefaultMutableTreeNode
                // Only below what is open: an acknowledged change moves to "Seen", and must not open that group.
                if (parent !== model.root && !tree.isExpanded(TreePath(parent.path))) continue
                // An operation shows its calls at once, the first time it is listed.
                val firstTime = row.key !in known && row.event != null && row.key != row.event.eventId
                if (!node.isLeaf && (row.key in open || firstTime)) tree.expandPath(TreePath(node.path))
                if (row.key == selected) tree.selectionPath = TreePath(node.path)
            }
            explain(next)
        } finally { building = false }
        showPage(scrollToTop = false)
        onCount(next.waiting)
    }

    private fun nodes(): List<DefaultMutableTreeNode> =
        (model.root as DefaultMutableTreeNode).preorderEnumeration().toList().filterIsInstance<DefaultMutableTreeNode>()

    fun selected(): Row? = rowOf(tree.selectionPath?.lastPathComponent)

    fun select(eventId: String) {
        val node = nodes().firstOrNull { rowOf(it)?.key == eventId } ?: return
        TreeUtil.selectNode(tree, node)
        tree.expandPath(TreePath(node.path))
    }

    /** What the empty list says, with the way to go on. */
    private fun explain(view: AlertsView) {
        val text = tree.emptyText.clear()
        fun link(label: String, action: () -> Unit) = text.appendLine(label, SimpleTextAttributes.LINK_PLAIN_ATTRIBUTES) { action() }
        fun lines(vararg lines: String) { lines.forEach { text.appendLine(it) } }
        when (view.phase) {
            Phase.STARTING -> lines("Connecting to Developer Assistant…")
            Phase.UNTRUSTED -> lines("This project is open in safe mode.", "Trust it to get API change alerts.")
            Phase.SIGNED_OUT -> {
                if (view.message == null) lines("Get warned here when the back end changes", "an API that your code uses.")
                else lines(view.message, "Check Settings → Appearance & Behavior →", "System Settings → Passwords, then sign in again.")
                link("Sign in…") { Commands.signIn(project) }
            }
            Phase.TOKEN_REJECTED -> {
                lines("Your IDE token is invalid, expired or revoked.")
                link("Sign in again…") { Commands.signIn(project) }
            }
            Phase.UNREACHABLE -> {
                lines("Developer Assistant can't be reached.", view.message.orEmpty(), "Trying again automatically.")
                link("Try now") { alerts.restart() }
                link("Check the server address") { Commands.openSettings(project) }
            }
            Phase.NO_PROJECT -> {
                lines("No Developer Assistant project belongs", "to this project's Git remotes.")
                link("Enter project IDs…") { Commands.chooseProjects(project) }
            }
            Phase.READY -> lines("No API changes yet.", "You will be notified when the back end", "changes an API that this project uses.")
        }
    }

    // ── details ─────────────────────────────────────────────────────────────

    private fun showPage(scrollToTop: Boolean) {
        val id = selected()?.event?.eventId
        val event = view.events.firstOrNull { it.eventId == id }
        val text = if (event == null) "" else {
            val failure = view.failures[event.eventId]
            changePage(event, view.details[event.eventId], view.freshness[event.eventId], failure, loading = failure == null)
        }
        if (page.getClientProperty(PAGE) == text) return
        page.putClientProperty(PAGE, text)
        page.text = text
        if (scrollToTop) page.caretPosition = 0
        if (event != null && scrollToTop) alerts.loadDetails(event.eventId)
    }

    // ── actions ─────────────────────────────────────────────────────────────

    /** Opens the selected call. False when the row has nothing to open, so the tree opens or closes it instead. */
    private fun openSelected(): Boolean {
        val row = selected() ?: return false
        if (row.retry) { alerts.restart(); return true }
        val place = row.place ?: return false
        scope.launch { open(place) }
        return true
    }

    suspend fun open(place: Place): Boolean {
        val target = withContext(Dispatchers.Default) {
            val file = AffectedLines.find(project, alerts.rootsOf(place.projectId), place.file)
            if (file == null) null else readAction {
                val anchor = place.request?.let { request -> FileDocumentManager.getInstance().getDocument(file)?.text?.let { anchorRequest(it, place.line, request) } }
                OpenFileDescriptor(project, file, anchor?.line ?: ((place.line ?: 1) - 1).coerceAtLeast(0), anchor?.startColumn ?: 0)
            }
        }
        withContext(Dispatchers.EDT) { if (target == null) alerts.tell("${place.file} is not in this IDE project.") else target.navigate(true) }
        return target != null
    }

    /** A menu entry for the selected change, shown only when `command` works for it. */
    private inner class ForEvent(text: String, private val command: String, private val action: (String) -> Unit) : DumbAwareAction(text) {
        override fun getActionUpdateThread() = ActionUpdateThread.EDT
        override fun update(event: AnActionEvent) { event.presentation.isEnabledAndVisible = selected()?.event?.let { command in commandsFor(it) } == true }
        override fun actionPerformed(event: AnActionEvent) { selected()?.event?.let { action(it.eventId) } }
    }

    private companion object {
        const val PAGE = "DeveloperAssistant.page"
    }
}

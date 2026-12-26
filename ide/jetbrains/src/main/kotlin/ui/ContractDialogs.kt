package io.github.aminmh.developerassistant.ui

import com.intellij.diff.DiffContentFactory
import com.intellij.diff.DiffManager
import com.intellij.diff.requests.SimpleDiffRequest
import com.intellij.openapi.fileTypes.FileTypeManager
import com.intellij.openapi.project.Project
import com.intellij.openapi.ui.DialogWrapper
import com.intellij.openapi.ui.ValidationInfo
import com.intellij.ui.CollectionListModel
import com.intellij.ui.OnePixelSplitter
import com.intellij.ui.ScrollPaneFactory
import com.intellij.ui.components.JBList
import com.intellij.ui.components.JBTextField
import com.intellij.ui.dsl.builder.Align
import com.intellij.ui.dsl.builder.AlignX
import com.intellij.ui.dsl.builder.panel
import com.intellij.ui.dsl.listCellRenderer.textListCellRenderer
import com.intellij.util.ui.HTMLEditorKitBuilder
import com.intellij.util.ui.JBUI
import io.github.aminmh.developerassistant.DraftCheck
import io.github.aminmh.developerassistant.core.CLIENT_KINDS
import io.github.aminmh.developerassistant.core.draftPage
import io.github.aminmh.developerassistant.core.escape
import io.github.aminmh.developerassistant.core.staysInside
import javax.swing.DefaultComboBoxModel
import javax.swing.JComponent
import javax.swing.JEditorPane

/** Show a dialog and wait for the answer. Like `showAndGet`, which refuses to run in tests without a screen. */
fun DialogWrapper.confirmed(): Boolean { show(); return isOK }

/** What a contract draft would break. OK warns the consumers. */
class DraftDialog(project: Project, private val draft: DraftCheck.Draft) : DialogWrapper(project) {
    init {
        title = "Uncommitted Contract Change"
        setOKButtonText("Warn Consumers")
        setCancelButtonText("Close")
        init()
    }

    override fun createCenterPanel(): JComponent {
        val page = JEditorPane().apply {
            editorKit = HTMLEditorKitBuilder().withWordWrapViewFactory().build()
            isEditable = false
            text = draftPage(draft.preview, draft.name)
            caretPosition = 0
        }
        return ScrollPaneFactory.createScrollPane(page, true).apply { preferredSize = JBUI.size(640, 420) }
    }
}

/** Which client code to generate, and where. */
class GenerateDialog(project: Project, kind: String, folder: String) : DialogWrapper(project) {
    private val kinds = DefaultComboBoxModel(CLIENT_KINDS.toTypedArray()).apply { selectedItem = kind }
    private val pathField = JBTextField(folder)
    var kind: String
        get() = kinds.selectedItem as String
        set(value) { kinds.selectedItem = value }
    var folder: String
        get() = pathField.text.trim().trim('/')
        set(value) { pathField.text = value }

    init {
        title = "Generate API Client"
        setOKButtonText("Show Changes")
        init()
    }

    override fun createCenterPanel(): JComponent = panel {
        row("Generate:") { comboBox(kinds, textListCellRenderer { it?.let(::kindName) }) }
        row("Folder in this project:") { cell(pathField).align(AlignX.FILL).comment("Nothing is written before you have seen the changes.") }
    }

    private fun kindName(kind: String) = when (kind) {
        "models" -> "TypeScript models"
        "angular" -> "Angular service"
        "react" -> "React hooks"
        "vue" -> "Vue composables"
        else -> kind
    }

    override fun doValidate(): ValidationInfo? =
        if (staysInside(folder)) null else ValidationInfo("Enter a folder inside this project, for example src/api/generated.", pathField)
}

/** `before` is null for a file that does not exist yet. */
class FileChange(val path: String, val before: String?, val after: String)

/** The differences between the present and the generated files. OK writes them. */
class ReviewDialog(private val project: Project, private val folder: String, val changes: List<FileChange>, private val notes: List<String>) : DialogWrapper(project) {
    init {
        val count = changes.count { it.before != it.after }
        title = "Generated API Client in $folder"
        setOKButtonText(if (count == 0) "Record the New Version" else "Write $count File${if (count == 1) "" else "s"}")
        init()
    }

    override fun createCenterPanel(): JComponent {
        val diff = DiffManager.getInstance().createRequestPanel(project, disposable, window)
        val list = JBList(CollectionListModel(changes.sortedBy { it.before == it.after })).apply {
            cellRenderer = textListCellRenderer { change -> change?.let { "${it.path} (${if (it.before == null) "new" else if (it.before == it.after) "unchanged" else "changed"})" } }
        }
        list.addListSelectionListener {
            val change = list.selectedValue ?: return@addListSelectionListener
            val type = FileTypeManager.getInstance().getFileTypeByFileName(change.path.substringAfterLast('/'))
            val contents = DiffContentFactory.getInstance()
            diff.setRequest(SimpleDiffRequest(change.path, contents.create(project, change.before.orEmpty(), type), contents.create(project, change.after, type), "Now", "Generated"))
        }
        list.selectedIndex = 0
        val splitter = OnePixelSplitter(false, 0.3f)
        splitter.firstComponent = ScrollPaneFactory.createScrollPane(list, true)
        splitter.secondComponent = diff.component
        splitter.preferredSize = JBUI.size(960, 560)
        return if (notes.isEmpty()) splitter else panel {
            for (note in notes) row { text(escape(note)) }
            row { cell(splitter).align(Align.FILL) }.resizableRow()
        }
    }
}

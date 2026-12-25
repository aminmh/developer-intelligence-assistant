package io.github.aminmh.developerassistant.ui

import com.intellij.icons.AllIcons
import com.intellij.ui.ColoredTreeCellRenderer
import com.intellij.ui.SimpleTextAttributes
import io.github.aminmh.developerassistant.AlertsView
import io.github.aminmh.developerassistant.core.ChangeEvent
import io.github.aminmh.developerassistant.core.ChangeItem
import io.github.aminmh.developerassistant.core.EventKind
import io.github.aminmh.developerassistant.core.ImpactEntry
import io.github.aminmh.developerassistant.core.Severity
import io.github.aminmh.developerassistant.core.localTime
import io.github.aminmh.developerassistant.core.originLine
import io.github.aminmh.developerassistant.core.title
import javax.swing.Icon
import javax.swing.JTree
import javax.swing.tree.DefaultMutableTreeNode

/** A line that opens a file: a call, or the handler of an operation. */
data class Place(val projectId: String, val file: String, val line: Int?, val request: String?)

/** One row. `key` stays the same when the list is built again, so rows stay open and selected. */
data class Row(
    val key: String,
    val text: String,
    val icon: Icon?,
    val description: String = "",
    val event: ChangeEvent? = null,
    val place: Place? = null,
    /** Pressing the row tries again to reach a project. */
    val retry: Boolean = false,
)

private fun icon(severity: Severity?): Icon = when (severity) {
    Severity.BREAKING -> AllIcons.General.Error
    Severity.RISKY -> AllIcons.General.Warning
    else -> AllIcons.General.InspectionsOK
}

/** The rows of the tool window: unreachable projects, new changes, then the acknowledged ones in a group. */
fun rowsOf(view: AlertsView): DefaultMutableTreeNode {
    val root = DefaultMutableTreeNode()
    for (project in view.unreachable) root.add(DefaultMutableTreeNode(
        Row("unreachable/$project", "$project can't be reached", AllIcons.General.Warning, "Double-click to try again", retry = true)))
    val (seen, new) = view.events.partition { it.seen }
    new.forEach { root.add(eventNode(it, view)) }
    if (seen.isNotEmpty()) root.add(DefaultMutableTreeNode(Row("seen", "Seen", AllIcons.Actions.Show, seen.size.toString()))
        .apply { seen.forEach { add(eventNode(it, view)) } })
    return root
}

private fun eventNode(event: ChangeEvent, view: AlertsView): DefaultMutableTreeNode {
    val detail = view.details[event.eventId]
    val counts = listOf(event.summary.breaking to "breaking", event.summary.risky to "risky", event.summary.safe to "safe")
        .filter { it.first > 0 }.map { "${it.first} ${it.second}" }
    val origin = originLine(event).ifEmpty { localTime(event.createdAt) }
    val node = DefaultMutableTreeNode(Row(event.eventId, title(event, detail?.contract?.name), when {
        event.underReview -> AllIcons.Actions.Refresh
        event.kind == EventKind.DRAFT -> AllIcons.Actions.Edit
        !event.lane.isNullOrEmpty() -> AllIcons.Vcs.Branch
        else -> icon(event.shownSeverity)
    }, (counts + origin).filter { it.isNotEmpty() }.joinToString(" · "), event))
    fun add(parent: DefaultMutableTreeNode, key: String, text: String, icon: Icon?, description: String = "", place: Place? = null) =
        DefaultMutableTreeNode(Row("${event.eventId}/$key", text, icon, description, event, place)).also(parent::add)
    fun items(parent: DefaultMutableTreeNode, key: String, items: List<ChangeItem>) =
        items.forEachIndexed { index, item -> add(parent, "$key/item$index", item.message, icon(item.severity)) }
    if (detail == null) {
        items(node, "headline", event.headline)
        val failure = view.failures[event.eventId]
        add(node, "loading", failure?.let { "The details could not be loaded: $it" } ?: "Loading…", null)
        return node
    }
    for (entry in detail.entries) {
        val row = add(node, entry.operation, entry.operation, icon(event.atMostRisky(entry.severity)), usage(event, entry))
        entry.handler?.let { add(row, "handler", "Handler: ${it.file}${colon(it.line)}", AllIcons.Nodes.Method, "", Place(event.project, it.file, it.line, null)) }
        items(row, entry.operation, entry.items)
        entry.calls.forEachIndexed { index, call ->
            val project = call.projectId ?: event.consumerProjectId.ifEmpty { event.project }
            add(row, "call$index", "${call.file}${colon(call.line)}", AllIcons.Actions.EditSource,
                listOfNotNull(project.takeIf { it != event.project }, call.symbol, call.request).filter { it.isNotEmpty() }.joinToString(" — "),
                Place(project, call.file, call.line, call.request))
        }
    }
    items(node, "general", detail.event.items.filter { it.operation.isNullOrEmpty() })
    detail.staleMocks.forEachIndexed { index, mock ->
        add(node, "mock$index", "Test mock: ${mock.file}:${mock.line}", AllIcons.General.Warning, mock.problem, Place(event.project, mock.file, mock.line, null))
    }
    detail.notes.forEachIndexed { index, note -> add(node, "note$index", note, null) }
    return node
}

private fun colon(line: Int?) = line?.let { ":$it" }.orEmpty()

private fun usage(event: ChangeEvent, entry: ImpactEntry): String {
    val elsewhere = event.kind == EventKind.USAGE
    val uses = "${entry.calls.size} use${if (entry.calls.size == 1) "" else "s"}"
    return when {
        entry.calls.isEmpty() -> if (elsewhere) "" else "not used here"
        elsewhere -> "$uses in ${event.consumerProjectId}"
        else -> "$uses here"
    }
}

fun rowOf(node: Any?): Row? = (node as? DefaultMutableTreeNode)?.userObject as? Row

/** Shows text as text: this renderer does not read HTML. */
class RowRenderer : ColoredTreeCellRenderer() {
    override fun customizeCellRenderer(tree: JTree, value: Any?, selected: Boolean, expanded: Boolean, leaf: Boolean, index: Int, hasFocus: Boolean) {
        val row = rowOf(value) ?: return
        icon = row.icon
        append(row.text, if (row.event?.seen == true) SimpleTextAttributes.GRAYED_ATTRIBUTES else SimpleTextAttributes.REGULAR_ATTRIBUTES)
        if (row.description.isNotEmpty()) append("  ${row.description}", SimpleTextAttributes.GRAYED_ATTRIBUTES)
    }
}

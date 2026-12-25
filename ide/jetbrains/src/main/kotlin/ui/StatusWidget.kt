package io.github.aminmh.developerassistant.ui

import com.intellij.icons.AllIcons
import com.intellij.openapi.application.EDT
import com.intellij.openapi.components.service
import com.intellij.openapi.project.Project
import com.intellij.openapi.wm.CustomStatusBarWidget
import com.intellij.openapi.wm.StatusBarWidget
import com.intellij.openapi.wm.StatusBarWidgetFactory
import com.intellij.ui.ClickListener
import com.intellij.ui.components.JBLabel
import com.intellij.util.ui.JBUI
import io.github.aminmh.developerassistant.AlertsService
import io.github.aminmh.developerassistant.AlertsView
import io.github.aminmh.developerassistant.Phase
import io.github.aminmh.developerassistant.core.Severity
import io.github.aminmh.developerassistant.core.StatusLine
import io.github.aminmh.developerassistant.core.escape
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import java.awt.event.MouseEvent

private const val ID = "DeveloperAssistant.Status"

class StatusWidgetFactory : StatusBarWidgetFactory {
    override fun getId() = ID
    override fun getDisplayName() = "API Changes"
    override fun createWidget(project: Project, scope: CoroutineScope): StatusBarWidget = StatusWidget(project, scope)
}

/** "API OK" or "API 2 changes". A click opens the tool window. */
class StatusWidget(project: Project, scope: CoroutineScope) : CustomStatusBarWidget {
    private val label = JBLabel().apply { border = JBUI.CurrentTheme.StatusBar.Widget.border() }

    init {
        object : ClickListener() {
            override fun onClick(event: MouseEvent, clickCount: Int): Boolean { Commands.openToolWindow(project); return true }
        }.installOn(label)
        scope.launch(Dispatchers.EDT) { project.service<AlertsService>().view.collect(::show) }
    }

    fun show(view: AlertsView) {
        val line = statusOf(view)
        label.text = line.text
        label.icon = when {
            view.phase == Phase.UNREACHABLE || view.phase == Phase.TOKEN_REJECTED || line.level == Severity.BREAKING -> AllIcons.General.Error
            line.level == Severity.RISKY -> AllIcons.General.Warning
            view.phase == Phase.READY -> AllIcons.General.InspectionsOK
            else -> null
        }
        label.toolTipText = "<html>${escape(line.tooltip).replace("\n", "<br>")}</html>"
    }

    override fun ID() = ID
    override fun getComponent() = label
    override fun dispose() = Unit
}

fun statusOf(view: AlertsView): StatusLine = view.status ?: when (view.phase) {
    Phase.STARTING, Phase.READY -> StatusLine(null, "API…", "Developer Assistant\nConnecting")
    Phase.UNTRUSTED -> StatusLine(null, "API: off", "Developer Assistant\nThis project is open in safe mode")
    Phase.SIGNED_OUT -> StatusLine(null, "API: sign in", "Developer Assistant\nSign in to get API change alerts")
    Phase.TOKEN_REJECTED -> StatusLine(null, "API: sign in again", "Developer Assistant\nThe IDE token is invalid, expired or revoked")
    Phase.UNREACHABLE -> StatusLine(null, "API: no connection", "Developer Assistant\nThe server can't be reached: ${view.message.orEmpty()}\nTrying again automatically")
    Phase.NO_PROJECT -> StatusLine(null, "API: no project", "Developer Assistant\nEnter which project this is")
}

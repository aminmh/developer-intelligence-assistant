package io.github.aminmh.developerassistant.ui

import com.intellij.openapi.actionSystem.ActionUpdateThread
import com.intellij.openapi.actionSystem.AnActionEvent
import com.intellij.openapi.actionSystem.CommonDataKeys
import com.intellij.openapi.application.ApplicationManager
import com.intellij.openapi.components.service
import com.intellij.openapi.options.ShowSettingsUtil
import com.intellij.openapi.project.DumbAwareAction
import com.intellij.openapi.project.Project
import com.intellij.openapi.ui.Messages
import com.intellij.openapi.wm.ToolWindowManager
import io.github.aminmh.developerassistant.AlertsService
import io.github.aminmh.developerassistant.DraftCheck
import io.github.aminmh.developerassistant.Phase
import io.github.aminmh.developerassistant.settings.AlertConfigurable
import io.github.aminmh.developerassistant.settings.AlertSettings
import io.github.aminmh.developerassistant.settings.ProjectChoice
import io.github.aminmh.developerassistant.settings.SignInDialog
import io.github.aminmh.developerassistant.settings.TokenStore

const val TOOL_WINDOW = "API Changes"

/** What the buttons, links and menu entries do. Call on the UI thread. */
object Commands {
    fun signIn(project: Project) {
        val dialog = SignInDialog(project)
        if (!dialog.showAndGet()) return
        AlertSettings.get().serverUrl = dialog.serverUrl
        storeToken(dialog.token)
    }

    fun signOut() = storeToken(null)

    /** The password store may ask the system for access, so it never runs on the UI thread. */
    private fun storeToken(token: String?) {
        ApplicationManager.getApplication().executeOnPooledThread { TokenStore.save(token); AlertsService.restartAll() }
    }

    fun chooseProjects(project: Project) {
        val choice = project.service<ProjectChoice>()
        val present = choice.ids.ifEmpty { project.service<AlertsService>().projects }
        val answer = Messages.showInputDialog(project, "Project IDs, separated by commas. Leave this empty to find them by the Git remote.",
            "Developer Assistant Projects", null, present.joinToString(), null) ?: return
        choice.ids = answer.split(',').map { it.trim() }.filter { it.isNotEmpty() }.distinct()
        project.service<AlertsService>().restart()
    }

    fun openSettings(project: Project) = ShowSettingsUtil.getInstance().showSettingsDialog(project, AlertConfigurable::class.java)

    fun openToolWindow(project: Project) { ToolWindowManager.getInstance(project).getToolWindow(TOOL_WINDOW)?.activate(null) }
}

abstract class AlertAction : DumbAwareAction() {
    override fun getActionUpdateThread() = ActionUpdateThread.BGT
    override fun update(event: AnActionEvent) {
        val project = event.project
        event.presentation.isEnabledAndVisible = project != null && isShown(project.service<AlertsService>().view.value.phase)
    }

    override fun actionPerformed(event: AnActionEvent) { event.project?.let(::run) }

    protected open fun isShown(phase: Phase) = true
    protected abstract fun run(project: Project)
}

class RefreshAction : AlertAction() {
    override fun isShown(phase: Phase) = phase != Phase.SIGNED_OUT && phase != Phase.UNTRUSTED
    override fun run(project: Project) = project.service<AlertsService>().restart()
}

class SignInAction : AlertAction() {
    override fun isShown(phase: Phase) = phase == Phase.SIGNED_OUT || phase == Phase.TOKEN_REJECTED
    override fun run(project: Project) = Commands.signIn(project)
}

class SignOutAction : AlertAction() {
    override fun isShown(phase: Phase) = phase != Phase.SIGNED_OUT && phase != Phase.UNTRUSTED
    override fun run(project: Project) = Commands.signOut()
}

class ChooseProjectsAction : AlertAction() {
    override fun isShown(phase: Phase) = phase == Phase.READY || phase == Phase.NO_PROJECT
    override fun run(project: Project) = Commands.chooseProjects(project)
}

class OpenSettingsAction : AlertAction() {
    override fun run(project: Project) = Commands.openSettings(project)
}

/** In the editor's menu of a contract file that this project serves. */
class CheckContractAction : DumbAwareAction() {
    override fun getActionUpdateThread() = ActionUpdateThread.BGT
    override fun update(event: AnActionEvent) {
        val file = event.getData(CommonDataKeys.VIRTUAL_FILE)
        event.presentation.isEnabledAndVisible = file != null && event.project?.service<DraftCheck>()?.serves(file) == true
    }

    override fun actionPerformed(event: AnActionEvent) { event.getData(CommonDataKeys.VIRTUAL_FILE)?.let { event.project?.service<DraftCheck>()?.checkNow(it) } }
}

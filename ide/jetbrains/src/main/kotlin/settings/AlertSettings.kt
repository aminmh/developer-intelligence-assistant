package io.github.aminmh.developerassistant.settings

import com.intellij.openapi.components.BaseState
import com.intellij.openapi.components.Service
import com.intellij.openapi.components.SimplePersistentStateComponent
import com.intellij.openapi.components.State
import com.intellij.openapi.components.Storage
import com.intellij.openapi.components.StoragePathMacros
import com.intellij.openapi.components.service
import io.github.aminmh.developerassistant.core.CLIENT_FOLDER
import io.github.aminmh.developerassistant.core.CLIENT_KINDS
import io.github.aminmh.developerassistant.core.Severity
import io.github.aminmh.developerassistant.core.staysInside

const val DEFAULT_SERVER = "http://localhost:3000"

/**
 * Settings of the user, for all projects. The server address is kept here and nowhere else: the token is sent to it, so a
 * file in an opened project must not be able to change it.
 */
@Service(Service.Level.APP)
@State(name = "DeveloperAssistant", storages = [Storage("developerAssistant.xml")])
class AlertSettings : SimplePersistentStateComponent<AlertSettings.Values>(Values()) {
    class Values : BaseState() {
        var serverUrl by string(DEFAULT_SERVER)
        var notifyOn by enum(Severity.RISKY)
        var notifyDrafts by property(true)
        var notifyBranches by property(false)

        var notifyNextTasks by property(true)

        /** The suggested next tasks the user was told about, in any project window. */
        var toldNextTasks by list<String>()

        /** Check the contract file of a served project when it is saved. Nothing is shared by that. */
        var checkDrafts by property(true)

        /** Whether a token was stored, to tell "never signed in" from "the password store lost it". Not the token itself. */
        var signedIn by property(false)
    }

    var serverUrl: String
        get() = state.serverUrl?.trim()?.ifEmpty { null } ?: DEFAULT_SERVER
        set(value) { state.serverUrl = value.trim() }

    /** Keeps what [read] returns about the next tasks the user was told about, one window at a time. */
    fun <T> toldNextTasks(read: (List<String>) -> Pair<List<String>, T>): T = synchronized(this) {
        val (told, answer) = read(state.toldNextTasks.toList())
        state.toldNextTasks = told.toMutableList()
        answer
    }

    companion object {
        fun get(): AlertSettings = service()
    }
}

/** What the user chose for an IDE project: its project IDs, and which client code to generate. Kept in the workspace file, which is not shared. */
@Service(Service.Level.PROJECT)
@State(name = "DeveloperAssistantProjects", storages = [Storage(StoragePathMacros.WORKSPACE_FILE)])
class ProjectChoice : SimplePersistentStateComponent<ProjectChoice.Values>(Values()) {
    class Values : BaseState() {
        var ids by list<String>()
        var clientKind by string(CLIENT_KINDS.first())
        var clientFolder by string(CLIENT_FOLDER)
    }

    var ids: List<String>
        get() = state.ids.toList()
        set(value) { state.ids = value.toMutableList() }

    var clientKind: String
        get() = state.clientKind ?: CLIENT_KINDS.first()
        set(value) { state.clientKind = value }

    var clientFolder: String
        get() = state.clientFolder?.takeIf(::staysInside) ?: CLIENT_FOLDER
        set(value) { state.clientFolder = value }
}

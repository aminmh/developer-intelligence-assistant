package io.github.aminmh.developerassistant.settings

import com.intellij.openapi.components.BaseState
import com.intellij.openapi.components.Service
import com.intellij.openapi.components.SimplePersistentStateComponent
import com.intellij.openapi.components.State
import com.intellij.openapi.components.Storage
import com.intellij.openapi.components.StoragePathMacros
import com.intellij.openapi.components.service
import io.github.aminmh.developerassistant.core.Severity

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

        /** Whether a token was stored, to tell "never signed in" from "the password store lost it". Not the token itself. */
        var signedIn by property(false)
    }

    var serverUrl: String
        get() = state.serverUrl?.trim()?.ifEmpty { null } ?: DEFAULT_SERVER
        set(value) { state.serverUrl = value.trim() }

    companion object {
        fun get(): AlertSettings = service()
    }
}

/** The project IDs that the user entered for an IDE project. Kept in the workspace file, which is not shared. */
@Service(Service.Level.PROJECT)
@State(name = "DeveloperAssistantProjects", storages = [Storage(StoragePathMacros.WORKSPACE_FILE)])
class ProjectChoice : SimplePersistentStateComponent<ProjectChoice.Values>(Values()) {
    class Values : BaseState() {
        var ids by list<String>()
    }

    var ids: List<String>
        get() = state.ids.toList()
        set(value) { state.ids = value.toMutableList() }
}

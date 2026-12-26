package io.github.aminmh.developerassistant.settings

import com.intellij.openapi.options.BoundConfigurable
import com.intellij.openapi.ui.DialogPanel
import com.intellij.ui.dsl.builder.AlignX
import com.intellij.ui.dsl.builder.bindItem
import com.intellij.ui.dsl.builder.bindSelected
import com.intellij.ui.dsl.builder.bindText
import com.intellij.ui.dsl.builder.panel
import com.intellij.ui.dsl.listCellRenderer.textListCellRenderer
import io.github.aminmh.developerassistant.AlertsService
import io.github.aminmh.developerassistant.core.Severity
import io.github.aminmh.developerassistant.core.addressProblem

/** Settings → Tools → Developer Assistant. */
class AlertConfigurable : BoundConfigurable("Developer Assistant") {
    private val settings = AlertSettings.get()

    override fun createPanel(): DialogPanel = panel {
        row("Server address:") {
            textField().align(AlignX.FILL).bindText(settings::serverUrl)
                .validationOnApply { field -> addressProblem(field.text)?.let(::error) }
                .comment("Your IDE token is sent to this address. A project cannot change it.")
        }
        group("Notifications") {
            row("Notify about:") {
                comboBox(Severity.entries, textListCellRenderer { it?.let(::label) })
                    .bindItem({ settings.state.notifyOn }, { settings.state.notifyOn = it ?: Severity.RISKY })
            }
            row { checkBox("Uncommitted drafts that a back-end developer shares").bindSelected(settings.state::notifyDrafts) }
            row { checkBox("My suggested next task after a merge").bindSelected(settings.state::notifyNextTasks) }
            row { checkBox("Changes on branches that are not merged yet").bindSelected(settings.state::notifyBranches) }
        }
        group("Contracts That You Serve") {
            row {
                checkBox("Check a contract file when I save it").bindSelected(settings.state::checkDrafts)
                    .comment("Shows what the change would break for consumers. Nothing is shared until you choose “Warn consumers”.")
            }
        }
    }

    private fun label(severity: Severity) = when (severity) {
        Severity.BREAKING -> "Breaking changes only"
        Severity.RISKY -> "Breaking and risky changes"
        Severity.SAFE -> "Every change"
    }

    override fun apply() {
        val before = settings.serverUrl
        super.apply()
        if (settings.serverUrl != before) AlertsService.restartAll()
    }
}

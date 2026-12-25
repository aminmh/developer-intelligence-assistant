package io.github.aminmh.developerassistant.settings

import com.intellij.openapi.project.Project
import com.intellij.openapi.ui.DialogWrapper
import com.intellij.ui.components.JBPasswordField
import com.intellij.ui.components.JBTextField
import com.intellij.ui.dsl.builder.AlignX
import com.intellij.ui.dsl.builder.columns
import com.intellij.ui.dsl.builder.panel
import io.github.aminmh.developerassistant.core.addressProblem
import io.github.aminmh.developerassistant.core.isIdeToken
import javax.swing.JComponent

/** Asks for the server address and an IDE token. Nothing is sent before both have the right form. */
class SignInDialog(project: Project) : DialogWrapper(project) {
    private val address = JBTextField(AlertSettings.get().serverUrl)
    private val secret = JBPasswordField()

    val serverUrl: String get() = address.text.trim()
    val token: String get() = String(secret.password).trim()

    init {
        title = "Sign In to Developer Assistant"
        setOKButtonText("Sign In")
        init()
    }

    override fun createCenterPanel(): JComponent = panel {
        row("Server address:") {
            cell(address).align(AlignX.FILL).validationOnApply { field -> addressProblem(field.text)?.let(::error) }
        }
        row("IDE token:") {
            cell(secret).align(AlignX.FILL).columns(40).validationOnApply { if (isIdeToken(token)) null else error("This is not an IDE token.") }
                .comment("Create one in Developer Assistant: Settings → IDE extension.")
        }
    }

    override fun getPreferredFocusedComponent(): JComponent = secret
}

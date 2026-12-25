package io.github.aminmh.developerassistant.settings

import com.intellij.credentialStore.CredentialAttributes
import com.intellij.credentialStore.generateServiceName
import com.intellij.ide.passwordSafe.PasswordSafe

/** The IDE token, in the IDE's password store only. Blocking: the store may ask the system for access. */
object TokenStore {
    private val key = CredentialAttributes(generateServiceName("Developer Assistant", "IDE token"))

    fun read(): String? = PasswordSafe.instance.getPassword(key)?.ifEmpty { null }

    fun save(token: String?) {
        PasswordSafe.instance.setPassword(key, token)
        AlertSettings.get().state.signedIn = token != null
    }
}

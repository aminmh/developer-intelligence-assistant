/** What the plugin needs to know about a Git checkout, read from its files, so it works without Git support in the IDE (no IDE APIs). */
package io.github.aminmh.developerassistant.core

import java.io.IOException
import java.nio.file.InvalidPathException
import java.nio.file.Path
import kotlin.io.path.exists
import kotlin.io.path.isDirectory
import kotlin.io.path.isRegularFile
import kotlin.io.path.readText

data class GitCheckout(val root: Path, val branch: String?, val commit: String?, val remotes: List<String>)

private val REF = Regex("^ref:\\s*(refs/heads/(\\S+)|\\S+)\\s*$")
private val REMOTE_URL = Regex("^\\s*url\\s*=\\s*(\\S+)\\s*$", RegexOption.MULTILINE)
private val COMMIT = Regex("^[0-9a-f]{40,64}$")

/** The checkout that holds `folder`; null when there is none. Blocking. */
fun readGit(folder: Path): GitCheckout? = try {
    generateSequence(folder.toAbsolutePath()) { it.parent }.firstOrNull { it.resolve(".git").exists() }?.let(::checkout)
} catch (_: IOException) { null } catch (_: InvalidPathException) { null }

private fun checkout(root: Path): GitCheckout {
    val dot = root.resolve(".git")
    // In a linked worktree or a submodule `.git` is a file that names the real folder.
    val own = if (dot.isDirectory()) dot else root.resolve(dot.readText().substringAfter("gitdir:").trim()).normalize()
    val shared = read(own.resolve("commondir"))?.let { own.resolve(it.trim()).normalize() } ?: own
    val head = read(own.resolve("HEAD"))?.trim().orEmpty()
    val ref = REF.find(head)
    val commit = if (ref == null) head else read(own.resolve(ref.groupValues[1])) ?: read(shared.resolve(ref.groupValues[1]))
        ?: read(shared.resolve("packed-refs"))?.lineSequence()?.firstOrNull { it.endsWith(" ${ref.groupValues[1]}") }?.substringBefore(' ')
    val remotes = read(shared.resolve("config")).orEmpty().split(Regex("(?m)^\\s*(?=\\[)")).filter { it.startsWith("[remote ") }
        .sortedByDescending { it.startsWith("[remote \"origin\"]") }
        .mapNotNull { REMOTE_URL.find(it)?.groupValues?.get(1) }.distinct()
    return GitCheckout(root, ref?.groupValues?.get(2)?.takeUnless { it.isEmpty() || it == ".invalid" }, commit?.trim()?.takeIf(COMMIT::matches), remotes)
}

private fun read(file: Path): String? = if (file.isRegularFile()) file.readText() else null

/** A remote without the user name and password that some checkouts keep in it. */
fun withoutCredentials(remote: String): String = remote.replace(Regex("^(https?://)[^/@]*@", RegexOption.IGNORE_CASE), "$1")

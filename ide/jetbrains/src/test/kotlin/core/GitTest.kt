package io.github.aminmh.developerassistant.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.nio.file.Path
import kotlin.io.path.createDirectories
import kotlin.io.path.writeText

class GitTest {
    @get:Rule val folder = TemporaryFolder()
    private val root: Path get() = folder.root.toPath()
    private val commit = "a".repeat(40)

    private fun write(path: String, text: String) = root.resolve(path).also { it.parent.createDirectories() }.writeText(text)

    @Test
    fun `reads the branch, the commit and the remotes from a folder below the root`() {
        write("repo/.git/HEAD", "ref: refs/heads/feature/x\n")
        write("repo/.git/packed-refs", "# pack-refs\n${"b".repeat(40)} refs/heads/x\n$commit refs/heads/feature/x\n")
        write("repo/.git/config", "[core]\n\tbare = false\n[remote \"fork\"]\n\turl = git@a.example:me/web.git\n[remote \"origin\"]\n\turl = https://a.example/shop/web.git\n\tfetch = +refs\n")
        val below = root.resolve("repo/src/deep").createDirectories()
        assertEquals(GitCheckout(root.resolve("repo"), "feature/x", commit, listOf("https://a.example/shop/web.git", "git@a.example:me/web.git")), readGit(below))
    }

    @Test
    fun `reads a linked worktree and a checkout without a branch`() {
        write("main/.git/config", "[remote \"origin\"]\n\turl = git@a.example:shop/web.git\n")
        write("main/.git/refs/heads/topic", "$commit\n")
        write("main/.git/worktrees/w/HEAD", "ref: refs/heads/topic\n")
        write("main/.git/worktrees/w/commondir", "../..\n")
        write("w/.git", "gitdir: ${root.resolve("main/.git/worktrees/w")}\n")
        assertEquals(GitCheckout(root.resolve("w"), "topic", commit, listOf("git@a.example:shop/web.git")), readGit(root.resolve("w")))
        write("main/.git/worktrees/w/HEAD", "$commit\n")
        assertEquals(null to commit, readGit(root.resolve("w"))!!.let { it.branch to it.commit })
    }

    @Test
    fun `a folder without Git, and one with unreadable files, are not errors`() {
        write("broken/.git/HEAD", "ref: refs/heads/.invalid\n")
        assertEquals(GitCheckout(root.resolve("broken"), null, null, emptyList()), readGit(root.resolve("broken")))
        // The temporary folder itself may be inside a checkout, but never this one.
        assertTrue(readGit(root)?.root != root)
    }
}

package io.github.aminmh.developerassistant.ui

import com.intellij.codeInsight.daemon.DaemonCodeAnalyzer
import com.intellij.openapi.application.readAction
import com.intellij.openapi.components.Service
import com.intellij.openapi.project.DumbService
import com.intellij.openapi.project.Project
import com.intellij.openapi.vfs.VfsUtilCore
import com.intellij.openapi.vfs.VirtualFile
import com.intellij.psi.search.FilenameIndex
import com.intellij.psi.search.GlobalSearchScope
import io.github.aminmh.developerassistant.core.Mark
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/** The marks of the open changes, as [AffectedCallInspection] shows them. Replaced as a whole when the changes do. */
@Service(Service.Level.PROJECT)
class AffectedLines(private val project: Project) {
    /** A mark and the folders its file may be in. */
    data class Placed(val roots: List<VirtualFile>, val mark: Mark)

    @Volatile private var byName: Map<String, List<Placed>> = emptyMap()

    fun of(file: VirtualFile): List<Mark> = byName[file.name].orEmpty().filter { (roots, mark) -> isAt(file, roots, mark.file) }.map { it.mark }

    fun show(marks: List<Placed>) {
        val next = marks.groupBy { it.mark.file.substringAfterLast('/') }
        if (next == byName) return
        byName = next
        DaemonCodeAnalyzer.getInstance(project).restart("Developer Assistant: API changes")   // open files, without an edit
    }

    companion object {
        /** The server's paths start at the indexed folder. That is one of `roots`, or a folder below when more was opened. */
        private fun isAt(file: VirtualFile, roots: List<VirtualFile>, path: String): Boolean {
            if (!file.path.endsWith("/$path") || "/node_modules/" in file.path) return false
            if (roots.none { VfsUtilCore.isAncestor(it, file, true) }) return false
            return (direct(roots, path) ?: file) == file
        }

        private fun direct(roots: List<VirtualFile>, path: String) = roots.firstNotNullOfOrNull { it.findFileByRelativePath(path) }

        /** The file of a call, or null when it is not in this IDE project. */
        suspend fun find(project: Project, roots: List<VirtualFile>, path: String): VirtualFile? = readAction {
            direct(roots, path)?.takeIf { file -> roots.any { VfsUtilCore.isAncestor(it, file, true) } }
                ?: if (DumbService.isDumb(project)) null else FilenameIndex.getVirtualFilesByName(path.substringAfterLast('/'), GlobalSearchScope.projectScope(project))
                    .firstOrNull { isAt(it, roots, path) }
        }
    }
}

/**
 * The file at `path` below this folder as it is on disk now. The IDE learns late about files that a terminal or Git made,
 * and until then `findFileByRelativePath` says that they do not exist. Not inside a read action.
 */
suspend fun VirtualFile.onDisk(path: String): VirtualFile? =
    withContext(Dispatchers.IO) { fileSystem.refreshAndFindFileByPath("${this@onDisk.path}/$path")?.also { it.refresh(false, false) } }

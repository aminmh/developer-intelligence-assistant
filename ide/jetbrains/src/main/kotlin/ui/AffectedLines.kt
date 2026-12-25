package io.github.aminmh.developerassistant.ui

import com.intellij.codeInsight.daemon.DaemonCodeAnalyzer
import com.intellij.openapi.components.Service
import com.intellij.openapi.project.Project
import com.intellij.openapi.vfs.VirtualFile
import io.github.aminmh.developerassistant.core.Mark

/** The marks of each file, as [AffectedCallInspection] shows them. Replaced as a whole when the changes do. */
@Service(Service.Level.PROJECT)
class AffectedLines(private val project: Project) {
    @Volatile private var byFile: Map<VirtualFile, List<Mark>> = emptyMap()

    fun of(file: VirtualFile): List<Mark> = byFile[file].orEmpty()

    fun show(marks: Map<VirtualFile, List<Mark>>) {
        if (marks == byFile) return
        byFile = marks
        DaemonCodeAnalyzer.getInstance(project).restart("Developer Assistant: API changes")   // open files, without an edit
    }
}

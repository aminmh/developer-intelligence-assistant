package io.github.aminmh.developerassistant.ui

import com.intellij.codeInsight.intention.preview.IntentionPreviewInfo
import com.intellij.codeInspection.InspectionManager
import com.intellij.codeInspection.LocalInspectionTool
import com.intellij.codeInspection.LocalQuickFix
import com.intellij.codeInspection.ProblemDescriptor
import com.intellij.codeInspection.ProblemHighlightType
import com.intellij.openapi.components.service
import com.intellij.openapi.project.Project
import com.intellij.openapi.util.TextRange
import com.intellij.psi.PsiFile
import io.github.aminmh.developerassistant.AlertsService
import io.github.aminmh.developerassistant.core.Mark
import io.github.aminmh.developerassistant.core.MarkLevel
import io.github.aminmh.developerassistant.core.anchorRequest

/** Marks the lines that call a changed API operation, in files of every language. */
class AffectedCallInspection : LocalInspectionTool() {
    override fun checkFile(file: PsiFile, manager: InspectionManager, isOnTheFly: Boolean): Array<ProblemDescriptor>? {
        // A Vue or PHP file has one tree per language in it; report once.
        if (file != file.viewProvider.getPsi(file.viewProvider.baseLanguage)) return null
        val marks = file.project.service<AffectedLines>().of(file.virtualFile ?: return null).ifEmpty { return null }
        return marks.map { mark ->
            val (range, moved) = place(mark, file.text)
            manager.createProblemDescriptor(file, range, plain(mark.message) + if (moved) " (location re-found after local edits)" else "", when (mark.level) {
                MarkLevel.BREAKING -> ProblemHighlightType.GENERIC_ERROR
                MarkLevel.RISKY -> ProblemHighlightType.WARNING
                MarkLevel.INFO -> ProblemHighlightType.WEAK_WARNING
            }, isOnTheFly, ChangeFix("Show what changed", mark.eventId, AlertsService::showChange),
                ChangeFix("Acknowledge this API change", mark.eventId, AlertsService::acknowledge))
        }.toTypedArray()
    }

    /** Where a mark is in the current text, and whether its request has moved. */
    private fun place(mark: Mark, text: String): Pair<TextRange, Boolean> {
        val lines = lineRanges(text)
        val request = mark.request ?: return visible(text, lines[((mark.line ?: 1) - 1).coerceIn(lines.indices)]) to false
        val anchor = anchorRequest(text, mark.line, request) ?: return visible(text, lines.first()) to false
        val start = lines[anchor.line].startOffset
        return TextRange(start + anchor.startColumn, start + anchor.endColumn) to !anchor.exact
    }

    private fun lineRanges(text: String): List<TextRange> {
        var start = 0
        return text.split('\n').map { line -> TextRange(start, start + line.length).also { start += line.length + 1 } }
    }

    /** A line without its indentation; an empty line keeps its (empty) range, which the IDE shows at the line. */
    private fun visible(text: String, line: TextRange): TextRange {
        val content = line.substring(text)
        return if (content.isBlank()) line else TextRange(line.startOffset + content.length - content.trimStart().length, line.startOffset + content.trimEnd().length)
    }

    /** The IDE replaces `#ref` and `#loc` in a message with code; text from the server is meant as it is written. */
    private fun plain(message: String) = message.replace("#ref", "# ref").replace("#loc", "# loc")
}

/** Changes no file: it asks the project's service to do something with the change. */
private class ChangeFix(private val text: String, private val eventId: String, private val action: AlertsService.(String) -> Unit) : LocalQuickFix {
    override fun getFamilyName() = text
    override fun startInWriteAction() = false
    override fun availableInBatchMode() = false
    override fun generatePreview(project: Project, previewDescriptor: ProblemDescriptor): IntentionPreviewInfo = IntentionPreviewInfo.EMPTY
    override fun applyFix(project: Project, descriptor: ProblemDescriptor) = project.service<AlertsService>().action(eventId)
}

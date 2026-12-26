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
import com.intellij.openapi.vfs.VirtualFile
import com.intellij.psi.PsiFile
import io.github.aminmh.developerassistant.AlertsService
import io.github.aminmh.developerassistant.ClientCode
import io.github.aminmh.developerassistant.DraftCheck
import io.github.aminmh.developerassistant.core.Mark
import io.github.aminmh.developerassistant.core.MarkLevel
import io.github.aminmh.developerassistant.core.Severity
import io.github.aminmh.developerassistant.core.anchorRequest
import io.github.aminmh.developerassistant.core.commandsFor
import io.github.aminmh.developerassistant.core.draftMessages
import io.github.aminmh.developerassistant.core.operationLine

/** Marks the lines that call a changed API operation, in files of every language. */
class AffectedCallInspection : LocalInspectionTool() {
    override fun checkFile(file: PsiFile, manager: InspectionManager, isOnTheFly: Boolean): Array<ProblemDescriptor>? {
        // A Vue or PHP file has one tree per language in it; report once.
        if (file != file.viewProvider.getPsi(file.viewProvider.baseLanguage)) return null
        val target = file.virtualFile ?: return null
        val alerts = file.project.service<AlertsService>()
        val calls = file.project.service<AffectedLines>().of(target).map { mark ->
            val (range, moved) = place(mark, file.text)
            val commands = alerts.event(mark.eventId)?.let(::commandsFor).orEmpty()
            manager.createProblemDescriptor(file, range, plain(mark.message) + if (moved) " (location re-found after local edits)" else "", when (mark.level) {
                MarkLevel.BREAKING -> ProblemHighlightType.GENERIC_ERROR
                MarkLevel.RISKY -> ProblemHighlightType.WARNING
                MarkLevel.INFO -> ProblemHighlightType.WEAK_WARNING
            }, isOnTheFly, *listOfNotNull(
                Fix("Show what changed") { it.service<AlertsService>().showChange(mark.eventId) },
                Fix("Acknowledge this API change") { it.service<AlertsService>().acknowledge(mark.eventId) },
                Fix("Regenerate the API client from the new contract") { it.service<ClientCode>().regenerate(mark.eventId) }.takeIf { "regenerateClient" in commands },
                Fix("Propose a contract update") { it.service<ClientCode>().proposeUpdate(mark.eventId) }.takeIf { "proposeContractPatch" in commands },
            ).toTypedArray())
        }
        return (calls + draft(file, target, manager, isOnTheFly)).toTypedArray().ifEmpty { null }
    }

    /** The operations that an uncommitted change to this contract file would break for its consumers. */
    private fun draft(file: PsiFile, target: VirtualFile, manager: InspectionManager, isOnTheFly: Boolean): List<ProblemDescriptor> {
        val preview = file.project.service<DraftCheck>().draftOf(target)?.preview ?: return emptyList()
        val lines = lineRanges(file.text)
        return draftMessages(preview).map { (operation, message) ->
            val line = lines[(operationLine(file.text, operation) ?: 0).coerceIn(lines.indices)]
            manager.createProblemDescriptor(file, visible(file.text, line), plain(message),
                if (preview.maxSeverity == Severity.BREAKING) ProblemHighlightType.WARNING else ProblemHighlightType.WEAK_WARNING, isOnTheFly,
                Fix("Show what this contract change breaks") { it.service<DraftCheck>().showImpact(target) },
                Fix("Warn the consumers of this contract") { it.service<DraftCheck>().share(target) })
        }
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

/** Changes no file: it asks one of the project's services to do something. */
private class Fix(private val text: String, private val action: (Project) -> Unit) : LocalQuickFix {
    override fun getFamilyName() = text
    override fun startInWriteAction() = false
    override fun availableInBatchMode() = false
    override fun generatePreview(project: Project, previewDescriptor: ProblemDescriptor): IntentionPreviewInfo = IntentionPreviewInfo.EMPTY
    override fun applyFix(project: Project, descriptor: ProblemDescriptor) = action(project)
}

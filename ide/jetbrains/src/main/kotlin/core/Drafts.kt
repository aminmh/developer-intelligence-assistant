/** Contract drafts, generated client code and contract proposals: shapes and texts (no IDE APIs). */
package io.github.aminmh.developerassistant.core

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

@Serializable
data class DraftConsumer(
    @SerialName("project_id") val projectId: String = "",
    /** Null when the project's code is not indexed yet. */
    @SerialName("call_count") val callCount: Int? = null,
    val calls: List<ImpactCall> = emptyList(),
)

/** A contract draft judged before it is committed (nothing is stored until it is shared). */
@Serializable
data class DraftPreview(
    @SerialName("draft_hash") val draftHash: String = "",
    val unchanged: Boolean = false,
    @SerialName("max_severity") val maxSeverity: Severity? = null,
    val summary: Summary = Summary(),
    val items: List<ChangeItem> = emptyList(),
    val consumers: List<DraftConsumer> = emptyList(),
)

/** One sentence for the author: "Your uncommitted change to Pets API affects 3 calls in web." */
fun draftSummary(preview: DraftPreview, name: String): String {
    val harmful = preview.summary.breaking + preview.summary.risky
    val s = if (harmful == 1) "" else "s"
    val calls = preview.consumers.filter { (it.callCount ?: 0) > 0 }
    val where = when {
        calls.isNotEmpty() -> "affects ${calls.joinToString { "${it.callCount} call${if (it.callCount == 1) "" else "s"} in ${it.projectId}" }}"
        preview.consumers.isNotEmpty() ->
            "touches $harmful operation change$s (no matching calls found in ${preview.consumers.joinToString { it.projectId }})"
        else -> "has $harmful breaking or risky change$s (no project follows this contract yet)"
    }
    return "Your uncommitted change to $name $where."
}

/** True when generated client code was made from another version than the one the project now follows. */
fun clientIsBehind(madeFrom: String?, followed: String?): Boolean = !madeFrom.isNullOrEmpty() && !followed.isNullOrEmpty() && madeFrom != followed

/** The contracts that a project owns, and those it follows. */
@Serializable
data class Contracts(val sources: List<ContractSource> = emptyList(), val attachments: List<Attachment> = emptyList()) {
    /** Contract files in the project's own repository, by their path in it. */
    fun servedFiles(project: String): Map<String, ContractSource> = sources.filter { it.kind == "repo_path" && it.projectId == project }
        .mapNotNull { source -> source.config?.path?.ifEmpty { null }?.let { it to source } }.toMap()

    fun followedVersion(sourceId: String): String? =
        attachments.firstOrNull { it.role == "consumer" && it.sourceId == sourceId }?.resolvedVersion?.versionId
}

@Serializable
data class ContractSource(
    @SerialName("source_id") val sourceId: String,
    val kind: String = "",
    val name: String = "",
    @SerialName("project_id") val projectId: String = "",
    val config: Config? = null,
) {
    @Serializable data class Config(val path: String? = null)
}

@Serializable
data class Attachment(
    @SerialName("source_id") val sourceId: String = "",
    val role: String = "",
    @SerialName("resolved_version") val resolvedVersion: Version? = null,
) {
    @Serializable data class Version(@SerialName("version_id") val versionId: String = "")
}

@Serializable
data class GeneratedFile(val path: String, val content: String)

@Serializable
data class GeneratedClient(val files: List<GeneratedFile> = emptyList(), val notes: List<String> = emptyList())

/** What is recorded beside generated code, to tell later whether it fell behind. The VS Code extension reads and writes the same file. */
@Serializable
data class ClientManifest(
    @SerialName("source_id") val sourceId: String,
    @SerialName("version_id") val versionId: String,
    val target: String,
    @SerialName("generated_at") val generatedAt: String,
)

const val CLIENT_MANIFEST = ".developer-assistant.json"
const val CLIENT_FOLDER = "src/api/generated"
val CLIENT_KINDS = listOf("models", "angular", "react", "vue")

/** Whether a path stays in the folder it is relative to. The paths of generated files come from the server. */
fun staysInside(path: String): Boolean = path.isNotBlank() && '\\' !in path && ':' !in path && '\u0000' !in path &&
    path.split('/').none { it.isEmpty() || it == "." || it == ".." || it.equals(".git", ignoreCase = true) }

/** An AI-proposed OpenAPI fragment for operations whose code changed. */
@Serializable
data class ContractPatch(
    val operations: List<String> = emptyList(),
    @SerialName("patch_yaml") val patchYaml: String = "",
    val explanation: String = "",
    val note: String = "",
)

/** The proposal as YAML, with everything that is not part of the contract as comments, also when it has several lines. */
fun patchText(patch: ContractPatch): String =
    listOf("Proposed contract update for ${patch.operations.joinToString()}", patch.explanation, patch.note).filter { it.isNotBlank() }
        .flatMap { it.lines() }.joinToString("\n") { "# $it".trimEnd() } + "\n\n${patch.patchYaml.trimEnd()}\n"

/** What a draft says at each operation it changes. The key is empty for a change that belongs to no operation. */
fun draftMessages(preview: DraftPreview): Map<String, String> {
    val used = preview.consumers.flatMap { it.calls }.groupingBy { it.operation }.eachCount()
    return preview.items.filter { it.severity != Severity.SAFE }.groupBy { it.operation.orEmpty() }.mapValues { (operation, items) ->
        val calls = used[operation]?.let { " Used by $it consumer call${if (it == 1) "" else "s"}." }.orEmpty()
        "Uncommitted change${if (operation.isEmpty()) "" else " to $operation"}: ${items.joinToString(" ") { it.message }}$calls"
    }
}

/** The page that shows what a draft would break. */
fun draftPage(preview: DraftPreview, name: String): String = buildString {
    fun rows(rows: List<String>) { if (rows.isNotEmpty()) append("<ul>").append(rows.joinToString("") { "<li>$it</li>" }).append("</ul>\n") }
    append("<h2>${escape(name)}: not committed</h2>\n<p>${escape(draftSummary(preview, name))}</p>\n")
    rows(preview.items.map { "<b>${it.severity.word}</b> ${it.operation?.ifEmpty { null }?.let { o -> "<code>${escape(o)}</code> " }.orEmpty()}${escape(it.message)}" })
    for (consumer in preview.consumers) {
        append("<h3>${escape(consumer.projectId)}</h3>\n")
        if (consumer.calls.isEmpty()) append(if (consumer.callCount == null) "<p><i>Its code is not indexed yet.</i></p>\n" else "<p><i>No call reaches the changed operations.</i></p>\n")
        rows(consumer.calls.map { "<code>${escape(it.file)}:${it.line ?: "?"}</code> ${escape(it.symbol)} <code>${escape(it.request)}</code>" })
    }
}

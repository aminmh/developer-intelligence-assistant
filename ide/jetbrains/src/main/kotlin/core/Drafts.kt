/** Contract drafts and generated client code: shapes and texts (no IDE APIs). */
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

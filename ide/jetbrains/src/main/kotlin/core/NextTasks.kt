/** The next tasks that DIA suggests to the token's owner after a merge: what to tell, and where the link leads (no IDE APIs). */
package io.github.aminmh.developerassistant.core

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import java.net.URLEncoder

/** One row of `GET /api/ide/next-tasks`. */
@Serializable
data class NextTask(
    @SerialName("project_id") val projectId: String,
    @SerialName("next_id") val nextId: String,
    @SerialName("issue_key") val issueKey: String,
    val title: String,
    val reason: String = "",
    val merge: String? = null,
)

@Serializable
internal data class NextTasks(val tasks: List<NextTask> = emptyList())

private val SPACES = Regex("\\s+")

fun nextTaskText(task: NextTask): String =
    "${task.merge?.ifEmpty { null }?.let { "“$it” was merged. " }.orEmpty()}Your next task could be ${task.issueKey}: ${task.title}. ${task.reason}"
        .replace(SPACES, " ").trim()

/** The page where the developer takes or skips the task; an editor token can do neither. */
fun nextTaskLink(server: String, task: NextTask): String? {
    val base = server.trim().trimEnd('/')
    if (!base.startsWith("http://", ignoreCase = true) && !base.startsWith("https://", ignoreCase = true)) return null
    return "$base/?tab=planning&panel=mine&project=${URLEncoder.encode(task.projectId, Charsets.UTF_8).replace("+", "%20")}"
}

/** Each task is told once. [known] afterwards holds the listed tasks only, so it cannot grow without end. */
class NextTaskNews(val tell: List<NextTask>, val known: List<String>)

fun nextTaskNews(listed: List<NextTask>, known: Collection<String>) = NextTaskNews(listed.filter { it.nextId !in known }, listed.map { it.nextId })

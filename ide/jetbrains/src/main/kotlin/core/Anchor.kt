/**
 * Where a request or operation named by the server sits in the developer's current text (no IDE APIs).
 *
 * The server's line numbers come from the last indexed revision, and the file may have been edited since. The request is
 * looked for on the reported line, then on the nearest line that holds its path. All results are zero-based.
 */
package io.github.aminmh.developerassistant.core

data class Anchor(val line: Int, val startColumn: Int, val endColumn: Int, val exact: Boolean)

private val METHOD = Regex("^[A-Z]+\\s+")
private val PARAMETER = Regex("\\$\\{[^}]*}|\\{[^}]*}|:[A-Za-z_]\\w*")
private val HOST = Regex("^https?://[^/]+")
private val LINE_END = Regex("\r?\n")

/** Literal parts of a request path that should appear in source, the longest first: it is the most specific. */
fun pathNeedles(request: String): List<String> = request.replace(METHOD, "").trim().split(PARAMETER)
    .map { it.replace(HOST, "") }
    .filter { part -> part.count { it !in "/?&=" } >= 2 }
    .distinct().sortedByDescending { it.length }

fun anchorRequest(text: String, reportedLine: Int?, request: String): Anchor? {
    val lines = text.split(LINE_END)
    val needles = pathNeedles(request)
    fun at(line: Int, exact: Boolean): Anchor? = lines.getOrNull(line)?.let { content ->
        needles.firstNotNullOfOrNull { needle ->
            content.indexOf(needle).takeIf { it >= 0 }?.let { Anchor(line, it, it + needle.length, exact) }
        }
    }
    val reported = ((reportedLine ?: 1) - 1).coerceIn(0, lines.size - 1)
    return at(reported, true) ?: (1 until lines.size).firstNotNullOfOrNull { at(reported - it, false) ?: at(reported + it, false) }
}

/** The line that declares an operation (`GET /pets/{id}`) in a YAML or JSON contract: the method, else the path, else null. */
fun operationLine(text: String, operation: String): Int? {
    val (method, path) = Regex("^([A-Za-z]+)\\s+(\\S+)$").find(operation.trim())?.destructured ?: return null
    val lines = text.split(LINE_END)
    fun depth(line: String) = line.length - line.trimStart().length
    val pathKey = Regex("^\\s*[\"']?${Regex.escape(path)}[\"']?\\s*:")
    val pathLine = lines.indexOfFirst { pathKey.containsMatchIn(it) }
    if (pathLine < 0) return null
    val methodKey = Regex("^\\s*[\"']?$method[\"']?\\s*:", RegexOption.IGNORE_CASE)
    for (index in pathLine + 1 until lines.size) {
        val line = lines[index]
        if (line.isBlank()) continue
        // Leaving the path's block ends the search; JSON is usually indented the same way.
        if (depth(line) <= depth(lines[pathLine]) && !line.matches(Regex("^\\s*[}\\]],?\\s*$"))) break
        if (methodKey.containsMatchIn(line)) return index
    }
    return pathLine
}

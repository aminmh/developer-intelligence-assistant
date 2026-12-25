package io.github.aminmh.developerassistant.ui

import com.intellij.codeInsight.daemon.impl.HighlightInfo
import com.intellij.lang.annotation.HighlightSeverity
import com.intellij.openapi.components.service
import com.intellij.testFramework.fixtures.BasePlatformTestCase
import io.github.aminmh.developerassistant.core.Mark
import io.github.aminmh.developerassistant.core.MarkLevel

class AffectedCallInspectionTest : BasePlatformTestCase() {
    override fun setUp() {
        super.setUp()
        myFixture.enableInspections(AffectedCallInspection())
    }

    override fun tearDown() {
        try { project.service<AffectedLines>().show(emptyList()) } finally { super.tearDown() }
    }

    private fun mark(line: Int?, level: MarkLevel, request: String? = "GET /api/pets/\${id}", message: String = "Pets API changed") =
        Mark("web", myFixture.file.name, line, request, level, message, "ce_1", "GET /api/pets/{id}")

    private fun show(vararg marks: Mark) = project.service<AffectedLines>().show(marks.map { AffectedLines.Placed(listOf(myFixture.file.virtualFile.parent), it) })

    private fun ours(): List<HighlightInfo> = myFixture.doHighlighting().filter { it.description.orEmpty().contains("Pets API") }

    private fun marksIn(name: String, text: String) {
        myFixture.configureByText(name, text)
        show(mark(1, MarkLevel.BREAKING))
        val info = ours().single()
        assertEquals("$name: ${info.severity}", HighlightSeverity.ERROR, info.severity)
        assertEquals(name, "/api/pets/", text.substring(info.startOffset, info.endOffset))
        assertTrue(name, info.description.endsWith("(location re-found after local edits)"))
        project.service<AffectedLines>().show(emptyList())
        assertEmpty(ours())
    }

    fun `test a call is marked in TypeScript, PHP, Vue and plain text, until the change is gone`() {
        marksIn("pets.ts", "import x from 'x';\n\nexport const pet = (id: string) => fetch(`/api/pets/\${id}`);\n")
        marksIn("Pets.php", "<html>\n<?php\n\$pet = \$client->get(\"/api/pets/{\$id}\");\n?>\n</html>\n")
        marksIn("Pet.vue", "<template><p>pet</p></template>\n<script setup lang=\"ts\">\nconst pet = await fetch(`/api/pets/\${1}`)\n</script>\n")
        marksIn("notes.txt", "first\ncurl /api/pets/1\n")
    }

    fun `test levels, a handler line, and the first line when the request is gone`() {
        myFixture.configureByText("pets.ts", "const first = 1;\n    const second = 2;\nfetch('/api/pets/1');\n")
        show(mark(2, MarkLevel.RISKY, request = null, message = "Pets API handler"), mark(3, MarkLevel.INFO, message = "Pets API review"),
            mark(9, MarkLevel.RISKY, request = "GET /api/owners", message = "Pets API gone"))
        val text = myFixture.editor.document.text
        assertEquals(setOf(
            Triple("Pets API handler", HighlightSeverity.WARNING, "const second = 2;"),
            Triple("Pets API review", HighlightSeverity.WEAK_WARNING, "/api/pets/"),
            Triple("Pets API gone", HighlightSeverity.WARNING, "const first = 1;"),
        ), ours().map { Triple(it.description, it.severity, text.substring(it.startOffset, it.endOffset)) }.toSet())
    }

    fun `test an edit that is not saved moves the mark`() {
        myFixture.configureByText("pets.ts", "<caret>fetch('/api/pets/1');\n")
        show(mark(1, MarkLevel.BREAKING))
        assertEquals(0, myFixture.editor.document.getLineNumber(ours().single().startOffset))
        myFixture.type("\n\n\n")
        assertEquals(3, myFixture.editor.document.getLineNumber(ours().single().startOffset))
    }

    fun `test text from the server is shown as text`() {
        myFixture.configureByText("pets.ts", "fetch('/api/pets/1');\n")
        show(mark(1, MarkLevel.BREAKING, message = "Pets API <a href='http://bad.example'>open</a> #ref"))
        val info = ours().single()
        assertTrue(info.description, info.description.contains("<a href='http://bad.example'>open</a> # ref"))
        assertFalse(info.toolTip, info.toolTip!!.contains("<a href='http://bad"))
    }
}

package io.github.aminmh.developerassistant.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ChangePageTest {
    private val event = ChangeEvent(seq = 1, eventId = "ce_1", consumerProjectId = "web", maxSeverity = Severity.BREAKING)

    @Test
    fun `every text from the server is escaped`() {
        val bad = "<img src=x onerror=1>&\"'"
        val item = ChangeItem(message = bad, pointer = bad)
        val call = ImpactCall(file = bad, symbol = bad, request = bad)
        val full = event.copy(consumerProjectId = bad, lane = bad, origin = Origin(author = bad, branch = bad, subject = bad, pushedBy = "x$bad", committedAt = bad), items = listOf(item))
        val detail = EventDetail(full, contract = Contract(name = bad), notes = listOf(bad), staleMocks = listOf(StaleMock(file = bad, problem = bad)),
            entries = listOf(ImpactEntry(operation = bad, items = listOf(item), calls = listOf(call), handler = Handler(bad, 1))))
        for (page in listOf(changePage(full, detail, bad), changePage(full.copy(kind = EventKind.USAGE), detail), changePage(full.copy(headline = listOf(item)), null, failure = bad))) {
            assertFalse(page, "<img" in page)
            assertTrue(page, "&lt;img" in page)
        }
    }

    @Test
    fun `what is announced`() {
        fun asks(event: ChangeEvent, threshold: Severity = Severity.RISKY, drafts: Boolean = true, branches: Boolean = false) = shouldNotify(event, threshold, drafts, branches)
        assertTrue(asks(event))
        assertFalse(asks(event.copy(acknowledged = true)))
        assertFalse(asks(event.copy(maxSeverity = Severity.RISKY, review = Review.PENDING)))
        assertTrue(asks(event.copy(review = Review.PENDING)))
        assertFalse(asks(event.copy(maxSeverity = Severity.SAFE)))
        assertFalse(asks(event.copy(kind = EventKind.DRAFT), threshold = Severity.BREAKING))
        assertFalse(asks(event.copy(kind = EventKind.DRAFT), drafts = false))
        assertFalse(asks(event.copy(lane = "x")))
        assertTrue(asks(event.copy(lane = "x"), branches = true))
    }

    @Test
    fun `tokens and addresses are checked before they are used`() {
        val token = "ide_${"0".repeat(24)}.${"a".repeat(43)}"
        assertTrue(isIdeToken(token))
        for (bad in listOf("", "$token ", "x$token", "mcp_${token.drop(4)}")) assertFalse(isIdeToken(bad))
        for (good in listOf("http://localhost:3000", "https://dia.example/base/")) assertNull(good, addressProblem(good))
        for (bad in listOf("", "localhost:3000", "ftp://a.example", "http://", "https://me:pw@a.example", "http://a b")) assertNotNull(bad, addressProblem(bad))
        assertEquals("https://a.example/x", withoutCredentials("https://u@a.example/x"))
    }
}

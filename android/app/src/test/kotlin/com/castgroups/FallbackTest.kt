package com.castgroups

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Test

/** LAN URL first, tailnet URL second (CAST-8rs771). Needs tools/mock_server.py, like [ApiTest]. */
class FallbackTest {
    private val url = System.getProperty("mock.url").orEmpty()
    private val dead = "http://127.0.0.1:1"
    private val dead2 = "http://127.0.0.1:2"

    private fun api(server: String, tailnet: String, token: String = "test") = Api(ServerConfig(server, token, tailnet), 1000, 3000)

    @Before fun reset() {
        Api.lastGood = null
    }

    @Test fun urlsOrderAndCleanup() {
        assertEquals(listOf("http://lan", "https://ts:8447"), ServerConfig("http://lan/", "t", " https://ts:8447/ ").urls)
        assertEquals(listOf("http://lan"), ServerConfig("http://lan", "t", "").urls)
        assertEquals(listOf("http://lan"), ServerConfig("http://lan", "t", "http://lan/").urls)
    }

    @Test fun lanFirstWhenBothAnswer() {
        assumeTrue(url.isNotEmpty())
        val a = api(url, "$url/")  // same server twice collapses to one URL
        a.state()
        assertEquals(url, a.answeredBy)
    }

    @Test fun fallsBackToTailnetWhenLanUnreachable() {
        assumeTrue(url.isNotEmpty())
        val a = api(dead, url)
        assertTrue(a.state().speakers.isNotEmpty())
        assertEquals(url, a.answeredBy)
    }

    @Test fun rememberedUrlIsTriedFirstNextTime() {
        assumeTrue(url.isNotEmpty())
        api(dead, url).state()
        assertEquals(url, Api.lastGood)
        // The next Api (the widget makes one per tap) goes straight to the URL that answered.
        val b = api(dead, url)
        b.state()
        assertEquals(url, b.answeredBy)
        // When that one stops answering, the LAN URL is tried again.
        Api.lastGood = dead2
        val c = api(url, dead2)
        c.state()
        assertEquals(url, c.answeredBy)
    }

    @Test fun httpErrorDoesNotFallBack() {
        assumeTrue(url.isNotEmpty())
        try {
            api(url, dead, token = "wrong").state()
            fail("expected 401")
        } catch (e: ApiError.Unauthorized) {
        }
    }

    @Test fun bothUnreachable() {
        try {
            api(dead, dead2).state()
            fail("expected unreachable")
        } catch (e: ApiError.Unreachable) {
        }
    }
}

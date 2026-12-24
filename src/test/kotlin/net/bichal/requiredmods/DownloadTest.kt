package net.bichal.requiredmods

import com.sun.net.httpserver.HttpServer
import org.junit.jupiter.api.AfterEach
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.io.TempDir
import java.io.File
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.util.Properties
import kotlin.concurrent.thread

class DownloadTest {

    @TempDir
    lateinit var folder: File

    private val content = ByteArray(200_000) { it.toByte() }
    private val sha256 = java.security.MessageDigest.getInstance("SHA-256").digest(content).joinToString("") { "%02x".format(it) }
    private val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
        createContext("/file") { it.sendResponseHeaders(200, 0); it.responseBody.use { body -> body.write(content) } }
        createContext("/moved") { it.responseHeaders.add("Location", "/file/demo.jar"); it.sendResponseHeaders(302, -1); it.close() }
        createContext("/gone") { it.sendResponseHeaders(404, -1); it.close() }
        start()
    }

    @AfterEach
    fun stop() = server.stop(0)

    private fun mod(path: String, size: Int = content.size, sha256: String = this.sha256, port: Int = server.address.port): RequiredMod {
        val list = Properties()
        mapOf("name" to "Demo", "version" to "1", "range" to "*", "page" to "", "size" to "$size", "sha256" to sha256,
            "url" to "http://127.0.0.1:$port$path/demo.jar").forEach { (key, value) -> list["demo.$key"] = value }
        return RequiredMod.read(list, "").single()
    }

    private fun run(mod: RequiredMod): Download = Download(mod).apply { run(folder.resolve("mods").toPath()) }

    private fun files() = folder.resolve("mods").list().orEmpty().toList()

    @Test
    fun `the file arrives whole, also from where the address sends to`() {
        val download = run(mod("/moved"))
        assertEquals("" to Download.State.DONE, download.problem() to download.state())
        assertEquals(100, download.percent())
        assertEquals(listOf("demo.jar"), files())
        assertEquals(content.toList(), folder.resolve("mods/demo.jar").readBytes().toList())
    }

    @Test
    fun `each system has its file, and the others the one for all`() {
        val list = Properties()
        for (build in listOf("demo", "demo.windows", "demo.linux")) {
            list["$build.url"] = "https://example.com/$build.jar"
            list["$build.size"] = "1"
            list["$build.sha256"] = build
        }
        list["demo.name"] = "Demo"
        val expected = mapOf("Windows 11" to "demo.windows", "Linux" to "demo.linux", "Mac OS X" to "demo", "FreeBSD" to "demo", "" to "demo")
        for ((os, build) in expected) {
            val mod = RequiredMod.read(list, os).single()
            assertEquals(Triple("demo", "$build.jar", build), Triple(mod.id, mod.file(), mod.sha256))
        }
    }

    @Test
    fun `nothing is left of what is not the file`() {
        for ((mod, problem) in listOf(
            mod("/gone") to "HTTP 404",
            mod("/file", sha256 = "0".repeat(64)) to "not the file it should be",
            mod("/file", size = 1000) to "not the file it should be", // stops soon after, however much there is
        )) {
            failsWith(problem, mod)
        }
    }

    @Test
    fun `half a file is none`() = ServerSocket(0, 1, InetAddress.getLoopbackAddress()).use { half ->
        thread {
            half.accept().use {
                it.getInputStream().bufferedReader().lineSequence().first(String::isEmpty) // the request
                it.getOutputStream().write("HTTP/1.1 200 OK\r\nContent-Length: ${content.size}\r\n\r\n".toByteArray() + content.copyOf(1000))
            }
        }
        failsWith("Premature EOF", mod("/file", port = half.localPort))
    }

    private fun failsWith(problem: String, mod: RequiredMod) {
        val download = run(mod)
        assertEquals(Download.State.FAILED to problem, download.state() to download.problem())
        assertEquals(emptyList<String>(), files())
    }
}

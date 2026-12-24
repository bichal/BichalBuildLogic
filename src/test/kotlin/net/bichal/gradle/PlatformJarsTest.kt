package net.bichal.gradle

import org.gradle.testfixtures.ProjectBuilder
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.io.TempDir
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.OutputStream
import java.util.zip.ZipEntry
import java.util.zip.ZipFile
import java.util.zip.ZipOutputStream

class PlatformJarsTest {

    @Test
    fun `natives of other systems`() {
        val entries = listOf("natives", "natives/", "natives/linux-x86_64/libdemo.so", "natives/windows-x86_64/demo.dll", "assets/natives.json")
        assertEquals(entries - "natives/windows-x86_64/demo.dll", entries.filterNot { PlatformJars.isForeign(it, "linux") })
        assertEquals(listOf("assets/natives.json"), entries.filterNot { PlatformJars.isForeign(it, "java") })
    }

    @Test
    fun `the mods inside a jar lose them too, and nothing else`(@TempDir directory: File) {
        val inside = listOf("META-INF/MANIFEST.MF", "natives/linux-x86_64/libdemo.so", "natives/windows-x86_64/demo.dll", "Demo.class")
        val jar = directory.resolve("mod.jar")
        zip(jar.outputStream(), mapOf(
            "META-INF/jarjar/metadata.json" to "{}".toByteArray(),
            "META-INF/jarjar/demo.jar" to ByteArrayOutputStream().also { out -> zip(out, inside.associateWith { it.toByteArray() }) }.toByteArray(),
            "assets/other.jar" to ByteArray(0),
        ))
        for ((platform, left) in mapOf("windows" to inside - inside[1], "java" to inside - inside[1] - inside[2])) {
            val output = directory.resolve(platform)
            ProjectBuilder.builder().withProjectDir(directory).build().tasks
                .register("embeddedJars", EmbeddedJarsTask::class.java).get().apply {
                    this.jar.set(jar)
                    this.platform.set(platform)
                    this.output.set(output)
                    write()
                }
            assertEquals(listOf("demo.jar"), output.walk().filter { it.isFile }.map { it.name }.toList())
            ZipFile(output.resolve("META-INF/jarjar/demo.jar")).use { zip ->
                assertEquals(left, zip.entries().toList().map { it.name })
                left.forEach { assertEquals(it, zip.getInputStream(zip.getEntry(it)).readBytes().decodeToString()) }
            }
        }
    }

    private fun zip(target: OutputStream, entries: Map<String, ByteArray>) = ZipOutputStream(target).use { out ->
        entries.forEach { (name, content) ->
            out.putNextEntry(ZipEntry(name))
            out.write(content)
            out.closeEntry()
        }
    }
}

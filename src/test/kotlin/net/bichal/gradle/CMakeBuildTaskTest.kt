package net.bichal.gradle

import org.gradle.api.GradleException
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertThrows
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.io.TempDir
import java.io.File

class CMakeBuildTaskTest {

    @TempDir
    lateinit var build: File

    private fun library(path: String): File =
        File(build, path).apply { parentFile.mkdirs(); writeText("") }

    @Test
    fun `finds the library wherever the generator put it`() {
        val single = library("src/libx.so")
        assertEquals(single, CMakeBuildTask.builtLibrary(build, "libx.so", "Release"))
    }

    @Test
    fun `takes the configuration that was built`() {
        library("Debug/x.dll")
        val release = library("Release/x.dll")
        assertEquals(release, CMakeBuildTask.builtLibrary(build, "x.dll", "Release"))
    }

    @Test
    fun `none or several is an error`() {
        assertThrows(GradleException::class.java) { CMakeBuildTask.builtLibrary(build, "x.dll", "Release") }
        library("a/x.dll")
        library("b/x.dll")
        assertThrows(GradleException::class.java) { CMakeBuildTask.builtLibrary(build, "x.dll", "Release") }
    }
}

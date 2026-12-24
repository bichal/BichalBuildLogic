package net.bichal.gradle

import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.io.TempDir
import java.io.File

class RequiredModsTest {

    private val values = mapOf("net.bichal.requiredmods" to "com.example.demo.requiredmods", "@mod_id@" to "demo", "@mod_name@" to "Demo Mod")

    @Test
    fun `the code goes in the package of the mod`() {
        for ((loader, minecraft) in listOf("neoforge" to "26.1", "fabric" to "26.1", "neoforge" to "1.20.1")) {
            val sources = RequiredMods.templates(loader, minecraft, values)
            assertTrue("com/example/demo/requiredmods/Loader.java" in sources)
            for ((path, text) in sources) {
                assertTrue(text.startsWith("package com.example.demo.requiredmods;"), path)
                assertFalse("net.bichal" in text || "@mod" in text || "//?" in text, path)
            }
            assertEquals(minecraft == "1.20.1", "net.minecraftforge" in sources.getValue("com/example/demo/requiredmods/Loader.java"))
            assertTrue("\"demo\"" in sources.getValue("com/example/demo/requiredmods/RequiredMods.java"))
        }
    }

    @Test
    fun `every text in every language`() {
        val keys = RequiredMods.languages().values.map { Regex("\"(required_mods[^\"]*)\":").findAll(it).map { key -> key.groupValues[1] }.toList() }
        assertEquals(1, keys.toSet().size)
        val screen = RequiredMods.templates("fabric", "26.1", values).getValue("com/example/demo/requiredmods/RequiredModsScreen.java")
        val used = Regex("text\\(([^)]*?)[,)]").findAll(screen).flatMap { call -> Regex("\"([a-z.]+)\"").findAll(call.groupValues[1]).map { it.groupValues[1] } }.toSet()
        assertEquals(keys[0].map { it.removePrefix("required_mods.") }.toSet(), used)
    }

    @Test
    fun `the files are known by their hashes`(@TempDir folder: File) {
        val jar = folder.resolve("celeris.jar").apply { writeText("abc") }
        val abc = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        val values = mapOf("name" to "Celeris", "url" to "https://example.com/celeris-1+1.21.1.jar")
        val complete = mapOf("celeris.name" to "Celeris", "celeris.url" to values["url"], "celeris.size" to "3", "celeris.sha256" to abc)
        assertEquals(complete, RequiredMods.describe("celeris", values, jar, null))

        val platforms = folder.resolve("files.properties")
        platforms.writeText(PlatformJars.properties(PlatformJars.describe("windows", jar) + PlatformJars.describe("java", jar)))
        assertEquals("java.sha256=$abc\njava.size=3\nwindows.sha256=$abc\nwindows.size=3\n", platforms.readText())
        assertEquals(complete + mapOf("celeris.windows.url" to "https://example.com/celeris-1+1.21.1-windows.jar",
            "celeris.windows.size" to "3", "celeris.windows.sha256" to abc), RequiredMods.describe("celeris", values, jar, platforms))
    }
}

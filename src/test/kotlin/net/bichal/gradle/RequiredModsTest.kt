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
        for (loader in listOf("neoforge", "fabric")) {
            val sources = RequiredMods.templates(loader, values)
            assertTrue("com/example/demo/requiredmods/Loader.java" in sources)
            for ((path, text) in sources) {
                assertTrue(text.startsWith("package com.example.demo.requiredmods;"), path)
                assertFalse("net.bichal" in text || "@mod" in text, path)
            }
            assertTrue("\"demo\"" in sources.getValue("com/example/demo/requiredmods/RequiredMods.java"))
        }
    }

    @Test
    fun `every text in every language`() {
        val keys = RequiredMods.languages().values.map { Regex("\"(required_mods[^\"]*)\":").findAll(it).map { key -> key.groupValues[1] }.toList() }
        assertEquals(1, keys.toSet().size)
        val screen = RequiredMods.templates("fabric", values).getValue("com/example/demo/requiredmods/RequiredModsScreen.java")
        val used = Regex("text\\(([^)]*?)[,)]").findAll(screen).flatMap { call -> Regex("\"([a-z.]+)\"").findAll(call.groupValues[1]).map { it.groupValues[1] } }.toSet()
        assertEquals(keys[0].map { it.removePrefix("required_mods.") }.toSet(), used)
    }

    @Test
    fun `the file is known by its hash`(@TempDir folder: File) {
        val jar = folder.resolve("celeris.jar").apply { writeText("abc") }
        assertEquals("""
            celeris.name=Celeris
            celeris.sha256=ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad
            celeris.size=3
        """.trimIndent() + "\n", RequiredMods.list(listOf("celeris"), listOf(jar), mapOf("celeris.name" to "Celeris")))
    }
}

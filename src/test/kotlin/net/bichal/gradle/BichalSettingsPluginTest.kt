package net.bichal.gradle

import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertThrows
import org.junit.jupiter.api.Test

class BichalSettingsPluginTest {

    private val both = listOf("neoforge", "fabric")

    private fun nodes(
        versions: List<String>, declared: List<String> = both, requested: List<String>? = null,
        fabricOnly: Set<String> = emptySet(), kept: Set<String> = setOf("1.21.1"),
    ): List<String> = BichalSettingsPlugin.nodes(versions, declared, requested, fabricOnly, kept).keys.toList()

    private fun stonecutter(vararg entries: Pair<String, String>) = TomlBlockReader.Table(listOf("stonecutter"), mapOf(*entries))

    @Test
    fun `a node per version and loader`() {
        assertEquals(listOf("1.21.1", "1.21.1-fabric", "26.1", "26.1-fabric"), nodes(listOf("1.21.1", "26.1")))
        assertEquals(listOf("1.21.1", "26.1"), nodes(listOf("1.21.1", "26.1"), declared = listOf("neoforge")))
        assertEquals(mapOf("26.1" to "26.1", "26.1-fabric" to "26.1"),
            BichalSettingsPlugin.nodes(listOf("26.1"), both, null, emptySet(), emptySet()))
    }

    @Test
    fun `one loader only, and what Stonecutter needs`() {
        assertEquals(listOf("1.21.1", "1.21.1-fabric", "26.1-fabric"), nodes(listOf("1.21.1", "26.1"), requested = listOf("fabric")))
        assertEquals(listOf("1.21.1", "1.21.1-fabric", "26.1", "26.1-fabric"),
            nodes(listOf("1.21.1", "26.1"), requested = listOf("fabric"), kept = setOf("1.21.1", "26.1")), "active and vcs")
        assertEquals(listOf("1.21.1", "26.1", "26.1-fabric"),
            nodes(listOf("1.21.1", "26.1"), requested = listOf("neoforge"), kept = setOf("1.21.1", "26.1-fabric")), "a Fabric node active")
    }

    @Test
    fun `versions without NeoForge have no plain node, active or not`() {
        assertEquals(listOf("1.21.6-fabric", "1.21.10", "1.21.10-fabric"),
            nodes(listOf("1.21.6", "1.21.10"), fabricOnly = setOf("1.21.6"), kept = setOf("1.21.6-fabric")))
    }

    @Test
    fun `which versions those are`() {
        val versions = listOf("1.21.6", "1.21.10")
        assertEquals(emptySet<String>(), BichalDiagnostics.fabricOnlyVersions(stonecutter(), versions))
        assertEquals(setOf("1.21.6"), BichalDiagnostics.fabricOnlyVersions(
            stonecutter("loaders" to "[\"neoforge\", \"fabric\"]", "fabric_only" to "[\"1.21.6\"]"), versions))
        assertEquals(versions.toSet(), BichalDiagnostics.fabricOnlyVersions(stonecutter("loaders" to "[\"fabric\"]"), versions))
        assertThrows(IllegalStateException::class.java) { BichalDiagnostics.loaders(stonecutter("loaders" to "[\"forge\"]")) }
    }
}

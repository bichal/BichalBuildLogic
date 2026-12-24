package net.bichal.gradle

import org.gradle.api.GradleException
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Assertions.assertThrows
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.io.TempDir
import java.io.File

class ModPackagingTest {

    @Test
    fun `maven ranges as Fabric version predicates`() {
        assertEquals(">=1.21 <1.21.7", ModPackaging.fabricRange("[1.21,1.21.7)"))
        assertEquals(">1.21 <=1.21.7", ModPackaging.fabricRange("(1.21,1.21.7]"))
        assertEquals("1.21.11", ModPackaging.fabricRange("[1.21.11]"))
        assertEquals(">=0.2.1", ModPackaging.fabricRange("[0.2.1,)"))
        assertEquals("*", ModPackaging.fabricRange("*"))
    }

    @Test
    fun `an alpha or beta says so in the list of mods`(@TempDir directory: File) {
        val tables = TomlBlockReader.parse(directory.resolve("mod.toml").apply { writeText("[trial_warnings]\nbeta = \"Can have bugs.\"\n") })
        assertEquals("BETA: Can have bugs.", ModPackaging.trialWarning("1.0.0-beta.2", tables))
        assertNull(ModPackaging.trialWarning("1.0.0", tables))
        assertThrows(GradleException::class.java) { ModPackaging.trialWarning("1.0.0-alpha.1", tables) }
    }

    @Test
    fun `NeoForge metadata as the versions before 1_20_5 read it`() {
        val neoForge = ModPackaging.LegacyMetadata(forge = false)
        val forge = ModPackaging.LegacyMetadata(forge = true)
        assertEquals("type = \"required\"\nmandatory = true", neoForge.line("type = \"required\""))
        assertEquals("type = \"optional\"\nmandatory = false", forge.line("type = \"optional\""))
        assertEquals("modId = \"neoforge\"", neoForge.line("modId = \"neoforge\""))
        assertEquals("modId = \"forge\"", forge.line("modId = \"neoforge\""))
        assertEquals("modId = \"celeris\"", forge.line("modId = \"celeris\""))
        assertThrows(GradleException::class.java) { forge.line("type = \"discouraged\"") }
    }

    @Test
    fun `only Forge needs the metadata of a pack`() {
        assertNull(ModPackaging.LegacyMetadata(forge = false).packMetadata("Shiny"))
        assertEquals("""{"pack": {"description": "Resources of Shiny", "pack_format": 15}}""",
            ModPackaging.LegacyMetadata(forge = true).packMetadata("Shiny"))
    }
}

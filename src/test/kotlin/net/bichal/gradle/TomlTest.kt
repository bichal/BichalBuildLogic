package net.bichal.gradle

import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Assertions.assertThrows
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.io.TempDir
import java.io.File

class TomlTest {

    @TempDir
    lateinit var dir: File

    private fun parse(text: String): List<TomlBlockReader.Table> =
        TomlBlockReader.parse(File(dir, "test.toml").apply { writeText(text) })

    private fun value(text: String, key: String = "k"): String? =
        TomlBlockReader.find(parse("[t]\n$text"), "t")?.entries?.get(key)

    @Test
    fun `reads values without their quotes and comments`() {
        assertEquals("1.21.1", value("""k = "1.21.1"  # the oldest"""))
        assertEquals("a # b", value("""k = "a # b" # c"""))
        assertEquals("C:\\dir", value("""k = 'C:\dir'"""))
        assertEquals("16", value("k = 16 # a power of two"))
        assertEquals("true", value("k=true"))
    }

    @Test
    fun `reads an array over several lines`() {
        val raw = value(
            """
            k = [
              "a",   # the first
              "b, c", 'd',
              # none here
              "e]",
            ]
            """.trimIndent()
        )
        assertEquals(listOf("a", "b, c", "d", "e]"), TomlBlockReader.parseList(raw))
    }

    @Test
    fun `lists may be empty, missing or of bare values`() {
        assertEquals(emptyList<String>(), TomlBlockReader.parseList("[]"))
        assertEquals(emptyList<String>(), TomlBlockReader.parseList(null))
        assertEquals(listOf("1", "2"), TomlBlockReader.parseList("[1, 2]"))
    }

    @Test
    fun `headers may have quoted segments and comments`() {
        val tables = parse("[stonecutter.profiles.\"1.21.1\"] # odd\nk = 1\n[\"26.1\"]\nk = 2\n")
        assertEquals("1", TomlBlockReader.find(tables, "stonecutter", "profiles", "1.21.1")?.entries?.get("k"))
        assertEquals("2", TomlBlockReader.find(tables, "26.1")?.entries?.get("k"))
        assertNull(TomlBlockReader.find(tables, "26"))
    }

    @Test
    fun `an array that never closes is an error`() {
        assertThrows(IllegalArgumentException::class.java) { parse("[t]\nk = [\n\"a\",\n[u]\n") }
    }

    private fun merge(common: String, mod: String): String = TomlMerge.merge(common.lines(), mod.lines())

    @Test
    fun `the mod's table replaces the common one`() {
        val merged = merge("[a]\nx = 1\ny = 2\n\n[b]\nz = 3\n", "[a]\nx = 5\n")
        assertEquals("[a]\nx = 5\n[b]\nz = 3\n", merged.replace(Regex("\n+"), "\n"))
    }

    @Test
    fun `version blocks merge key by key, comments with their key`() {
        val merged = merge(
            "[\"1.21.1\"]\nneo = \"21.1\"\nmappings = \"x\"\n",
            "[\"1.21.1\"]\n# ours\nneo = \"21.2\" # newer\ngames = [\n  \"1.21\", # first\n  \"1.21.1\",\n]\n",
        )
        assertEquals(
            "[\"1.21.1\"]\n# ours\nneo = \"21.2\" # newer\nmappings = \"x\"\ngames = [\n  \"1.21\", # first\n  \"1.21.1\",\n]\n",
            merged,
        )
        val block = TomlBlockReader.find(parse(merged), "1.21.1")!!.entries
        assertEquals(listOf("1.21", "1.21.1"), TomlBlockReader.parseList(block["games"]))
        assertEquals("21.2", block["neo"])
    }

    @Test
    fun `a line of an array that looks like a header does not split the table`() {
        val merged = merge("", "[a]\nmatrix = [\n[1, 2],\n]\nk = 1\n")
        assertTrue(merged.contains("matrix = [\n[1, 2],\n]\nk = 1"), merged)
    }

    @Test
    fun `identical content is not written again`() {
        val target = File(dir, "merged.toml")
        assertTrue(TomlMerge.writeIfChanged(target, "a"))
        assertEquals(false, TomlMerge.writeIfChanged(target, "a"))
    }
}

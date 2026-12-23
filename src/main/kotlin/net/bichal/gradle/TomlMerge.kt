package net.bichal.gradle

import java.io.File

/**
 * Merges the build-logic checkout's `common.stonecutter.properties.toml` with the
 * mod's `mod.stonecutter.properties.toml` into `stonecutter.properties.toml`,
 * which Stonecutter and the rest of the build read.
 *
 * Whole tables win: if the mod declares `[key]`, that table replaces the common
 * one entirely (keys are not mixed). That is what lets a mod override
 * `[stonecutter]` or `[legal]`, and its own `[stonecutter.profiles.<name>]`
 * replace a common one with the same name.
 *
 * Minecraft version blocks (`["1.21.1"]`) are the exception: they merge key by
 * key. The common block holds what is the same for every mod (Minecraft and
 * NeoForge builds, Parchment), so all mods share one download per version; the
 * mod's block adds or overrides keys, typically what it claims to support
 * (`minecraft_version_range`, `neo_version_range`, `game_versions`).
 * Lines are kept verbatim, comments included.
 */
object TomlMerge {

    fun merge(common: List<String>, mod: List<String>): String {
        val commonBlocks = splitBlocks(common)
        val modBlocks = splitBlocks(mod)
        val keys = LinkedHashSet<String>().apply {
            addAll(commonBlocks.keys)
            addAll(modBlocks.keys)
        }
        val merged = StringBuilder()
        for (key in keys) {
            val commonBlock = commonBlocks[key]
            val modBlock = modBlocks[key]
            val chosen = when {
                modBlock != null && commonBlock != null && VERSION_HEADER.matches(key) -> mergeKeys(commonBlock, modBlock)
                else -> modBlock ?: commonBlock ?: continue
            }
            chosen.forEach { statement -> statement.lines.forEach { merged.append(it).append('\n') } }
        }
        return merged.toString().trimEnd() + "\n"
    }

    /**
     * Writes [text] to [target] only when it differs: this runs on every Gradle
     * invocation, and rewriting identical content would invalidate the
     * configuration cache and every task that reads the file.
     */
    fun writeIfChanged(target: File, text: String): Boolean {
        if (target.exists() && target.readText() == text) return false
        target.writeText(text)
        return true
    }

    private val VERSION_HEADER = Regex(""""?\d+(\.\d+)+(-[\w.]+)?"?""")

    /** The common block with the mod's keys replacing or added to it (comments travel with their key). */
    private fun mergeKeys(common: List<TomlStatement>, mod: List<TomlStatement>): List<TomlStatement> {
        val result = common.dropLastWhile { it.isBlank() }.toMutableList()
        val comments = mutableListOf<TomlStatement>()
        for (statement in mod.drop(1)) {
            if (statement.key == null) {
                if (!statement.isBlank()) comments += statement
                continue
            }
            val index = result.indexOfFirst { it.key == statement.key }
            if (index >= 0) {
                result[index] = statement
                result.addAll(index, comments.filterNot { it in result })
            } else {
                result += comments
                result += statement
            }
            comments.clear()
        }
        return result + BLANK
    }

    private fun splitBlocks(lines: List<String>): Map<String, List<TomlStatement>> {
        val blocks = LinkedHashMap<String, MutableList<TomlStatement>>()
        var current = ""
        for (statement in TomlStatement.parse(lines)) {
            statement.table?.let { current = it }
            blocks.getOrPut(current) { mutableListOf() } += statement
        }
        if (blocks[""]?.all { it.isBlank() } == true) blocks.remove("")
        return blocks
    }

    private val BLANK = TomlStatement(listOf(""), "")

    private fun TomlStatement.isBlank(): Boolean = lines.all { it.isBlank() }
}

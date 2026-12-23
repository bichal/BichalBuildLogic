package net.bichal.gradle

import java.io.File
import java.io.IOException

/**
 * Reads `[table]` blocks from the already-merged TOML, without touching the
 * Stonecutter extension. Exists because [BichalDiagnostics] runs from
 * `settings.gradle.kts`, before `StonecutterBuildExtension` is available as a
 * project extension, and because tables like `[natives.<name>]` or
 * `[depends_on.<id>]` have to be listed, which Stonecutter's reader does not do.
 *
 * Supports what this build-logic needs: string, bool, number and array values inside
 * `[a.b.c]` or `[a.b."c.d"]` tables with quoted segments, comments and arrays over
 * several lines included (see [TomlStatement]). Not a general-purpose TOML parser.
 */
object TomlBlockReader {

    data class Table(val path: List<String>, val entries: Map<String, String>)

    /** The items of an array: quoted strings, or bare values. */
    private val ITEM = Regex(""""((?:[^"\\]|\\.)*)"|'([^']*)'|([^\s,\[\]]+)""")

    /**
     * Last parse per file, keyed by its text: the build reads the merged TOML from
     * many places per subproject and configuration pass, and the text comparison
     * keeps every read fresh after an edit (unlike Stonecutter's daemon-wide cache).
     */
    private val cache = java.util.concurrent.ConcurrentHashMap<String, Pair<String, List<Table>>>()

    fun parse(file: File): List<Table> {
        if (!file.exists()) return emptyList()
        val lines = readLinesWithRetry(file)
        val text = lines.joinToString("\n")
        val key = file.absolutePath
        cache[key]?.let { (cachedText, tables) -> if (cachedText == text) return tables }
        return parseLines(lines).also { cache[key] = text to it }
    }

    private fun parseLines(lines: List<String>): List<Table> {
        val tables = mutableListOf<Table>()
        var path: List<String>? = null
        var entries = mutableMapOf<String, String>()

        fun flush() {
            path?.let { tables += Table(it, entries) }
        }

        for (statement in TomlStatement.parse(lines)) {
            if (statement.table != null) {
                flush()
                path = splitPath(statement.table)
                entries = mutableMapOf()
            } else if (statement.key != null && statement.value != null) {
                entries[statement.key] = unquote(statement.value)
            }
        }
        flush()
        return tables
    }

    /**
     * Reads [file] with a short retry-with-backoff on [IOException]. This file is
     * `stonecutter.properties.toml`, generated moments earlier by `settings.gradle.kts`
     * in the same Gradle invocation and then re-opened here from a later phase
     * ([ModBuildProperties] during project configuration). Gradle itself guarantees
     * that ordering (settings always fully runs before any project configures), so
     * a failure here isn't an ordering bug -- it's almost always a transient OS-level
     * lock on a just-written file, most commonly on Windows when antivirus real-time
     * scanning briefly opens a freshly created file right after it's closed. That
     * explains the "build fails, immediate re-run succeeds with no changes" pattern:
     * by the second run the lock is long gone. Retrying here for a few hundred
     * milliseconds absorbs that window instead of failing the whole build over it.
     */
    private fun readLinesWithRetry(file: File, attempts: Int = 5, initialDelayMillis: Long = 20): List<String> {
        var delay = initialDelayMillis
        var lastError: IOException? = null
        repeat(attempts) { attempt ->
            try {
                return file.readLines()
            } catch (e: IOException) {
                lastError = e
                if (attempt < attempts - 1) {
                    Thread.sleep(delay)
                    delay *= 2
                }
            }
        }
        throw lastError ?: IOException("Failed reading ${file.path}")
    }

    /** Returns the table whose exact path matches, or null if none does. */
    fun find(tables: List<Table>, vararg path: String): Table? =
        tables.firstOrNull { it.path == path.toList() }

    /**
     * Splits a table header into segments, respecting single or double quotes
     * as in `overrides.tessera."1.21.1"` -> ["overrides", "tessera", "1.21.1"].
     */
    private fun splitPath(header: String): List<String> {
        val segments = mutableListOf<String>()
        val current = StringBuilder()
        var inQuotes = false
        var quoteChar = ' '

        for (c in header) {
            when {
                inQuotes && c == quoteChar -> inQuotes = false
                !inQuotes && (c == '"' || c == '\'') -> {
                    inQuotes = true
                    quoteChar = c
                }
                !inQuotes && c == '.' -> {
                    segments += current.toString()
                    current.clear()
                }
                else -> current.append(c)
            }
        }
        segments += current.toString()
        return segments.map { it.trim() }
    }

    private fun unquote(value: String): String {
        val trimmed = value.trim()
        return when {
            trimmed.startsWith("\"") && trimmed.endsWith("\"") && trimmed.length >= 2 ->
                trimmed.substring(1, trimmed.length - 1)
            trimmed.startsWith("'") && trimmed.endsWith("'") && trimmed.length >= 2 ->
                trimmed.substring(1, trimmed.length - 1)
            else -> trimmed
        }
    }

    /** A raw `["a", "b"]` value as its strings (empty when absent or blank). */
    fun parseList(raw: String?): List<String> =
        ITEM.findAll(raw.orEmpty())
            .map { item -> item.groups.drop(1).firstNotNullOf { it?.value } }
            .filter { it.isNotEmpty() }
            .toList()
}

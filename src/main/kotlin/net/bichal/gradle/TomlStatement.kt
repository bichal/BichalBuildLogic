package net.bichal.gradle

/**
 * One statement of a TOML file with the [lines] it was written on: a `[table]` header, a `key = value`
 * (an array may take several lines), or a blank or comment line. [TomlMerge] keeps the lines, which stay
 * as the author wrote them; [TomlBlockReader] reads [code], the same without comments and on one line.
 *
 * Multi-line strings (`"""`) are the one form of value this does not know.
 */
data class TomlStatement(val lines: List<String>, val code: String) {

    /** `a.b."c.d"` of a `[a.b."c.d"]` header, or null. */
    val table: String? =
        if (code.startsWith("[") && code.endsWith("]")) code.substring(1, code.length - 1).trim() else null

    val key: String? = KEY_VALUE.matchEntire(code)?.groupValues?.get(1)
    val value: String? = KEY_VALUE.matchEntire(code)?.groupValues?.get(2)

    companion object {
        private val KEY_VALUE = Regex("""([A-Za-z0-9_.-]+)\s*=\s*(.+)""")

        fun parse(lines: List<String>): List<TomlStatement> {
            val statements = mutableListOf<TomlStatement>()
            val pending = mutableListOf<String>()
            val code = StringBuilder()
            var depth = 0
            for (line in lines) {
                pending += line
                val (text, opened) = scan(line)
                if (text.isNotEmpty()) {
                    if (code.isNotEmpty()) code.append(' ')
                    code.append(text)
                }
                depth += opened
                if (depth > 0) continue
                statements += TomlStatement(pending.toList(), code.toString())
                pending.clear()
                code.clear()
                depth = 0
            }
            require(pending.isEmpty()) { "TOML value without its closing bracket: ${pending.first().trim()}" }
            return statements
        }

        /** [line] without its comment, trimmed, and how many brackets it leaves open (negative: closes). */
        private fun scan(line: String): Pair<String, Int> {
            var quote: Char? = null
            var depth = 0
            var i = 0
            while (i < line.length) {
                val c = line[i]
                when {
                    quote != null -> when (c) {
                        '\\' -> if (quote == '"') i++
                        quote -> quote = null
                    }
                    c == '"' || c == '\'' -> quote = c
                    c == '[' || c == '{' -> depth++
                    c == ']' || c == '}' -> depth--
                    c == '#' -> return line.substring(0, i).trim() to depth
                }
                i++
            }
            return line.trim() to depth
        }
    }
}

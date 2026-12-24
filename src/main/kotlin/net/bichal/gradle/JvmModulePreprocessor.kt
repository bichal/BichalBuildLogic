package net.bichal.gradle

import java.io.File

/**
 * Minimal standalone preprocessor for `[jvm.modules.*]` source sets (`ffm`,
 * `vector`, ...). These vary by **JDK major version**, not by Minecraft
 * version, so they can't reuse `stonecutterGenerate` directly -- that would
 * re-run the same substitution once per active MC version instead of once
 * per distinct JDK actually in use (today: 21 and 25).
 *
 * Mirrors Stonecutter's own comment-block syntax as closely as possible, so
 * existing blocks in this codebase keep working unchanged. A block opens
 * with a condition line and closes with an end marker; between them sits
 * the "true" branch, optionally followed by an else branch. Two shapes of
 * else are supported, and the shape is decided by whether the else-line
 * itself ends in an opening brace:
 *
 * Long form -- else with an opening brace, an explicit closing marker, any
 * number of lines in either branch. The inactive branch's lines are either
 * each individually prefixed with a plain line-comment marker, or the
 * whole branch is wrapped in a single block comment (opening marker on its
 * own line, closing marker on its own line, single- or multi-line body in
 * between).
 *
 * Short form -- else with no opening brace: exactly the *one* line
 * immediately following is the inactive branch (individually
 * line-commented, or wrapped inline in a block comment on that same
 * line), and the block ends right there -- no closing marker follows.
 * This mirrors Stonecutter's own one-line-else shorthand. Because it's
 * inherently single-line, it must never be used for a multi-line
 * replacement -- use the long form instead.
 *
 * A block with no else at all is also valid: just the opening condition
 * line, the "true" branch, and the closing marker.
 *
 * The condition is evaluated against the numeric JDK major version (21, 25,
 * ...), not a Minecraft version string -- deliberately a different axis from
 * Stonecutter's own MC-version conditions that may also appear (harmlessly
 * inert here) in the same file for MC-version differences, if a module ever
 * needs both.
 *
 * The preprocessor detects which comment style the non-selected branch
 * used and un-wraps it when that branch is the one selected; the
 * non-selected branch is simply dropped, comments and all.
 */
object JvmModulePreprocessor {

    private const val COMPARISON = """(>=|<=|>|<|==)\s*(\d+(?:\.\d+)*)"""
    private val CONDITION = Regex("""^\s*//\?\s*($COMPARISON(?:\s+$COMPARISON)*)\s*\{\s*""")
    // The else-line's own shape decides long form vs. short form: a
    // trailing "{" means long form (explicit "//?}" closes it later); no
    // trailing "{" means short form (exactly the next line is the branch).
    private val ELSE_LONG = Regex("""^\s*//\?}\s*else\s*\{\s*""")
    private val ELSE_SHORT = Regex("""^\s*//\?}\s*else\s*""")
    private val END_LINE = Regex("""^\s*//\?}\s*""")
    // A line consisting of nothing but a "//" line-comment prefix (used to
    // mark every line of an inactive branch individually, Stonecutter-style).
    private val SLASH_SLASH_PREFIX = Regex("""^(\s*)//(.*)$""")

    /**
     * Preprocesses [source] for [version], a JDK's (`21`) or, in the sources of [RequiredMods], Minecraft's
     * (`1.20.4`), returning the transformed text. Lines outside any `//? <op><version> {` block pass through unchanged.
     */
    fun process(source: String, version: String): String {
        val lines = source.lines()
        val out = StringBuilder()
        var i = 0

        while (i < lines.size) {
            val line = lines[i]
            val match = CONDITION.matchEntire(line)
            if (match == null) {
                out.append(line).append('\n')
                i++
                continue
            }

            // Several comparisons have to hold all of them, as in Stonecutter.
            val conditionTrue = Regex(COMPARISON).findAll(match.groupValues[1]).all { comparison ->
                val (op, threshold) = comparison.destructured
                val order = compare(version, threshold)
                when (op) {
                    ">=" -> order >= 0
                    "<=" -> order <= 0
                    ">" -> order > 0
                    "<" -> order < 0
                    "==" -> order == 0
                    else -> error("Unreachable operator '$op'")
                }
            }

            // Collect the "true" branch body up to the else-line (either
            // shape) or a bare "//?}" (no-else form).
            i++
            val trueBranch = mutableListOf<String>()
            while (i < lines.size && !ELSE_LONG.matches(lines[i]) && !ELSE_SHORT.matches(lines[i]) && !END_LINE.matches(lines[i])) {
                trueBranch.add(lines[i])
                i++
            }
            if (i >= lines.size) {
                error("Unterminated //? block (missing '//?}' or '//?} else')")
            }

            val falseBranch = mutableListOf<String>()
            when {
                ELSE_LONG.matches(lines[i]) -> {
                    i++ // consume "//?} else {"
                    while (i < lines.size && !END_LINE.matches(lines[i])) {
                        falseBranch.add(lines[i])
                        i++
                    }
                    if (i >= lines.size) {
                        error("Unterminated //? ... } else { block (missing closing '//?}')")
                    }
                    i++ // consume closing "//?}"
                }
                ELSE_SHORT.matches(lines[i]) -> {
                    i++ // consume "//?} else"
                    if (i >= lines.size) {
                        error("//? ... } else (short form) has no following line to use as its branch")
                    }
                    falseBranch.add(lines[i])
                    i++ // consume that one line; no closing "//?}" for short form
                }
                else -> {
                    // Bare "//?}", no else at all.
                    i++
                }
            }

            val selected = if (conditionTrue) trueBranch else falseBranch
            out.append(unwrapBranch(selected).joinToString("\n"))
            if (selected.isNotEmpty()) out.append('\n')
        }

        return out.toString()
    }

    /** Number by number; one that is not there is 0. */
    private fun compare(one: String, other: String): Int {
        val (a, b) = listOf(one, other).map { version -> version.split('.').map(String::toInt) }
        return (0 until maxOf(a.size, b.size)).map { a.getOrElse(it) { 0 }.compareTo(b.getOrElse(it) { 0 }) }.firstOrNull { it != 0 } ?: 0
    }

    /**
     * Un-comments a selected branch, auto-detecting which of the two
     * supported inert-comment styles it used:
     *   - one block comment and nothing else, on one line or several, or
     *   - every line individually prefixed with `//`.
     * A branch with live (uncommented) code -- the active branch is often
     * written live -- is returned unchanged, whatever comments it has.
     */
    private fun unwrapBranch(branch: List<String>): List<String> {
        unwrapBlockComment(branch)?.let { return it }

        // Every non-blank line individually "//"-prefixed -> strip one
        // leading "//" from each (preserving any indentation before it).
        val nonBlank = branch.filter { it.isNotBlank() }
        val allSlashPrefixed = nonBlank.isNotEmpty() && nonBlank.all { SLASH_SLASH_PREFIX.matches(it) }
        if (allSlashPrefixed) {
            return branch.map { l ->
                val m = SLASH_SLASH_PREFIX.matchEntire(l) ?: return@map l
                val (indent, rest) = m.destructured
                // Drop one optional space right after the "//" too, matching
                // how these lines are normally authored ("// code" -> "code").
                indent + rest.removePrefix(" ")
            }
        }

        return branch
    }

    /** The content of [branch] when all of it is one block comment (a Javadoc comment is not commented-out code). */
    private fun unwrapBlockComment(branch: List<String>): List<String>? {
        val text = branch.joinToString("\n")
        val open = text.indexOfFirst { !it.isWhitespace() }
        if (open < 0 || !text.startsWith("/*", open) || text.startsWith("/**", open)) return null
        val close = text.indexOf("*/", open + 2)
        if (close < 0 || text.substring(close + 2).isNotBlank()) return null
        val indent = text.substring(0, open)
        val content = text.substring(open + 2, close)
        if (branch.size == 1) return listOf(indent + content.trim())
        return (indent + content).lines()
            .dropWhile { it.isBlank() }
            .dropLastWhile { it.isBlank() }
    }

    /**
     * Preprocesses every `.java` file under [srcDir] into [outDir] for
     * [javaMajor], preserving relative paths. [outDir] is cleared first so
     * stale generated files never linger after a source file is removed.
     */
    fun processDirectory(srcDir: File, outDir: File, javaMajor: Int) {
        outDir.deleteRecursively()
        outDir.mkdirs()
        srcDir.walkTopDown().filter { it.isFile }.forEach { file ->
            val relative = file.relativeTo(srcDir)
            val target = File(outDir, relative.path)
            target.parentFile.mkdirs()
            if (file.extension == "java") {
                target.writeText(process(file.readText(), javaMajor.toString()))
            } else {
                file.copyTo(target, overwrite = true)
            }
        }
    }
}

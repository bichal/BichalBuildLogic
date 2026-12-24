package net.bichal.gradle

import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertThrows
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.io.TempDir
import java.io.File

class JvmModulePreprocessorTest {

    private fun process(source: String, java: Int): String =
        JvmModulePreprocessor.process(source.trimIndent(), java.toString()).trimEnd('\n')

    @Test
    fun `chooses a branch by JDK and uncomments it`() {
        val source = """
            a();
            //? >=22 {
            /*newer();*/
            //?} else {
            older();
            //?}
            b();
        """
        assertEquals("a();\nnewer();\nb();", process(source, 25))
        assertEquals("a();\nolder();\nb();", process(source, 21))
    }

    @Test
    fun `uncomments a block over several lines and lines of their own`() {
        val source = """
            //? >=22 {
            /*
            one();
                two();
            */
            //?} else {
            // three();
            //     four();
            //?}
        """
        assertEquals("one();\n    two();", process(source, 25))
        assertEquals("three();\n    four();", process(source, 21))
    }

    @Test
    fun `the short form takes one line`() {
        val source = """
            //? >=22 {
            newer();
            //?} else
            /*older();*/
            after();
        """
        assertEquals("newer();\nafter();", process(source, 25))
        assertEquals("older();\nafter();", process(source, 21))
    }

    @Test
    fun `comments inside live code stay`() {
        for (line in listOf(
            "call(/* size */ 4);", "/* first */ call(); /* last */", "/** What it does. */", "call(); // why",
        )) {
            assertEquals(line, process("//? >=21 {\n$line\n//?}", 21))
        }
        assertEquals(
            "/* first */\ncall();\n/* last */",
            process("//? >=21 {\n/* first */\ncall();\n/* last */\n//?}", 21),
        )
    }

    @Test
    fun `an unclosed block is an error`() {
        assertThrows(IllegalStateException::class.java) { process("//? >=21 {\na();", 21) }
    }

    @Test
    fun `removes the output of a source that is gone`(@TempDir dir: File) {
        val sources = File(dir, "src").apply { mkdirs() }
        val output = File(dir, "out")
        File(sources, "A.java").writeText("class A {}")
        JvmModulePreprocessor.processDirectory(sources, output, 21)
        assertTrue(File(output, "A.java").isFile)
        File(sources, "A.java").delete()
        JvmModulePreprocessor.processDirectory(sources, output, 21)
        assertFalse(File(output, "A.java").exists())
    }

    @Test
    fun `versions of Minecraft are compared number by number`() {
        fun has(condition: String, version: String) =
            "yes" in JvmModulePreprocessor.process("//? $condition {\nyes\n//?}", version)
        for ((condition, version) in listOf("<1.20.2" to "1.20.1", ">=1.20.5" to "1.21", ">=1.20.5" to "26.1", "==1.21" to "1.21.0", "<1.21.10" to "1.21.9", ">=1.20.2 <1.20.5" to "1.20.4")) {
            assertTrue(has(condition, version), "$version $condition")
        }
        assertFalse(has("<1.20.2", "1.20.2"))
        assertFalse(has(">=1.21.10", "1.21.1"))
        assertFalse(has(">=1.20.2 <1.20.5", "1.20.1") || has(">=1.20.2 <1.20.5", "1.20.6"))
    }
}

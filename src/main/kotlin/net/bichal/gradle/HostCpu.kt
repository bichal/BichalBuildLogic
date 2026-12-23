package net.bichal.gradle

import org.gradle.api.provider.ValueSource
import org.gradle.api.provider.ValueSourceParameters
import java.io.File

/**
 * The CPU features a native library may choose its code by, as an input of the tests that run it. A ValueSource,
 * so that only this value is a configuration input: the rest of /proc/cpuinfo, like clock speeds, changes on
 * every read. Where there is no /proc/cpuinfo the machine's own processor name stands in for the features.
 */
abstract class HostCpu : ValueSource<String, ValueSourceParameters.None> {

    override fun obtain(): String {
        val cpuinfo = File("/proc/cpuinfo")
        val features = if (cpuinfo.isFile) {
            cpuinfo.useLines { lines -> lines.firstOrNull { it.startsWith("flags") || it.startsWith("Features") } }
                .orEmpty().substringAfter(':').trim().split(' ').filter { it in FEATURES }.sorted().joinToString(",")
        } else {
            System.getenv("PROCESSOR_IDENTIFIER").orEmpty()
        }
        return "${System.getProperty("os.name")}/${System.getProperty("os.arch")} $features".trim()
    }

    private companion object {
        val FEATURES = setOf(
            "sse4_1", "avx2", "fma", "bmi2", "avx512f", "avx512bw", "avx512dq", "avx512vl", "asimd", "sve",
        )
    }
}

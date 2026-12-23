package net.bichal.gradle

import org.gradle.api.Project
import javax.inject.Inject

/** `bichalMod` in a mod's build script: its properties, from the merged TOML. */
open class BichalModExtension @Inject constructor(
    val props: ModBuildProperties,
) {
    fun req(project: Project, key: String): String = props.req(project, key)
    fun optional(project: Project, key: String, default: String = ""): String = props.optional(project, key, default)
}

import net.bichal.gradle.gameRuns

// bichal-build-logic's bichal.neoforge-mod: dependencies, resources, legal files,
// natives, buildAndCollect. Only what is specific to {{name}} belongs here.
plugins {
    id("bichal.neoforge-mod")
}

neoForge { gameRuns(project) }

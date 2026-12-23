# Bichal Build Logic

What the NeoForge and Fabric mods of bichal share, in one repository: the Gradle build, the licenses, the CI pipeline,
the release publisher and the files every mod repository carries. Change something here once and every mod gets it.

**[Documentation](docs/wiki/Home.md)**, also in the [wiki](https://github.com/bichal/BichalBuildLogic/wiki).

## Building a mod that uses it

Clone it next to the mod. Gradle finds it there:

```bash
git clone https://github.com/bichal/BichalBuildLogic.git bichal-build-logic
git clone https://github.com/bichal/Celeris.git
cd Celeris && ./gradlew buildAndCollect
```

Gradle needs Java 25 to run, and downloads the JDK each Minecraft version compiles with.

## Starting a new mod

```bash
cd bichal-build-logic
./bichal new ../Shiny --id shiny     # bichal on Windows
```

[Using it in a mod](docs/wiki/Using-it-in-a-mod.md) explains what that writes.

## Working on it

```bash
./gradlew build
python3 -m unittest discover -b -s tools
python3 -m unittest discover -b -s publishing   # needs markdown-it-py
```

A push to `main` is live in the next local build of every mod. Their CI stays on the commit of their last `bichal sync`.

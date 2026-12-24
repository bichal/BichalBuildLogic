# Checks on real games

Three checks install Minecraft and start it, on its own or with Forge, NeoForge or Fabric. `tools/bichal_game.py` has the
servers. `tools/bichal_launcher.py` has the clients, and puts them together as a launcher does: Mojang's files, and what
the loader's installer makes of them.

## The versions a jar claims

One jar may serve several Minecraft versions: `game_versions` in its `["<version>"]` block. `bichal compat` installs the
server of each one, with the newest version of the jar's loader and the mod's jar, and runs the mod's own check there.
On 1.20.1 it runs twice, on Forge and on NeoForge. The version ranges of the jar are widened first, as they are what is
being checked.

```toml
[compat]
jvm_args = ["-Dvelox.parity=true"]   # makes the mod run its check and stop the server
report = "velox-parity.txt"          # what it writes in the server's directory; the first line ends with PASS
timeout_minutes = 15
server_properties = ["level-type=minecraft\\:flat", "online-mode=false"]
```

It passes if the report does and the game then stops by itself, without a crash. Without `report`, the server only has
to start with the jar and stop cleanly.

A mod of the client runs in a game client instead, and its check closes the game:

```toml
[compat]
side = "client"
jvm_args = ["-Dtessera.selftest=true", "-Xmx2G"]
report = "tessera-selftest.txt"
client_options = ["onboardAccessibility:false", "narrator:0"]   # lines of options.txt
```

*Actions → Mods*, action `compat`, does it for the mods chosen, with a job per build. On your machine, after
`./gradlew buildAndCollect`:

```bash
bichal compat plan --mod .
bichal compat run --mod . --build '<one entry of the plan>'
```

## Can players join?

A network channel that one side *requires* keeps out everybody without the mod. The *Join test* workflow builds Celeris,
Velox and Tessera and joins real servers with real clients: with our mods on either side or both, against games with no
mods and no loader, and on Fabric. It also tries a Celeris that did require its channel, which must be refused: a test
that never fails proves nothing.

`tools/bichal_join.py --scenarios scenarios.json` does it for any other jars. The top of the file explains the format,
and its `suite` has ours.

## How long a tick takes

The *Server performance* workflow times a server full of dropped items with `tick sprint`: without mods, and with Velox on
each of Celeris's physics engines. `tools/bichal_mspt.py` does it on your machine.

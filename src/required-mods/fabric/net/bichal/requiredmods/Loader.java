package net.bichal.requiredmods;

import net.fabricmc.fabric.api.client.event.lifecycle.v1.ClientTickEvents;
import net.fabricmc.fabric.api.client.screen.v1.ScreenEvents;
import net.fabricmc.loader.api.FabricLoader;
import net.fabricmc.loader.api.Version;
import net.fabricmc.loader.api.VersionParsingException;
import net.fabricmc.loader.api.metadata.version.VersionPredicate;

import java.nio.file.Path;

/** What {@link RequiredMods} asks Fabric. */
final class Loader {

    private Loader() {
    }

    static boolean has(RequiredMod mod) {
        Version installed = installed(mod.id());
        try {
            return installed != null && VersionPredicate.parse(mod.range()).test(installed);
        } catch (VersionParsingException e) {
            throw new IllegalStateException(mod.id() + ": " + mod.range(), e);
        }
    }

    /** The version of an installed mod, or null. */
    static String version(String id) {
        Version installed = installed(id);
        return installed == null ? null : installed.getFriendlyString();
    }

    private static Version installed(String id) {
        return FabricLoader.getInstance().getModContainer(id).map(mod -> mod.getMetadata().getVersion()).orElse(null);
    }

    static Path modsFolder() {
        String moved = System.getProperty("fabric.modsFolder"); // some launchers have it elsewhere
        return moved == null ? FabricLoader.getInstance().getGameDir().resolve("mods") : Path.of(moved);
    }

    static void watch(TitleScreenWatch watch) {
        ScreenEvents.AFTER_INIT.register((game, screen, width, height) -> watch.opened(screen));
        ClientTickEvents.END_CLIENT_TICK.register(game -> watch.tick());
    }
}

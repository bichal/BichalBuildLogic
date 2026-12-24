package net.bichal.requiredmods;

import net.neoforged.fml.loading.FMLPaths;
import net.neoforged.fml.loading.LoadingModList;
import net.neoforged.neoforge.client.event.ClientTickEvent;
import net.neoforged.neoforge.client.event.ScreenEvent;
import net.neoforged.neoforge.common.NeoForge;
import org.apache.maven.artifact.versioning.ArtifactVersion;
import org.apache.maven.artifact.versioning.InvalidVersionSpecificationException;
import org.apache.maven.artifact.versioning.VersionRange;

import java.nio.file.Path;

/** What {@link RequiredMods} asks NeoForge. */
final class Loader {

    private Loader() {
    }

    static boolean has(RequiredMod mod) {
        ArtifactVersion installed = installed(mod.id());
        try {
            return installed != null && VersionRange.createFromVersionSpec(mod.range()).containsVersion(installed);
        } catch (InvalidVersionSpecificationException e) {
            throw new IllegalStateException(mod.id() + ": " + mod.range(), e);
        }
    }

    /** The version of an installed mod, or null. */
    static String version(String id) {
        ArtifactVersion installed = installed(id);
        return installed == null ? null : installed.toString();
    }

    private static ArtifactVersion installed(String id) {
        // Not FMLLoader.getCurrentOrNull(), which NeoForge 21.8 and older do not have.
        var file = LoadingModList.get().getModFileById(id);
        return file == null ? null : file.getMods().stream().filter(mod -> mod.getModId().equals(id)).findFirst().orElseThrow().getVersion();
    }

    static Path modsFolder() {
        return FMLPaths.MODSDIR.get();
    }

    static void watch(TitleScreenWatch watch) {
        NeoForge.EVENT_BUS.addListener(ScreenEvent.Init.Post.class, event -> watch.opened(event.getScreen()));
        NeoForge.EVENT_BUS.addListener(ClientTickEvent.Post.class, event -> watch.tick());
    }
}

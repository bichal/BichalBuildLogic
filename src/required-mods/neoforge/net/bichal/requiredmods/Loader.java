package net.bichal.requiredmods;

//? >=1.20.2 {
import net.neoforged.fml.loading.FMLPaths;
import net.neoforged.fml.loading.LoadingModList;
import net.neoforged.neoforge.client.event.ScreenEvent;
import net.neoforged.neoforge.common.NeoForge;
//?} else {
/*
import net.minecraftforge.client.event.ScreenEvent;
import net.minecraftforge.common.MinecraftForge;
import net.minecraftforge.fml.loading.FMLPaths;
import net.minecraftforge.fml.loading.LoadingModList;
*/
//?}
//? >=1.20.5 {
import net.neoforged.neoforge.client.event.ClientTickEvent;
//?}
import org.apache.maven.artifact.versioning.ArtifactVersion;
import org.apache.maven.artifact.versioning.InvalidVersionSpecificationException;
import org.apache.maven.artifact.versioning.VersionRange;

import java.nio.file.Path;

/** What {@link RequiredMods} asks NeoForge, and the Forge it was up to Minecraft 1.20.1. */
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
        //? <1.20.2 {
        /*
        MinecraftForge.EVENT_BUS.addListener((ScreenEvent.Init.Post event) -> watch.opened(event.getScreen()));
        MinecraftForge.EVENT_BUS.addListener((net.minecraftforge.event.TickEvent.ClientTickEvent event) -> watch.tick());
        */
        //?} else {
        NeoForge.EVENT_BUS.addListener(ScreenEvent.Init.Post.class, event -> watch.opened(event.getScreen()));
        //?}
        //? >=1.20.2 <1.20.5 {
        //NeoForge.EVENT_BUS.addListener(net.neoforged.neoforge.event.TickEvent.ClientTickEvent.class, event -> watch.tick());
        //?}
        //? >=1.20.5 {
        NeoForge.EVENT_BUS.addListener(ClientTickEvent.Post.class, event -> watch.tick());
        //?}
    }
}

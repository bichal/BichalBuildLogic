package net.bichal.requiredmods;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.io.IOException;
import java.io.InputStream;
import java.util.List;
import java.util.Properties;

/**
 * The mods this one needs, when they are missing or too old: {@code [depends_on.<id>] offer_download} of the build logic.
 *
 * <p>For the loader they are optional, or it would stop the game before any code of this mod runs. So this mod starts
 * without them, does nothing at all ({@link #offerMissing()}, {@link RequiredModsPlugin}), and says on the title screen
 * what is missing, with a button that downloads it.
 */
public final class RequiredMods {

    static final String MOD_ID = "@mod_id@", MOD_NAME = "@mod_name@";
    static final Logger LOGGER = LoggerFactory.getLogger(MOD_NAME + "/RequiredMods");

    private static final List<RequiredMod> MISSING = read().stream().filter(mod -> !Loader.has(mod)).toList();

    private RequiredMods() {
    }

    /** Whether something is missing. Loads no class of the game's, nor of the missing mods. */
    public static boolean missing() {
        return !MISSING.isEmpty();
    }

    /** What is missing. */
    static List<RequiredMod> list() {
        return MISSING;
    }

    /**
     * For the first line of this mod's entry point: if something is missing, the title screen will say so, and this
     * mod must not start.
     */
    public static boolean offerMissing() {
        if (missing()) {
            LOGGER.warn("{} is off: it needs {}", MOD_NAME, MISSING.stream().map(mod -> mod.name() + " " + mod.version() + " or newer, from " + mod.page()).toList());
            Loader.watch(new TitleScreenWatch());
        }
        return missing();
    }

    private static List<RequiredMod> read() {
        Properties list = new Properties();
        // Named after the mod: on Fabric the files of all mods are in one place.
        try (InputStream in = RequiredMods.class.getResourceAsStream("/META-INF/" + MOD_ID + ".required-mods.properties")) {
            list.load(in);
        } catch (IOException e) {
            throw new IllegalStateException("the jar of " + MOD_NAME + " is damaged", e);
        }
        return RequiredMod.read(list, System.getProperty("os.name", ""));
    }
}

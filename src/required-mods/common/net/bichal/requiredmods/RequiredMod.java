package net.bichal.requiredmods;

import java.util.List;
import java.util.Locale;
import java.util.Properties;

/**
 * A mod this one cannot work without, and where to get it: the build this mod was compiled against, by its hash.
 *
 * @param range  the versions that will do, as the loader writes them
 * @param page   where a player can get it by hand
 * @param url    the file to download: the one for this system if there is one, else the one for all of them
 * @param size   of the file, in bytes
 */
record RequiredMod(String id, String name, String version, String range, String page, String url, long size, String sha256) {

    /** @param os the {@code os.name} of Java */
    static List<RequiredMod> read(Properties from, String os) {
        return from.stringPropertyNames().stream().filter(key -> key.endsWith(".name")).sorted()
                .map(key -> key.substring(0, key.length() - ".name".length()))
                .map(id -> {
                    String forSystem = id + "." + system(os);
                    String build = from.containsKey(forSystem + ".url") ? forSystem : id;
                    return new RequiredMod(id, from.getProperty(id + ".name"), from.getProperty(id + ".version"),
                            from.getProperty(id + ".range"), from.getProperty(id + ".page"), from.getProperty(build + ".url"),
                            Long.parseLong(from.getProperty(build + ".size")), from.getProperty(build + ".sha256"));
                })
                .toList();
    }

    /** As the files are named, or what no file is. */
    private static String system(String os) {
        String name = os.toLowerCase(Locale.ROOT);
        return name.startsWith("windows") ? "windows" : name.startsWith("mac") ? "macos" : name.startsWith("linux") ? "linux" : "unknown";
    }

    /** Name of the file, in the mods folder too. */
    String file() {
        return url.substring(url.lastIndexOf('/') + 1);
    }
}

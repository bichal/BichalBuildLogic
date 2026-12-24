package net.bichal.requiredmods;

import java.util.List;
import java.util.Properties;

/**
 * A mod this one cannot work without, and where to get it: the build this mod was compiled against, by its hash.
 *
 * @param range  the versions that will do, as the loader writes them
 * @param url    the file to download
 * @param page   where a player can get it by hand
 * @param size   of the file, in bytes
 */
record RequiredMod(String id, String name, String version, String range, String file, String url, String page, long size, String sha256) {

    static List<RequiredMod> read(Properties from) {
        return from.stringPropertyNames().stream().filter(key -> key.endsWith(".sha256")).sorted()
                .map(key -> key.substring(0, key.length() - ".sha256".length()))
                .map(id -> new RequiredMod(id, from.getProperty(id + ".name"), from.getProperty(id + ".version"),
                        from.getProperty(id + ".range"), from.getProperty(id + ".file"), from.getProperty(id + ".url"),
                        from.getProperty(id + ".page"), Long.parseLong(from.getProperty(id + ".size")), from.getProperty(id + ".sha256")))
                .toList();
    }
}

package net.bichal.requiredmods;

import net.minecraft.client.gui.screens.Screen;
import net.minecraft.client.gui.screens.TitleScreen;

/**
 * Puts {@link RequiredModsScreen} over the title screen, once. If another mod has such a window there already, after the
 * player closes it.
 */
final class TitleScreenWatch {

    private Screen current;
    private boolean shown;

    void opened(Screen screen) {
        current = screen;
    }

    /** Not from within {@link #opened}, which a screen that is still opening calls. */
    void tick() {
        if (!shown && current instanceof TitleScreen) {
            shown = true;
            RequiredModsScreen.show(new RequiredModsScreen(current));
        }
    }
}

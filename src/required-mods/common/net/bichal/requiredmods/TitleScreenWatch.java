package net.bichal.requiredmods;

import net.minecraft.client.gui.screens.Screen;
import net.minecraft.client.gui.screens.TitleScreen;

/** Puts {@link RequiredModsScreen} over the first title screen. */
final class TitleScreenWatch {

    private Screen title;
    private boolean shown;

    void opened(Screen screen) {
        if (screen instanceof TitleScreen) {
            title = screen;
        }
    }

    /** Not from within {@link #opened}, which a screen that is still opening calls. */
    void tick() {
        if (title != null && !shown) {
            shown = true;
            RequiredModsScreen.show(new RequiredModsScreen(title));
        }
    }
}

package net.bichal.requiredmods;

import net.minecraft.ChatFormatting;
import net.minecraft.client.Minecraft;
import net.minecraft.client.gui.Gui;
import net.minecraft.client.gui.components.Button;
import net.minecraft.client.gui.components.MultiLineTextWidget;
import net.minecraft.client.gui.components.StringWidget;
import net.minecraft.client.gui.components.Tooltip;
import net.minecraft.client.gui.screens.ConfirmLinkScreen;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.network.chat.Component;
import net.minecraft.network.chat.MutableComponent;

import java.net.URI;
import java.util.List;
import java.util.Locale;

/** What is missing, each with a button that puts it in the mods folder and one that opens its page. */
public final class RequiredModsScreen extends Screen {

    private static final int WIDTH = 330, ROW = 28, BUTTON = 90;

    private final Screen parent;
    private final List<RequiredMod> mods = RequiredMods.list();
    private final List<Download> downloads = mods.stream().map(Download::new).toList();
    private final Button[] buttons = new Button[mods.size()];
    private List<Download.State> shown = List.of();

    public RequiredModsScreen(Screen parent) {
        super(text("title", RequiredMods.MOD_NAME));
        this.parent = parent;
    }

    @Override
    protected void init() {
        shown = states();
        boolean done = shown.stream().allMatch(state -> state == Download.State.DONE);
        int left = this.width / 2 - WIDTH / 2;
        MultiLineTextWidget about = new MultiLineTextWidget(text(done ? "done" : "about", RequiredMods.MOD_NAME), this.font).setMaxWidth(WIDTH);
        int y = Math.max(8, (this.height - 62 - about.getHeight() - mods.size() * ROW) / 2);
        line(left, y, WIDTH, Component.empty().append(this.title).withStyle(ChatFormatting.YELLOW));
        about.setPosition(left, y + 16);
        addRenderableWidget(about);
        y += 28 + about.getHeight();
        for (int i = 0; i < mods.size(); i++, y += ROW) {
            row(i, left, y);
        }
        addRenderableWidget((done
                ? Button.builder(text("quit"), button -> this.minecraft.stop())
                : Button.builder(text("skip", RequiredMods.MOD_NAME), button -> onClose()))
                .bounds(this.width / 2 - 100, y + 6, 200, 20)
                .build());
    }

    private void row(int index, int left, int y) {
        RequiredMod mod = mods.get(index);
        Download download = downloads.get(index);
        int wide = WIDTH - 2 * (BUTTON + 4);
        line(left, y + 1, wide, Component.literal(mod.name() + " " + mod.version()));
        String installed = Loader.version(mod.id());
        line(left, y + 11, wide, switch (download.state()) {
            case FAILED -> text("failed", download.problem()).withStyle(ChatFormatting.RED);
            case DONE -> text("downloaded").withStyle(ChatFormatting.GREEN);
            default -> (installed == null ? text("missing") : text("old", installed)).withStyle(ChatFormatting.GRAY);
        });
        buttons[index] = addRenderableWidget(Button.builder(label(download), button -> download.start(Loader.modsFolder()))
                .bounds(left + wide + 4, y, BUTTON, 20)
                .tooltip(Tooltip.create(text("download.tooltip", mod.file(), String.format(Locale.ROOT, "%.1f", mod.size() / 1e6), URI.create(mod.url()).getHost())))
                .build());
        buttons[index].active = canStart(download);
        addRenderableWidget(Button.builder(text("page"), button -> openPage(mod))
                .bounds(left + wide + BUTTON + 8, y, BUTTON, 20)
                .tooltip(Tooltip.create(text("page.tooltip", mod.page())))
                .build());
    }

    private void openPage(RequiredMod mod) {
        //? >=1.21 {
        ConfirmLinkScreen.confirmLinkNow(this, URI.create(mod.page()));
        //?} else {
        /*
        show(new ConfirmLinkScreen(open -> {
            if (open) {
                net.minecraft.Util.getPlatform().openUri(mod.page());
            }
            show(this);
        }, mod.page(), false));
        */
        //?}
    }

    //? <1.20.2 {
    /*
    @Override
    public void render(net.minecraft.client.gui.GuiGraphics graphics, int mouseX, int mouseY, float partialTick) {
        renderBackground(graphics);
        super.render(graphics, mouseX, mouseY, partialTick);
    }
    */
    //?}

    @Override
    public void tick() {
        if (!states().equals(shown)) {
            for (int i = 0; i < mods.size(); i++) {
                Download download = downloads.get(i);
                if (download.state() == Download.State.FAILED) {
                    RequiredMods.LOGGER.warn("{} could not be downloaded from {}: {}", mods.get(i).name(), mods.get(i).url(), download.problem());
                }
            }
            rebuildWidgets();
        }
        for (int i = 0; i < buttons.length; i++) {
            buttons[i].setMessage(label(downloads.get(i)));
        }
    }

    private List<Download.State> states() {
        return downloads.stream().map(Download::state).toList();
    }

    private static boolean canStart(Download download) {
        return download.state() == Download.State.WAITING || download.state() == Download.State.FAILED;
    }

    private static Component label(Download download) {
        return switch (download.state()) {
            case RUNNING -> Component.literal(download.percent() + " %");
            case FAILED -> text("retry");
            default -> text("download");
        };
    }

    /** A line that begins on the left, whichever way this version of the game would align it; the end of one that is too long is in its tooltip. */
    private void line(int x, int y, int wide, Component line) {
        String all = line.getString();
        boolean fits = this.font.width(line) <= wide;
        Component seen = fits ? line : Component.literal(this.font.plainSubstrByWidth(all, wide - this.font.width("...")) + "...").withStyle(line.getStyle());
        StringWidget widget = new StringWidget(x, y, this.font.width(seen), 9, seen, this.font);
        if (!fits) {
            widget.setTooltip(Tooltip.create(line));
        }
        addRenderableWidget(widget);
    }

    private static MutableComponent text(String key, Object... values) {
        return Component.translatable("required_mods." + key, values);
    }

    @Override
    public void onClose() {
        show(this.parent);
    }

    static void show(Screen screen) {
        Minecraft game = Minecraft.getInstance();
        //? >=26.4 {
        /*
        game.gui.setScreen(screen);
        */
        //?} else {
        try {
            game.setScreen(screen);
        } catch (NoSuchMethodError moved) { // from 26.2 on
            try {
                Gui.class.getMethod("setScreen", Screen.class).invoke(game.gui, screen);
            } catch (ReflectiveOperationException e) {
                throw new IllegalStateException("this version of Minecraft shows screens in another way", e);
            }
        }
        //?}
    }
}

"""KeyTock's GTK3 application window and Cinnamon tray integration."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")

from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from .audio import (  # noqa: E402
    AudioEngine,
    AudioError,
    combined_gain,
    random_pitch_factor,
)
from .autostart import is_autostart_enabled, set_autostart  # noqa: E402
from .backends import BackendStatus, EvdevBackend, X11Backend  # noqa: E402
from .config import (  # noqa: E402
    ConfigStore,
    MAX_PITCH,
    MIN_PITCH,
    PRESET_LABELS,
    Settings,
    SoundRefError,
    builtin_ref,
    custom_path_key,
    default_sounds,
    parse_builtin_ref,
    resolve_sound_ref,
    sound_label,
)
from .keys import (  # noqa: E402
    KIND_DESCRIPTIONS,
    KIND_GLYPHS,
    KIND_LABELS,
    KINDS,
)
from .resources import (  # noqa: E402
    APP_ID,
    APP_NAME,
    ICON_64,
    ICON_128,
    ICON_MUTED_64,
    VERSION,
)

logger = logging.getLogger(__name__)

COPY_COMMAND = "sudo usermod -aG input $USER"

# Shared geometry so every slider in the window is exactly the same length and
# the columns in each sound row line up on every row.
SLIDER_WIDTH = 280
SOUND_BUTTON_WIDTH = 200
TEST_BUTTON_WIDTH = 80
ROW_HEIGHT = 60

APP_CSS = b"""
.keytock-scroll,
.keytock-scroll viewport {
    background-color: transparent;
    border: none;
}
.card {
    background-color: @theme_base_color;
    border: 1px solid alpha(@theme_fg_color, 0.12);
    border-radius: 12px;
    box-shadow: 0 1px 2px alpha(#000000, 0.06);
}
.hero-title {
    font-size: 21px;
    font-weight: 700;
}
.hero-subtitle {
    font-size: 10.5pt;
    opacity: 0.65;
}
.section-title {
    font-size: 11pt;
    font-weight: 700;
}
.row-title {
    font-size: 10.5pt;
    font-weight: 600;
}
.row-subtitle {
    font-size: 9pt;
    opacity: 0.62;
}
.muted {
    font-size: 9pt;
    opacity: 0.62;
}
.value-label {
    font-weight: 600;
}
.keycap {
    font-family: monospace;
    font-size: 11pt;
    font-weight: 700;
    min-width: 22px;
    padding: 5px 8px;
    background-color: @theme_bg_color;
    border: 1px solid alpha(@theme_fg_color, 0.16);
    border-bottom-width: 3px;
    border-radius: 7px;
}
.keycap-escape {
    font-size: 9pt;
    min-width: 26px;
}
.sound-button {
    padding: 4px 10px;
    min-height: 28px;
}
.test-button {
    padding: 4px 12px;
    min-height: 28px;
}
.output-col {
    padding: 12px 16px;
}
.output-right {
    border-left: 1px solid alpha(@theme_fg_color, 0.12);
}
.banner {
    padding: 10px 14px;
    border-radius: 10px;
    border: 1px solid alpha(@theme_fg_color, 0.12);
    background-color: alpha(@theme_fg_color, 0.05);
}
.banner-ready {
    background-color: alpha(#16a34a, 0.12);
    border-color: alpha(#16a34a, 0.32);
}
.banner-warn {
    background-color: alpha(#f59e0b, 0.15);
    border-color: alpha(#f59e0b, 0.42);
}
.banner-error {
    background-color: alpha(#dc2626, 0.13);
    border-color: alpha(#dc2626, 0.40);
}
.banner-info {
    background-color: alpha(@theme_fg_color, 0.05);
    border-color: alpha(@theme_fg_color, 0.12);
}
.banner-title {
    font-weight: 700;
}
.banner-detail {
    font-size: 9.5pt;
    opacity: 0.88;
}
"""


@dataclass(frozen=True)
class PlaybackParams:
    enabled: bool
    master: int
    volumes: dict[str, int]
    pitch_range: float


class KeyTockController:
    """Owns the window, tray icon, audio engine, input backend and settings."""

    def __init__(self, app: Gtk.Application, *, start_minimized: bool = False) -> None:
        self.app = app
        self.start_minimized = start_minimized
        self.store = ConfigStore()
        self.settings = self.store.load()
        # The autostart file is the source of truth if it was added or removed.
        self.settings.autostart = is_autostart_enabled()
        self.engine = AudioEngine()
        self.backend = None
        self.indicator = None
        self.tray_available = False
        self.window: Gtk.ApplicationWindow | None = None

        self._quitting = False
        self._shut_down = False
        self._syncing_ui = False
        self._hide_notified = False
        self._save_source: int | None = None
        self._poll_source: int | None = None
        self._sound_menu: Gtk.Menu | None = None
        self._backend_status = BackendStatus("none", "starting")
        self._last_audio_error_seen: str | None = None
        self._samples: dict[str, object] = {}
        self._playback = PlaybackParams(
            enabled=bool(self.settings.enabled),
            master=int(self.settings.master_volume),
            volumes=dict(self.settings.volumes),
            pitch_range=float(self.settings.pitch_range),
        )

        self._sound_labels: dict[str, Gtk.Label] = {}
        self._volume_sliders: dict[str, Gtk.Scale] = {}
        self._volume_labels: dict[str, Gtk.Label] = {}
        self._sound_buttons: dict[str, Gtk.Button] = {}

        self._install_css()
        self._build_window()
        self._create_tray()
        self._load_all_samples()
        self._start_backend()
        self._poll_source = GLib.timeout_add(700, self._poll_audio_error)

        if not self.start_minimized or not self.tray_available:
            self.present_window()

    # ------------------------------------------------------------------
    # Window construction
    # ------------------------------------------------------------------

    def _install_css(self) -> None:
        provider = Gtk.CssProvider()
        try:
            provider.load_from_data(APP_CSS)
        except GLib.Error as exc:  # pragma: no cover - theme/CSS engine issue
            logger.warning("Could not load custom styling: %s", exc)
            return
        screen = Gdk.Screen.get_default()
        if screen is not None:
            Gtk.StyleContext.add_provider_for_screen(
                screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

    def _build_window(self) -> None:
        window = Gtk.ApplicationWindow(application=self.app)
        window.set_title(APP_NAME)
        window.set_default_size(860, 740)
        window.set_size_request(860, 560)
        window.get_style_context().add_class("keytock-main")
        try:
            window.set_icon_from_file(str(ICON_128))
        except GLib.Error:
            pass
        window.connect("delete-event", self._on_delete_event)

        header = Gtk.HeaderBar()
        header.set_show_close_button(True)
        header.set_title(APP_NAME)
        header.set_subtitle("Keyboard sounds")
        window.set_titlebar(header)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_shadow_type(Gtk.ShadowType.NONE)
        scroller.set_hexpand(True)
        scroller.set_vexpand(True)
        scroller.get_style_context().add_class("keytock-scroll")
        window.add(scroller)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        content.set_margin_start(26)
        content.set_margin_end(26)
        content.set_margin_top(18)
        content.set_margin_bottom(18)
        scroller.add(content)

        content.pack_start(self._build_hero(), False, False, 0)

        self.banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.banner.get_style_context().add_class("banner")
        content.pack_start(self.banner, False, False, 0)
        self._render_banner()

        content.pack_start(
            self._build_section_header(
                "Key sounds", "Choose a sound and volume for each kind of key."
            ),
            False, False, 2,
        )
        content.pack_start(self._build_sounds_card(), True, True, 0)

        content.pack_start(
            self._build_section_header(
                "Output & feel", "Master level and how much each press may vary."
            ),
            False, False, 2,
        )
        content.pack_start(self._build_output_card(), True, True, 0)

        footer = self._build_footer()
        content.pack_end(footer, False, False, 2)

        self.window = window

    def _build_hero(self) -> Gtk.Widget:
        hero = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)

        icon = Gtk.Image.new_from_file(str(ICON_64))
        icon.set_valign(Gtk.Align.CENTER)
        hero.pack_start(icon, False, False, 0)

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        text.set_valign(Gtk.Align.CENTER)
        title = Gtk.Label(label=APP_NAME, xalign=0)
        title.get_style_context().add_class("hero-title")
        subtitle = Gtk.Label(label="Give every keystroke a satisfying sound.", xalign=0)
        subtitle.get_style_context().add_class("hero-subtitle")
        text.pack_start(title, False, False, 0)
        text.pack_start(subtitle, False, False, 0)
        hero.pack_start(text, True, True, 0)

        switch_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        switch_box.set_valign(Gtk.Align.CENTER)
        self.enable_label = Gtk.Label(label="Sounds on")
        self.enable_label.get_style_context().add_class("row-title")
        self.enable_switch = Gtk.Switch()
        self.enable_switch.set_active(bool(self.settings.enabled))
        self.enable_switch.set_valign(Gtk.Align.CENTER)
        self.enable_switch.set_tooltip_text("Turn keyboard sounds on or off")
        self.enable_switch.get_accessible().set_name("Sounds on")
        self.enable_switch.connect("notify::active", self._on_enable_switch_changed)
        switch_box.pack_start(self.enable_label, False, False, 0)
        switch_box.pack_start(self.enable_switch, False, False, 0)
        hero.pack_end(switch_box, False, False, 0)
        return hero

    @staticmethod
    def _build_section_header(title_text: str, hint_text: str) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        title = Gtk.Label(label=title_text, xalign=0)
        title.get_style_context().add_class("section-title")
        hint = Gtk.Label(label=hint_text, xalign=1)
        hint.set_hexpand(True)
        hint.set_ellipsize(Pango.EllipsizeMode.END)
        hint.get_style_context().add_class("muted")
        box.pack_start(title, False, False, 0)
        box.pack_end(hint, False, False, 0)
        return box

    def _build_sounds_card(self) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        card.get_style_context().add_class("card")
        for index, kind in enumerate(KINDS):
            if index:
                separator = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
                separator.set_margin_start(16)
                separator.set_margin_end(16)
                separator.set_opacity(0.35)
                card.pack_start(separator, False, False, 0)
            card.pack_start(self._build_sound_row(kind), True, True, 0)
        return card

    @staticmethod
    def _make_slider(minimum: float, maximum: float, step: float, value: float,
                     tooltip: str, accessible_name: str) -> Gtk.Scale:
        """Create a slider with the shared length used everywhere in the window."""
        slider = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, minimum, maximum, step)
        slider.set_draw_value(False)
        slider.set_size_request(SLIDER_WIDTH, -1)
        slider.set_hexpand(False)
        slider.set_halign(Gtk.Align.START)
        slider.set_valign(Gtk.Align.CENTER)
        slider.set_value(value)
        slider.set_tooltip_text(tooltip)
        slider.get_accessible().set_name(accessible_name)
        return slider

    def _build_sound_row(self, kind: str) -> Gtk.Widget:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        row.set_margin_start(16)
        row.set_margin_end(16)
        row.set_margin_top(10)
        row.set_margin_bottom(10)
        row.set_size_request(-1, ROW_HEIGHT)  # identical height on every row

        keycap = Gtk.Label(label=KIND_GLYPHS[kind])
        style = keycap.get_style_context()
        style.add_class("keycap")
        if kind == "escape":
            style.add_class("keycap-escape")
        keycap.set_valign(Gtk.Align.START)
        keycap.set_halign(Gtk.Align.CENTER)
        keycap.set_size_request(44, 34)
        keycap.set_tooltip_text(KIND_DESCRIPTIONS[kind])
        row.pack_start(keycap, False, False, 0)

        text_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        text_col.set_hexpand(True)
        text_col.set_valign(Gtk.Align.CENTER)

        title = Gtk.Label(label=KIND_LABELS[kind], xalign=0)
        title.get_style_context().add_class("row-title")
        title.set_ellipsize(Pango.EllipsizeMode.END)
        desc = Gtk.Label(label=KIND_DESCRIPTIONS[kind], xalign=0)
        desc.get_style_context().add_class("row-subtitle")
        desc.set_ellipsize(Pango.EllipsizeMode.END)
        text_col.pack_start(title, False, False, 0)
        text_col.pack_start(desc, False, False, 0)

        volume_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        volume_row.set_margin_top(3)
        volume_row.set_hexpand(False)
        volume_row.set_halign(Gtk.Align.START)
        volume_icon = Gtk.Image.new_from_icon_name(
            "audio-volume-high-symbolic", Gtk.IconSize.MENU
        )
        volume_icon.set_valign(Gtk.Align.CENTER)
        volume_icon.set_opacity(0.7)
        volume_icon.set_tooltip_text(f"Volume for {KIND_LABELS[kind]}")
        slider = self._make_slider(
            0, 100, 1, int(self.settings.volumes[kind]),
            f"Volume for {KIND_LABELS[kind]}",
            f"{KIND_LABELS[kind]} volume",
        )
        value_label = Gtk.Label(label=f"{int(self.settings.volumes[kind])}%")
        value_label.set_width_chars(4)
        value_label.set_xalign(0.0)
        value_label.set_valign(Gtk.Align.CENTER)
        value_label.get_style_context().add_class("value-label")
        slider.connect(
            "value-changed",
            self._on_kind_volume_changed,
            kind,
            value_label,
        )
        self._volume_sliders[kind] = slider
        self._volume_labels[kind] = value_label
        volume_row.pack_start(volume_icon, False, False, 0)
        volume_row.pack_start(slider, False, False, 0)
        volume_row.pack_start(value_label, False, False, 0)
        text_col.pack_start(volume_row, False, False, 0)

        row.pack_start(text_col, True, True, 0)

        sound_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        sound_box.set_valign(Gtk.Align.START)
        # Explicit hexpand=False stops the expanding label inside the sound
        # button from bubbling up and stealing space from the slider column.
        sound_box.set_hexpand(False)
        sound_box.set_halign(Gtk.Align.END)

        sound_button = Gtk.Button()
        sound_button.get_style_context().add_class("sound-button")
        sound_button.set_size_request(SOUND_BUTTON_WIDTH, 38)
        sound_button.set_hexpand(False)
        sound_button.set_tooltip_text(f"Choose the sound for {KIND_LABELS[kind]}")
        button_content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        label = Gtk.Label()
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.set_width_chars(12)
        label.set_max_width_chars(14)
        label.set_xalign(0)
        label.set_hexpand(True)
        arrow = Gtk.Image.new_from_icon_name("pan-down-symbolic", Gtk.IconSize.MENU)
        arrow.set_opacity(0.7)
        button_content.pack_start(label, True, True, 0)
        button_content.pack_end(arrow, False, False, 0)
        sound_button.add(button_content)
        sound_button.connect("clicked", self._on_sound_button_clicked, kind)
        self._sound_labels[kind] = label
        self._sound_buttons[kind] = sound_button
        self._update_sound_button(kind)
        sound_box.pack_start(sound_button, False, False, 0)

        test_button = Gtk.Button()
        test_button.get_style_context().add_class("test-button")
        test_button.set_size_request(TEST_BUTTON_WIDTH, 38)
        test_button.set_hexpand(False)
        test_button.set_tooltip_text("Play a preview with the current volume and pitch range")
        test_content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        test_content.set_halign(Gtk.Align.CENTER)
        test_content.set_valign(Gtk.Align.CENTER)
        play_icon = Gtk.Image.new_from_icon_name(
            "media-playback-start-symbolic", Gtk.IconSize.MENU
        )
        test_label = Gtk.Label(label="Test")
        test_content.pack_start(play_icon, False, False, 0)
        test_content.pack_start(test_label, False, False, 0)
        test_button.add(test_content)
        test_button.connect("clicked", lambda _button, k=kind: self._preview(k))
        sound_box.pack_start(test_button, False, False, 0)

        row.pack_end(sound_box, False, False, 0)
        return row

    def _build_output_card(self) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        card.get_style_context().add_class("card")
        card.set_homogeneous(True)

        def make_column(right_side: bool) -> tuple[Gtk.Widget, Gtk.Box]:
            column = Gtk.Grid()
            context = column.get_style_context()
            context.add_class("output-col")
            if right_side:
                context.add_class("output-right")
            column.set_hexpand(True)
            column.set_vexpand(True)
            block = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            block.set_size_request(SLIDER_WIDTH, -1)
            block.set_hexpand(False)
            block.set_halign(Gtk.Align.CENTER)
            block.set_valign(Gtk.Align.CENTER)
            return column, block

        # Master volume column
        left_column, left = make_column(False)
        left_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        master_title = Gtk.Label(label="Master volume", xalign=0)
        master_title.get_style_context().add_class("row-title")
        master_title.set_hexpand(True)
        self.master_value_label = Gtk.Label()
        self.master_value_label.set_xalign(1.0)
        self.master_value_label.get_style_context().add_class("value-label")
        left_top.pack_start(master_title, True, True, 0)
        left_top.pack_end(self.master_value_label, False, False, 0)
        self.master_slider = self._make_slider(
            0, 100, 1, int(self.settings.master_volume),
            "Scales every keyboard sound together",
            "Master volume",
        )
        self.master_slider.connect("value-changed", self._on_master_volume_changed)
        master_hint = Gtk.Label(label="Scales every key sound together.", xalign=0)
        master_hint.set_line_wrap(True)
        master_hint.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        master_hint.set_size_request(SLIDER_WIDTH, -1)
        master_hint.get_style_context().add_class("muted")
        left.pack_start(left_top, False, False, 0)
        left.pack_start(self.master_slider, False, False, 0)
        left.pack_start(master_hint, False, False, 0)
        left_column.attach(left, 0, 0, 1, 1)

        # Random pitch column
        right_column, right = make_column(True)
        right_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        pitch_title = Gtk.Label(label="Random pitch range", xalign=0)
        pitch_title.get_style_context().add_class("row-title")
        pitch_title.set_hexpand(True)
        self.pitch_value_label = Gtk.Label()
        self.pitch_value_label.set_xalign(1.0)
        self.pitch_value_label.get_style_context().add_class("value-label")
        right_top.pack_start(pitch_title, True, True, 0)
        right_top.pack_end(self.pitch_value_label, False, False, 0)
        self.pitch_slider = self._make_slider(
            MIN_PITCH, MAX_PITCH, 0.1, float(self.settings.pitch_range),
            "Each key press gets a random pitch within plus or minus this many semitones",
            "Random pitch range in semitones",
        )
        self.pitch_slider.connect("value-changed", self._on_pitch_range_changed)
        self.pitch_hint = Gtk.Label(xalign=0)
        self.pitch_hint.set_line_wrap(True)
        self.pitch_hint.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.pitch_hint.set_size_request(SLIDER_WIDTH, -1)
        self.pitch_hint.get_style_context().add_class("muted")
        right.pack_start(right_top, False, False, 0)
        right.pack_start(self.pitch_slider, False, False, 0)
        right.pack_start(self.pitch_hint, False, False, 0)
        right_column.attach(right, 0, 0, 1, 1)

        self._update_master_label()
        self._update_pitch_label()
        card.pack_start(left_column, True, True, 0)
        card.pack_start(right_column, True, True, 0)
        return card

    def _build_footer(self) -> Gtk.Widget:
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.autostart_check = Gtk.CheckButton(label="Start at login")
        self.autostart_check.set_active(bool(self.settings.autostart))
        self.autostart_check.set_tooltip_text(
            "Launch KeyTock minimized in the tray when you log in"
        )
        self.autostart_check.connect("toggled", self._on_autostart_toggled)

        privacy = Gtk.Label(label="Keys are classified in memory — never logged.")
        privacy.set_hexpand(True)
        privacy.set_ellipsize(Pango.EllipsizeMode.END)
        privacy.set_tooltip_text(
            "KeyTock only asks whether a key is regular, Enter, Space or Escape. "
            "It does not record, save or send what you type."
        )
        privacy.get_style_context().add_class("muted")
        privacy.set_xalign(0.5)

        quit_button = Gtk.Button(label="Quit")
        quit_button.set_tooltip_text("Stop KeyTock completely")
        quit_button.connect("clicked", self._quit)

        footer.pack_start(self.autostart_check, False, False, 0)
        footer.pack_start(privacy, True, True, 0)
        footer.pack_end(quit_button, False, False, 0)
        return footer

    # ------------------------------------------------------------------
    # Tray icon
    # ------------------------------------------------------------------

    def _create_tray(self) -> None:
        Indicator = None
        try:
            gi.require_version("AyatanaAppIndicator3", "0.1")
            from gi.repository import AyatanaAppIndicator3 as Indicator  # type: ignore
        except (ValueError, ImportError):
            try:
                gi.require_version("AppIndicator3", "0.1")
                from gi.repository import AppIndicator3 as Indicator  # type: ignore
            except (ValueError, ImportError):
                Indicator = None
        if Indicator is None:
            logger.info("AppIndicator bindings are not installed; tray icon disabled")
            return

        theme = Gtk.IconTheme.get_default()
        active_in_theme = theme is not None and theme.has_icon("keytock-mono")
        muted_in_theme = theme is not None and theme.has_icon("keytock-mono-muted")
        # The same non-symbolic monochrome tile icon is used for the tray, the
        # desktop entry, the window and the hero header. Its glyph is white on a
        # dark tile, so Cinnamon displays it as-is instead of recoloring it to
        # the panel foreground (which made a black-on-black tray glyph).
        self._tray_icon_active = "keytock-mono" if active_in_theme else str(ICON_64)
        self._tray_icon_muted = (
            "keytock-mono-muted" if muted_in_theme else str(ICON_MUTED_64)
        )
        initial_icon = (
            self._tray_icon_active if self.settings.enabled else self._tray_icon_muted
        )
        try:
            indicator = Indicator.Indicator.new(
                "keytock", initial_icon, Indicator.IndicatorCategory.APPLICATION_STATUS
            )
            indicator.set_title(APP_NAME)
            if hasattr(indicator, "set_icon_full"):
                indicator.set_icon_full(initial_icon, APP_NAME)
            indicator.set_status(Indicator.IndicatorStatus.ACTIVE)

            menu = Gtk.Menu()
            open_item = Gtk.MenuItem(label="Open KeyTock")
            open_item.connect("activate", lambda *_args: self.present_window())
            menu.append(open_item)
            self.tray_open_item = open_item

            self.tray_enabled_item = Gtk.CheckMenuItem(label="Sounds enabled")
            self.tray_enabled_item.set_active(bool(self.settings.enabled))
            self.tray_enabled_item.set_tooltip_text(
                "Quickly pause or resume keyboard sounds from the tray"
            )
            self.tray_enabled_item.connect("toggled", self._on_tray_enabled_toggled)
            menu.append(self.tray_enabled_item)

            menu.append(Gtk.SeparatorMenuItem())
            quit_item = Gtk.MenuItem(label="Quit KeyTock")
            quit_item.connect("activate", self._quit)
            menu.append(quit_item)
            self.tray_quit_item = quit_item
            menu.show_all()

            indicator.set_menu(menu)
            # Keep Python references alive for the lifetime of the indicator.
            self._tray_menu = menu
            self._tray_indicator = indicator
            self.indicator = indicator
            self.tray_available = True
            self._update_tray_icon()
        except Exception as exc:
            logger.warning("Could not create tray icon: %s", exc)
            self.indicator = None
            self.tray_available = False

    def _update_tray_icon(self) -> None:
        """Show the crossed-out icon and a paused tooltip while sounds are off."""
        indicator = self.indicator
        if indicator is None:
            return
        enabled = bool(self.settings.enabled)
        icon = self._tray_icon_active if enabled else self._tray_icon_muted
        description = APP_NAME if enabled else f"{APP_NAME} — sounds paused"
        try:
            if hasattr(indicator, "set_icon_full"):
                indicator.set_icon_full(icon, description)
            elif hasattr(indicator, "set_icon"):
                indicator.set_icon(icon)
        except Exception:
            pass
        try:
            indicator.set_title(APP_NAME if enabled else f"{APP_NAME} — paused")
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Samples, backend and per-key playback
    # ------------------------------------------------------------------

    def _load_samples_for(self, kind: str):
        ref = self.settings.sounds[kind]
        try:
            path = resolve_sound_ref(ref, kind)
            return self.engine.load(path)
        except (SoundRefError, AudioError) as exc:
            fallback = resolve_sound_ref(default_sounds()[kind], kind)
            if ref != default_sounds()[kind]:
                logger.warning(
                    "Sound for %s could not be loaded (%s); using the Mechanical sound.",
                    kind, exc,
                )
            return self.engine.load(fallback)

    def _load_all_samples(self) -> None:
        samples = {}
        for kind in KINDS:
            samples[kind] = self._load_samples_for(kind)
        self._samples = samples

    def _start_backend(self) -> None:
        preference = os.environ.get("KEYTOCK_BACKEND", "").strip().lower()
        session_type = os.environ.get("XDG_SESSION_TYPE", "").strip().lower()
        has_display = bool(os.environ.get("DISPLAY"))

        if preference == "none":
            self._apply_status(BackendStatus(
                "none", "unavailable", (), "Keyboard capture is disabled (KEYTOCK_BACKEND=none)."
            ))
            return
        use_x11 = preference == "x11" or (
            preference != "evdev" and session_type != "wayland" and has_display
        )
        if use_x11:
            backend = X11Backend(self._on_key, self._on_status_from_thread)
        else:
            backend = EvdevBackend(self._on_key, self._on_status_from_thread)
        self.backend = backend
        backend.start()

    def _on_status_from_thread(self, status: BackendStatus) -> None:
        if self._quitting:
            return
        GLib.idle_add(self._apply_status, status)

    def _apply_status(self, status: BackendStatus) -> bool:
        if self._quitting:
            return False
        self._backend_status = status
        self._render_banner()
        return False

    def _update_playback_params(self) -> None:
        self._playback = PlaybackParams(
            enabled=bool(self.settings.enabled),
            master=int(self.settings.master_volume),
            volumes=dict(self.settings.volumes),
            pitch_range=float(self.settings.pitch_range),
        )

    def _on_key(self, kind: str) -> None:
        """Called from the input backend thread for every physical key press."""
        params = self._playback
        if not params.enabled:
            return
        samples = self._samples.get(kind)
        if samples is None:
            return
        gain = combined_gain(params.master, params.volumes.get(kind, 0))
        if gain <= 0.0:
            return
        self.engine.submit(samples, gain, random_pitch_factor(params.pitch_range))

    def _preview(self, kind: str) -> None:
        samples = self._samples.get(kind)
        if samples is None:
            return
        gain = combined_gain(self.settings.master_volume, self.settings.volumes[kind])
        factor = random_pitch_factor(self.settings.pitch_range)
        self.engine.submit(samples, gain, factor)

    # ------------------------------------------------------------------
    # Settings callbacks
    # ------------------------------------------------------------------

    def _queue_save(self) -> None:
        if self._save_source is not None:
            return
        self._save_source = GLib.timeout_add(200, self._flush_save)

    def _flush_save(self) -> bool:
        self._save_source = None
        try:
            self.store.save(self.settings)
        except OSError as exc:
            logger.warning("Could not save settings: %s", exc)
        return False

    def _on_enable_switch_changed(self, switch: Gtk.Switch, _pspec) -> None:
        if self._syncing_ui:
            return
        self._set_enabled(switch.get_active(), source="header")

    def _on_tray_enabled_toggled(self, item: Gtk.CheckMenuItem) -> None:
        if self._syncing_ui:
            return
        self._set_enabled(item.get_active(), source="tray")

    def _set_enabled(self, enabled: bool, *, source: str) -> None:
        enabled = bool(enabled)
        if self._quitting:
            return
        self.settings.enabled = enabled
        self._update_playback_params()
        self._syncing_ui = True
        try:
            if source != "header" and self.enable_switch.get_active() != enabled:
                self.enable_switch.set_active(enabled)
            if source != "tray" and hasattr(self, "tray_enabled_item"):
                if self.tray_enabled_item.get_active() != enabled:
                    self.tray_enabled_item.set_active(enabled)
        finally:
            self._syncing_ui = False
        self._update_tray_icon()
        self._render_banner()
        self._queue_save()

    def _on_kind_volume_changed(self, slider: Gtk.Scale, kind: str,
                                value_label: Gtk.Label) -> None:
        value = max(0, min(100, int(round(slider.get_value()))))
        self.settings.volumes[kind] = value
        value_label.set_text(f"{value}%")
        self._update_playback_params()
        self._queue_save()

    def _on_master_volume_changed(self, slider: Gtk.Scale) -> None:
        value = max(0, min(100, int(round(slider.get_value()))))
        self.settings.master_volume = value
        self._update_master_label()
        self._update_playback_params()
        self._queue_save()

    def _update_master_label(self) -> None:
        value = int(round(float(self.master_slider.get_value())))
        self.master_value_label.set_text(f"{value}%")

    def _on_pitch_range_changed(self, slider: Gtk.Scale) -> None:
        value = round(max(MIN_PITCH, min(MAX_PITCH, float(slider.get_value()))), 1)
        self.settings.pitch_range = value
        self._update_pitch_label()
        self._update_playback_params()
        self._queue_save()

    def _update_pitch_label(self) -> None:
        value = round(float(self.pitch_slider.get_value()), 1)
        if value <= 0.0:
            self.pitch_value_label.set_text("Off")
            self.pitch_hint.set_text("Every press plays at its original pitch.")
        else:
            self.pitch_value_label.set_text(f"± {value:.1f} st")
            self.pitch_hint.set_text("Random shift per press, in semitones.")

    def _on_autostart_toggled(self, check: Gtk.CheckButton) -> None:
        if self._syncing_ui:
            return
        desired = check.get_active()
        try:
            set_autostart(desired)
        except OSError as exc:
            logger.warning("Could not update autostart: %s", exc)
            self._syncing_ui = True
            try:
                check.set_active(not desired)
            finally:
                self._syncing_ui = False
            self._show_error("Could not change start-at-login", str(exc))
            return
        self.settings.autostart = desired
        self._queue_save()

    # ------------------------------------------------------------------
    # Sound selection
    # ------------------------------------------------------------------

    def _update_sound_button(self, kind: str) -> None:
        ref = self.settings.sounds[kind]
        label = self._sound_labels[kind]
        button = self._sound_buttons[kind]
        parsed = parse_builtin_ref(ref)
        if parsed is not None:
            label.set_text(PRESET_LABELS[parsed[0]])
            tooltip = (
                f"Built-in {PRESET_LABELS[parsed[0]]} sound for {KIND_LABELS[kind]}"
            )
        else:
            path = Path(ref).expanduser()
            if path.is_file():
                label.set_text(sound_label(ref))
                tooltip = str(path)
            else:
                label.set_text(f"{sound_label(ref)} (missing)")
                tooltip = (
                    f"{path}\nFile not found — using the built-in Mechanical sound."
                )
        button.set_tooltip_text(tooltip)

    def _on_sound_button_clicked(self, button: Gtk.Button, kind: str) -> None:
        if self._sound_menu is not None:
            try:
                self._sound_menu.destroy()
            except Exception:
                pass
        menu = Gtk.Menu()
        current = self.settings.sounds[kind]
        current_is_custom = parse_builtin_ref(current) is None
        for preset, preset_label in PRESET_LABELS.items():
            ref = builtin_ref(preset, kind)
            prefix = "✓  " if ref == current else "    "
            item = Gtk.MenuItem(label=f"{prefix}{preset_label}")
            item.connect("activate", self._on_builtin_selected, kind, preset)
            menu.append(item)

        saved = list(self.settings.custom_sounds)
        if saved:
            menu.append(Gtk.SeparatorMenuItem())
            heading = Gtk.MenuItem(label="Saved custom sounds")
            heading.set_sensitive(False)
            menu.append(heading)
            name_counts = Counter(Path(ref).expanduser().name or ref for ref in saved)
            for ref in saved:
                path = Path(ref).expanduser()
                name = path.name or ref
                if name_counts[name] > 1:
                    name = f"{name}  ({path.parent.name})"
                if not path.is_file():
                    name = f"{name} (missing)"
                prefix = (
                    "✓  "
                    if current_is_custom and custom_path_key(current) == custom_path_key(ref)
                    else "    "
                )
                item = Gtk.MenuItem(label=f"{prefix}{name}")
                item.set_tooltip_text(str(path))
                item.connect("activate", self._on_saved_custom_selected, kind, ref)
                menu.append(item)

        menu.append(Gtk.SeparatorMenuItem())
        custom_label = "Change audio file…" if current_is_custom else "Choose audio file…"
        custom_item = Gtk.MenuItem(label=f"    {custom_label}")
        custom_item.connect("activate", lambda _item, k=kind: self._choose_custom_sound(k))
        menu.append(custom_item)
        menu.show_all()
        self._sound_menu = menu
        menu.popup_at_widget(button, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, None)

    def _on_builtin_selected(self, _item: Gtk.MenuItem, kind: str, preset: str) -> None:
        ref = builtin_ref(preset, kind)
        if self.settings.sounds[kind] == ref:
            return
        self.settings.sounds[kind] = ref
        self._apply_sound_change(kind)

    def _on_saved_custom_selected(self, _item: Gtk.MenuItem, kind: str, ref: str) -> None:
        current = self.settings.sounds[kind]
        if (parse_builtin_ref(current) is None
                and custom_path_key(current) == custom_path_key(ref)):
            return
        try:
            path = Path(ref).expanduser().resolve()
            self.engine.load(path)
        except (OSError, AudioError) as exc:
            self._show_error(
                "That saved sound is unavailable",
                f"{exc}\n\nUse “Choose audio file…” to locate it again, or pick another sound.",
            )
            return
        absolute = str(path)
        self.settings.sounds[kind] = absolute
        self.settings.remember_custom_sound(absolute)
        self._apply_sound_change(kind)

    def _choose_custom_sound(self, kind: str) -> None:
        chooser = Gtk.FileChooserNative.new(
            f"Choose a sound for {KIND_LABELS[kind]}",
            self.window,
            Gtk.FileChooserAction.OPEN,
            "_Open",
            "_Cancel",
        )
        chooser.set_modal(True)
        audio_filter = Gtk.FileFilter()
        audio_filter.set_name("Audio files")
        audio_filter.add_mime_type("audio/*")
        for pattern in ("*.wav", "*.ogg", "*.oga", "*.mp3", "*.flac", "*.opus",
                        "*.m4a", "*.aac", "*.aiff", "*.aif"):
            audio_filter.add_pattern(pattern)
        chooser.add_filter(audio_filter)

        current = self.settings.sounds[kind]
        start_folder: Path | None = None
        if parse_builtin_ref(current) is None:
            current_path = Path(current).expanduser()
            if current_path.exists():
                start_folder = current_path.parent
        if start_folder is None:
            for saved in self.settings.custom_sounds:
                saved_path = Path(saved).expanduser()
                if saved_path.is_file():
                    start_folder = saved_path.parent
                    break
        if start_folder is not None:
            chooser.set_current_folder(str(start_folder))

        def on_response(dialog, response_id):
            filename = dialog.get_filename() if response_id == Gtk.ResponseType.ACCEPT else None
            dialog.destroy()
            if filename:
                self._apply_custom_sound(kind, filename)

        chooser.connect("response", on_response)
        chooser.show()
        self._file_chooser = chooser

    def _apply_custom_sound(self, kind: str, filename: str) -> None:
        path = Path(filename).expanduser()
        try:
            path = path.resolve()
            self.engine.load(path)
        except (OSError, AudioError) as exc:
            self._show_error(
                "That sound could not be used",
                f"{exc}\n\nTry a WAV, OGG, MP3 or FLAC audio file.",
            )
            return
        absolute = str(path)
        self.settings.sounds[kind] = absolute
        self.settings.remember_custom_sound(absolute)
        self._apply_sound_change(kind)

    def _apply_sound_change(self, kind: str) -> None:
        samples = self._load_samples_for(kind)
        updated = dict(self._samples)
        updated[kind] = samples
        self._samples = updated
        self._update_sound_button(kind)
        self._queue_save()

    # ------------------------------------------------------------------
    # Banner
    # ------------------------------------------------------------------

    def _banner_model(self) -> tuple[str, str, str, str, bool, bool]:
        """Return icon, style, title, detail, detail_is_markup, show_copy."""
        error = self.engine.last_error
        if error:
            return (
                "dialog-error-symbolic", "banner-error",
                "Audio output isn’t available", error, False, False,
            )

        status = self._backend_status
        if status.state == "starting":
            return (
                "dialog-information-symbolic", "banner-info",
                "Starting keyboard listener…", "", False, False,
            )
        if status.state == "permission_denied":
            return (
                "dialog-warning-symbolic", "banner-warn",
                "Keyboard access needs one-time setup",
                f"Run <tt>{COPY_COMMAND}</tt> in a terminal, then log out and back in.",
                True, True,
            )
        if status.state == "unavailable":
            detail = status.message or "No keyboard input device is available."
            return (
                "dialog-warning-symbolic", "banner-warn",
                "Keyboard listener unavailable", detail, False, False,
            )
        if not self.settings.enabled:
            return (
                "media-playback-pause-symbolic", "banner-info",
                "Sounds are paused", "Flip the switch to turn keyboard sounds back on.",
                False, False,
            )
        if status.state == "listening":
            if status.backend == "evdev":
                if len(status.devices) == 1:
                    device_text = status.devices[0]
                else:
                    device_text = f"{len(status.devices)} keyboards"
                return (
                    "object-select-symbolic", "banner-ready",
                    f"Listening to {device_text}", "Ready to play sounds as you type.",
                    False, False,
                )
            return (
                "object-select-symbolic", "banner-ready",
                "Listening via X11", "Ready to play sounds as you type.", False, False,
            )
        if status.state == "stopped":
            return (
                "dialog-information-symbolic", "banner-info",
                "Keyboard listener stopped", "", False, False,
            )
        return (
            "dialog-information-symbolic", "banner-info",
            "Waiting for keyboard input…", "", False, False,
        )

    def _render_banner(self) -> None:
        if not hasattr(self, "banner"):
            return
        icon_name, style_class, title_text, detail_text, is_markup, show_copy = (
            self._banner_model()
        )
        context = self.banner.get_style_context()
        for name in ("banner-ready", "banner-warn", "banner-error", "banner-info"):
            context.remove_class(name)
        context.add_class(style_class)
        for child in self.banner.get_children():
            self.banner.remove(child)

        icon = Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.BUTTON)
        icon.set_valign(Gtk.Align.START)
        icon.set_margin_top(2)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        content.set_hexpand(True)

        title = Gtk.Label(xalign=0)
        title.set_line_wrap(True)
        title.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        title.set_text(title_text)
        title.get_style_context().add_class("banner-title")
        content.pack_start(title, False, False, 0)
        if detail_text:
            detail = Gtk.Label(xalign=0)
            detail.set_line_wrap(True)
            detail.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            detail.set_max_width_chars(64)
            if is_markup:
                detail.set_markup(detail_text)
            else:
                detail.set_text(detail_text)
            detail.get_style_context().add_class("banner-detail")
            content.pack_start(detail, False, False, 0)

        actions = None
        if show_copy:
            actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            actions.set_valign(Gtk.Align.CENTER)
            copy_button = Gtk.Button(label="Copy command")
            copy_button.set_tooltip_text("Copy the command to the clipboard")
            copy_button.connect("clicked", self._on_copy_command)
            actions.pack_start(copy_button, False, False, 0)

        self.banner.pack_start(icon, False, False, 0)
        self.banner.pack_start(content, True, True, 0)
        if actions is not None:
            self.banner.pack_end(actions, False, False, 0)
        self.banner.show_all()

    def _on_copy_command(self, button: Gtk.Button) -> None:
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        clipboard.set_text(COPY_COMMAND, -1)
        clipboard.store()
        try:
            button.set_label("Copied")
        except Exception:
            pass

    def _poll_audio_error(self) -> bool:
        if self._quitting:
            return False
        error = self.engine.last_error
        if error != self._last_audio_error_seen:
            self._last_audio_error_seen = error
            self._render_banner()
        return True

    # ------------------------------------------------------------------
    # Misc UI actions
    # ------------------------------------------------------------------

    def _show_error(self, title: str, detail: str) -> None:
        dialog = Gtk.MessageDialog(
            transient_for=self.window,
            modal=True,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.CLOSE,
            text=title,
        )
        dialog.format_secondary_text(detail)
        dialog.connect("response", lambda d, _r: d.destroy())
        dialog.show()

    def _notify_hidden_once(self) -> None:
        """Tell first-time users where KeyTock went after closing the window."""
        if self._hide_notified:
            return
        self._hide_notified = True
        try:
            notification = Gio.Notification.new("KeyTock is still running")
            notification.set_body(
                "Click the tray icon to pause sounds or quit KeyTock."
            )
            notification.set_icon(Gio.ThemedIcon.new("keytock-mono"))
            self.app.send_notification("keytock-hidden", notification)
        except Exception:
            pass

    def present_window(self) -> None:
        if self._quitting or self.window is None:
            return
        try:
            self.app.withdraw_notification("keytock-hidden")
        except Exception:
            pass
        self.window.show_all()
        self.window.deiconify()
        self.window.present()

    def _on_delete_event(self, *_args) -> bool:
        if self.tray_available and not self._quitting:
            self.window.hide()
            self._notify_hidden_once()
            return True
        self._quit()
        return True

    # ------------------------------------------------------------------
    # Shutdown
    # ------------------------------------------------------------------

    def _quit(self, *_args) -> None:
        if self._quitting:
            return
        self._quitting = True
        self.shutdown()
        self.app.quit()

    def shutdown(self) -> None:
        if self._shut_down:
            return
        self._shut_down = True
        self._quitting = True
        if self._poll_source is not None:
            try:
                GLib.source_remove(self._poll_source)
            except Exception:
                pass
            self._poll_source = None
        if self.backend is not None:
            try:
                self.backend.stop()
            except Exception:
                pass
        if self._save_source is not None:
            try:
                GLib.source_remove(self._save_source)
            except Exception:
                pass
            self._save_source = None
        try:
            self.store.save(self.settings)
        except OSError as exc:
            logger.warning("Could not save settings on exit: %s", exc)
        try:
            self.engine.stop()
        except Exception:
            pass
        if self.indicator is not None:
            try:
                # Drop the tray icon immediately instead of waiting for the bus.
                self.indicator.set_status(
                    type(self.indicator).IndicatorStatus.PASSIVE
                )
            except Exception:
                pass


class KeyTockApplication(Gtk.Application):
    def __init__(self, *, minimized: bool = False) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
        self._start_minimized = minimized
        self.controller: KeyTockController | None = None

    def do_activate(self) -> None:
        if self.controller is None:
            self.controller = KeyTockController(self, start_minimized=self._start_minimized)
        else:
            # A second launch while KeyTock is in the tray brings up the window.
            self.controller.present_window()

    def do_shutdown(self) -> None:
        if self.controller is not None:
            self.controller.shutdown()
        Gtk.Application.do_shutdown(self)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="keytock",
        description="Play satisfying sounds as you type, with separate sounds "
                    "and volumes for regular keys, Space, Enter and Escape.",
    )
    parser.add_argument("--minimized", action="store_true",
                        help="start hidden in the system tray")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    parser.add_argument("--debug", action="store_true", help="enable verbose logging")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
    )
    app = KeyTockApplication(minimized=args.minimized)
    return int(app.run([sys.argv[0]]))


if __name__ == "__main__":
    raise SystemExit(main())

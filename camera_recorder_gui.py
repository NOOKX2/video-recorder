"""
NambRec CamRec - Desktop webcam recorder with a graphical interface.

Built with:
    - tkinter    (GUI framework, comes with Python on Windows)
    - OpenCV     (camera capture + video writing)
    - Pillow     (image handling / rendering frames into the UI)

Run directly:
    python camera_recorder_gui.py

Or build it into a standalone .exe using build_exe.bat.
"""

import os
import re
import sys
import time
import queue
import threading
import functools
import glob
import wave
import shutil
import platform
import subprocess
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, filedialog, messagebox
from datetime import datetime

import cv2
import numpy as np
from PIL import Image, ImageTk, ImageDraw, ImageFont, ImageColor

try:
    import psutil
except Exception:
    psutil = None  # CPU/RAM panel will show "N/A" if psutil isn't available

try:
    import sounddevice as sd
except Exception:
    sd = None  # microphone recording is disabled if sounddevice isn't available

try:
    import noisereduce as nr
except Exception:
    nr = None  # noise reduction is skipped (audio kept as-is) if unavailable


def get_ffmpeg_path():
    """Locate an ffmpeg executable to mux recorded audio+video. Checks for
    one bundled alongside the app (via PyInstaller --add-binary) first, then
    falls back to the portable binary that ships inside imageio-ffmpeg. This
    never tries to download anything at runtime."""
    bundled = resource_path("ffmpeg.exe")
    if os.path.exists(bundled):
        return bundled
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None

# --------------------------------------------------------------------------
# Configuration & palette
# --------------------------------------------------------------------------

APP_NAME = "NambRec"
if sys.platform == "win32":
    CAMERA_BACKEND = cv2.CAP_DSHOW
elif sys.platform == "darwin":
    CAMERA_BACKEND = cv2.CAP_AVFOUNDATION
else:
    CAMERA_BACKEND = cv2.CAP_ANY
OUTPUT_DIR = os.path.join(os.getcwd(), "recordings")
os.makedirs(OUTPUT_DIR, exist_ok=True)

VIDEO_W, VIDEO_H = 780, 460          # preview canvas size
THUMB_W, THUMB_H = 76, 52            # recent-recording thumbnail size
RECENT_W = 316                       # width of the "Recent Recordings" card
HEADER_H = 64                        # header bar height
BOTTOM_H = 224                       # height of the row of bottom cards
ROW_PAD = 3                          # vertical padding of each settings row
MIN_W, MIN_H = 1120, 680             # smallest allowed window

THEMES = {
    "dark": {
        "COLOR_BG": "#0a101c",
        "COLOR_HEADER": "#0a101c",
        "COLOR_HEADER_LINE": "#18223a",
        "COLOR_VIDEO_BG": "#05080f",
        "COLOR_VIDEO_BORDER": "#1d2a44",
        "COLOR_PANEL": "#111a2b",
        "COLOR_PANEL_BORDER": "#1d2940",
        "COLOR_PANEL_ALT": "#0d1524",
        "COLOR_CARD_ITEM": "#172238",
        "COLOR_CARD_ITEM_HOVER": "#1e2c47",
        "COLOR_BORDER": "#26344f",
        "COLOR_TEXT": "#e5ebf5",
        "COLOR_TEXT_MUTED": "#8090ab",
        "COLOR_TEXT_FAINT": "#56647e",
        "COLOR_BRAND_LIGHT": "#5aa2e3",
        "COLOR_TRACK": "#25324a",
        "COLOR_ICON_TILE": "#18263f",
        "COLOR_BTN_SLATE": "#22304a",
        "COLOR_BTN_SLATE_HOVER": "#2c3d5d",
        "COLOR_BTN_NAVY": "#22304a",
        "COLOR_BTN_NAVY_HOVER": "#2c3d5d",
        "COLOR_BTN_FG": "#ffffff",
        "COLOR_PILL": "#111a2b",
        "COLOR_PILL_BORDER": "#1d2940",
        "COLOR_PILL_BTN": "#1c2840",
        "COLOR_PILL_BTN_HOVER": "#26365a",
        "COLOR_TIP_BG": "#e5ebf5",
        "COLOR_TIP_FG": "#0a101c",
    },
    "light": {
        "COLOR_BG": "#eef2f8",
        "COLOR_HEADER": "#ffffff",
        "COLOR_HEADER_LINE": "#dce3ef",
        "COLOR_VIDEO_BG": "#0f172a",
        "COLOR_VIDEO_BORDER": "#cbd5e1",
        "COLOR_PANEL": "#ffffff",
        "COLOR_PANEL_BORDER": "#dce3ef",
        "COLOR_PANEL_ALT": "#f4f7fc",
        "COLOR_CARD_ITEM": "#f1f5fb",
        "COLOR_CARD_ITEM_HOVER": "#e5ecf7",
        "COLOR_BORDER": "#cbd5e1",
        "COLOR_TEXT": "#0f172a",
        "COLOR_TEXT_MUTED": "#64748b",
        "COLOR_TEXT_FAINT": "#94a3b8",
        "COLOR_BRAND_LIGHT": "#2f7cc0",
        "COLOR_TRACK": "#cbd5e1",
        "COLOR_ICON_TILE": "#e8f1fb",
        "COLOR_BTN_SLATE": "#e2e8f0",
        "COLOR_BTN_SLATE_HOVER": "#cbd5e1",
        "COLOR_BTN_NAVY": "#e2e8f0",
        "COLOR_BTN_NAVY_HOVER": "#cbd5e1",
        "COLOR_BTN_FG": "#1e293b",
        "COLOR_PILL": "#f1f5fb",
        "COLOR_PILL_BORDER": "#dce3ef",
        "COLOR_PILL_BTN": "#e2e8f0",
        "COLOR_PILL_BTN_HOVER": "#cbd5e1",
        "COLOR_TIP_BG": "#1e293b",
        "COLOR_TIP_FG": "#ffffff",
    },
}

COLOR_RED = "#ef4444"
COLOR_RED_DARK = "#b91c1c"
COLOR_RED_GLOW = "#fca5a5"
COLOR_AMBER = "#f59e0b"
COLOR_TEXT_LIGHT = "#ffffff"
COLOR_BRAND = "#2f7cc0"              # NambRec logo blue
COLOR_ACCENT_BLUE = COLOR_BRAND
COLOR_ACCENT_DEEP = COLOR_BRAND      # progress bar / slider fill / toggle "on"
COLOR_GREEN = "#22c55e"


def apply_theme(name):
    """Update the module-level COLOR_* palette for 'dark' or 'light' mode."""
    palette = THEMES.get(name, THEMES["dark"])
    globals().update(palette)


apply_theme("dark")

RESOLUTION_PRESETS = {
    "144p":  (256, 144),
    "320p":  (568, 320),
    "480p":  (854, 480),
    "720p":  (1280, 720),
    "1080p": (1920, 1080),
    "4K":    (3840, 2160),
}


def conform_to_16_9(frame, out_w, out_h):
    """Centre-crop a frame to 16:9 and scale it to exactly out_w x out_h.
    Cameras often fall back to a 4:3 mode (e.g. 640x480) for sizes they
    don't support natively, so the raw frame can't be trusted to match."""
    h, w = frame.shape[:2]
    if (w, h) == (out_w, out_h):
        return frame
    target_ratio = out_w / float(out_h)
    if w / float(h) > target_ratio:
        crop_w = int(round(h * target_ratio))
        x0 = (w - crop_w) // 2
        frame = frame[:, x0:x0 + crop_w]
    else:
        crop_h = int(round(w / target_ratio))
        y0 = (h - crop_h) // 2
        frame = frame[y0:y0 + crop_h, :]
    interp = cv2.INTER_AREA if frame.shape[1] > out_w else cv2.INTER_LINEAR
    return cv2.resize(frame, (out_w, out_h), interpolation=interp)

# Recording FPS is auto-detected per camera/resolution (see open_camera),
# rather than fixed per resolution -- this dropdown lets the user *request*
# a target; the camera driver negotiates down to whatever it truly supports.
FPS_OPTIONS = ["Auto (Max)", "30", "60", "120", "144"]

COLOR_TONE_OPTIONS = ["Normal", "Warm", "Cool", "Grayscale", "Sepia", "Vivid"]

# Simple classic-CV background effect (not deep-learning segmentation): the
# user calibrates a clean "empty room" reference frame, and pixels that
# differ from it are treated as foreground. See _apply_background_effect.
BG_MODE_OPTIONS = ["None", "Blur", "Replace Image"]

ICON_FILENAME = "Logo_NambRec.ico"

# (Segoe Fluent Icons / Segoe MDL2 Assets glyph, plain-emoji fallback)
ICON_GLYPHS = {
    "camera":     ("\uE722", "\U0001F4F7"),
    "mic":        ("\uE720", "\U0001F3A4"),
    "resolution": ("\uE740", "\u26F6"),
    "volume":     ("\uE767", "\U0001F50A"),
    "palette":    ("\uE790", "\U0001F3A8"),
    "image":      ("\uE91B", "\U0001F5BC"),
    "face":       ("\uE76E", "\u263A"),
    "folder":     ("\uE8B7", "\U0001F4C1"),
    "settings":   ("\uE713", "\u2699"),
}


def resource_path(relative_path):
    """Resolve a bundled asset path, whether running as a plain script or
    as a PyInstaller --onefile executable (which unpacks to a temp dir)."""
    base_path = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_path, relative_path)


def get_app_dir():
    """Folder the .exe itself lives in (persists after the process exits) --
    NOT the temp extraction dir from resource_path, which gets wiped. Used
    for things the user should be able to find afterwards, like crash logs."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def load_font(size, bold=False):
    """Try to load a nice system font, fall back to the PIL default."""
    if bold:
        candidates = [
            "segoeuib.ttf",
            "arialbd.ttf",
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
            "/System/Library/Fonts/SFNS.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
            "DejaVuSans-Bold.ttf",
        ]
    else:
        candidates = [
            "segoeui.ttf",
            "arial.ttf",
            "/System/Library/Fonts/Supplemental/Arial.ttf",
            "/System/Library/Fonts/SFNS.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
            "DejaVuSans.ttf",
        ]
    for name in candidates:
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    return ImageFont.load_default()


# Fonts for drawing text onto video frames with Pillow (PIL.ImageFont objects).
# These must NEVER be passed to a tkinter widget's `font=` option.
PIL_FONT_TIMER = load_font(22, bold=True)
PIL_FONT_LABEL = load_font(14, bold=True)
PIL_FONT_SMALL = load_font(13)
PIL_FONT_BADGE = load_font(10, bold=True)

# Fonts for tkinter widgets (plain tuples: tkinter accepts these directly).
# These must NEVER be passed to PIL's ImageDraw.text().
if sys.platform == "darwin":
    UI_FONT, _FS = "Helvetica Neue", 3      # macOS Tk renders point sizes smaller than Windows
else:
    UI_FONT, _FS = "Segoe UI", 0
TK_FONT_TITLE = (UI_FONT, 17 + _FS, "bold")
TK_FONT_SUBTITLE = (UI_FONT, 9 + _FS)
TK_FONT_LOGO = (UI_FONT, 18 + _FS, "bold")
TK_FONT_LOGO_SMALL = (UI_FONT, 11 + _FS, "bold")
TK_FONT_CARD_TITLE = (UI_FONT, 11 + _FS, "bold")
TK_FONT_LABEL = (UI_FONT, 13 + _FS, "bold")
TK_FONT_TIMER = (UI_FONT, 15 + _FS, "bold")
TK_FONT_BODY = (UI_FONT, 10 + _FS)
TK_FONT_SMALL = (UI_FONT, 10 + _FS)
TK_FONT_MUTED = (UI_FONT, 9 + _FS)
TK_FONT_TINY = (UI_FONT, 8 + _FS)
TK_FONT_TINY_BOLD = (UI_FONT, 8 + _FS, "bold")


def format_hms(seconds):
    seconds = int(seconds)
    h = seconds // 3600
    m = (seconds % 3600) // 60
    s = seconds % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def open_in_file_explorer(path):
    """Open a folder or reveal a file in the OS file browser (Windows-first)."""
    try:
        if platform.system() == "Windows":
            os.startfile(path)  # type: ignore[attr-defined]
        elif platform.system() == "Darwin":
            subprocess.run(["open", path])
        else:
            subprocess.run(["xdg-open", path])
    except Exception as exc:
        messagebox.showerror(APP_NAME, f"Could not open folder:\n{exc}")


# --------------------------------------------------------------------------
# Custom "modern look" widgets
#
# tkinter has no rounded corners, toggle switches or flat sliders, so these
# small widgets draw them with Pillow (supersampled for smooth edges) onto a
# Canvas. They only change how the app *looks* -- all recording logic lives
# in CamRecApp below.
# --------------------------------------------------------------------------

@functools.lru_cache(maxsize=64)
def rounded_mask(w, h, r):
    """Anti-aliased rounded-rectangle alpha mask (mode 'L'), cached by size."""
    w, h = max(int(w), 2), max(int(h), 2)
    r = max(0, min(int(r), w // 2, h // 2))
    scale = 4 if w * h < 150000 else 2
    mask = Image.new("L", (w * scale, h * scale), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w * scale - 1, h * scale - 1),
                                           radius=r * scale, fill=255)
    return mask.resize((w, h), Image.LANCZOS)


def solid_rounded(w, h, r, fill, outline=None, outline_w=1):
    """RGBA image of a filled rounded rectangle (optionally with an outline)
    on a transparent background, so Tk blends the corners onto whatever is
    behind it."""
    w, h = max(int(w), 2), max(int(h), 2)
    if outline:
        base = Image.new("RGBA", (w, h), ImageColor.getrgb(outline) + (255,))
        base.putalpha(rounded_mask(w, h, r))
        iw, ih = w - 2 * outline_w, h - 2 * outline_w
        if iw > 2 and ih > 2:
            inner = Image.new("RGBA", (iw, ih), ImageColor.getrgb(fill) + (255,))
            inner.putalpha(rounded_mask(iw, ih, max(r - outline_w, 0)))
            base.alpha_composite(inner, (outline_w, outline_w))
        return base
    img = Image.new("RGBA", (w, h), ImageColor.getrgb(fill) + (255,))
    img.putalpha(rounded_mask(w, h, r))
    return img


def draw_pill(draw, x, y, text, font, anchor="lt", dot=None,
              bg=(10, 16, 28, 175), fg=(255, 255, 255, 255), pad_x=12, pad_y=6):
    """Draw a translucent rounded 'pill' with text on a Pillow RGBA drawing
    surface. (x, y) is the pill's corner given by `anchor`: lt / rt / rb."""
    th = getattr(font, "size", 12)
    tw = draw.textlength(text, font=font)
    dot_w = 18 if dot else 0
    w = int(tw + 2 * pad_x + dot_w)
    h = int(th + 2 * pad_y + 2)
    x0 = x - w if anchor[0] == "r" else x
    y0 = y - h if anchor[1] == "b" else y
    draw.rounded_rectangle((x0, y0, x0 + w, y0 + h), radius=h // 2, fill=bg)
    tx = x0 + pad_x
    if dot:
        draw.ellipse((tx, y0 + h / 2 - 5, tx + 10, y0 + h / 2 + 5), fill=dot)
        tx += dot_w
    try:
        draw.text((tx, y0 + h / 2), text, font=font, fill=fg, anchor="lm")
    except Exception:
        draw.text((tx, y0 + pad_y), text, font=font, fill=fg)


class RoundedFrame(tk.Canvas):
    """A card with rounded corners. Put child widgets in `.inner`."""

    def __init__(self, parent, fill, outline=None, outline_w=1, radius=16, **kw):
        super().__init__(parent, bg=parent.cget("bg"), highlightthickness=0, bd=0, **kw)
        self._fill, self._outline, self._ow, self._radius = fill, outline, outline_w, radius
        self._pad = int(radius * 0.3) + 1       # keeps the square inner frame clear of the curved corners
        self._photo = None
        self._bg_item = self.create_image(0, 0, anchor="nw")
        self.inner = tk.Frame(self, bg=fill)
        self._win = self.create_window(self._pad, self._pad, window=self.inner, anchor="nw")
        self.bind("<Configure>", self._on_resize)

    def _on_resize(self, event):
        w, h = event.width, event.height
        if w < 8 or h < 8:
            return
        self._size = (w, h)
        self._paint()
        self.itemconfigure(self._win, width=max(w - 2 * self._pad, 1),
                           height=max(h - 2 * self._pad, 1))

    def _paint(self):
        w, h = getattr(self, "_size", (0, 0))
        if w < 8 or h < 8:
            return
        self._photo = ImageTk.PhotoImage(
            solid_rounded(w, h, self._radius, self._fill, self._outline, self._ow))
        self.itemconfigure(self._bg_item, image=self._photo)

    def set_fill(self, fill, outline=None):
        """Recolour the card (and the plain inner frame) e.g. for hover."""
        if fill == self._fill and outline == self._outline:
            return
        self._fill, self._outline = fill, outline
        self.inner.configure(bg=fill)
        self._paint()

    def fit(self):
        """Shrink-wrap the card around its content (for header pills etc.)."""
        self.inner.update_idletasks()
        self.configure(width=self.inner.winfo_reqwidth() + 2 * self._pad,
                       height=self.inner.winfo_reqheight() + 2 * self._pad)


class RoundButton(tk.Canvas):
    """Flat rounded button with hover colour, optional status dot."""

    def __init__(self, parent, text="", command=None, width=90, height=32, radius=8,
                 fill=None, hover=None, fg=None,
                 font=None, dot=None, bg=None):
        fill = fill or COLOR_BTN_SLATE
        hover = hover or COLOR_BTN_SLATE_HOVER
        fg = fg or COLOR_BTN_FG
        super().__init__(parent, width=width, height=height, bg=bg or parent.cget("bg"),
                         highlightthickness=0, bd=0, cursor="hand2")
        self._bw, self._bh = width, height
        self._command = command
        self._imgs = {
            False: ImageTk.PhotoImage(solid_rounded(width, height, radius, fill)),
            True: ImageTk.PhotoImage(solid_rounded(width, height, radius, hover)),
        }
        self._img_item = self.create_image(0, 0, anchor="nw", image=self._imgs[False])
        text_x = width / 2
        if dot:
            self.create_oval(14, height / 2 - 4, 22, height / 2 + 4, fill=dot, outline="")
            text_x = (width + 22) / 2
        self.create_text(text_x, height / 2, text=text, fill=fg,
                         font=font or TK_FONT_BODY)
        self.bind("<Enter>", lambda e: self.itemconfigure(self._img_item, image=self._imgs[True]))
        self.bind("<Leave>", lambda e: self.itemconfigure(self._img_item, image=self._imgs[False]))
        self.bind("<ButtonRelease-1>", self._on_release)

    def _on_release(self, event):
        if self._command and 0 <= event.x <= self._bw and 0 <= event.y <= self._bh:
            self._command()


class ToggleSwitch(tk.Canvas):
    """iOS-style on/off switch bound to a tk.BooleanVar."""

    def __init__(self, parent, variable, bg=None, width=46, height=26,
                 on_color=None, off_color=None):
        on_color = on_color or COLOR_ACCENT_DEEP
        off_color = off_color or COLOR_TRACK
        super().__init__(parent, width=width, height=height, bg=bg or parent.cget("bg"),
                         highlightthickness=0, bd=0, cursor="hand2")
        self._var = variable
        self._imgs = {}
        s = 4
        for state, color in ((True, on_color), (False, off_color)):
            img = Image.new("RGBA", (width * s, height * s), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            d.rounded_rectangle((0, 0, width * s - 1, height * s - 1),
                                radius=height * s // 2, fill=color)
            m = 3 * s
            kr = (height * s - 2 * m) / 2
            kx = width * s - m - kr if state else m + kr
            ky = height * s / 2
            d.ellipse((kx - kr, ky - kr, kx + kr, ky + kr),
                      fill="#ffffff" if state else "#8a98b2")
            self._imgs[state] = ImageTk.PhotoImage(img.resize((width, height), Image.LANCZOS))
        self._item = self.create_image(0, 0, anchor="nw", image=self._imgs[bool(variable.get())])
        variable.trace_add("write", lambda *_: self._refresh())
        self.bind("<Button-1>", lambda e: variable.set(not variable.get()))

    def _refresh(self):
        try:
            self.itemconfigure(self._item, image=self._imgs[bool(self._var.get())])
        except tk.TclError:
            pass


class FlatSlider(tk.Canvas):
    """Thin slider with a round knob, bound to a tk.DoubleVar."""

    def __init__(self, parent, variable, from_, to, resolution=0.0, bg=None, height=26,
                 accent=None, track=None):
        accent = accent or COLOR_ACCENT_DEEP
        track = track or COLOR_TRACK
        super().__init__(parent, width=60, height=height, bg=bg or parent.cget("bg"),
                         highlightthickness=0, bd=0, cursor="hand2")
        self._var, self._from, self._to, self._res = variable, from_, to, resolution
        self._accent, self._track = accent, track
        self._photo = None
        self._item = self.create_image(0, 0, anchor="nw")
        self.bind("<Configure>", lambda e: self._redraw())
        self.bind("<Button-1>", self._on_mouse)
        self.bind("<B1-Motion>", self._on_mouse)
        variable.trace_add("write", lambda *_: self._redraw())

    def _on_mouse(self, event):
        margin = 9
        span = max(self.winfo_width() - 2 * margin, 1)
        frac = min(max((event.x - margin) / span, 0.0), 1.0)
        value = self._from + frac * (self._to - self._from)
        if self._res:
            value = round(value / self._res) * self._res
        self._var.set(value)

    def _redraw(self):
        try:
            w, h = self.winfo_width(), self.winfo_height()
            if w < 24:
                return
            s, margin, knob_r, track_h = 3, 9, 8, 4
            span = max(self._to - self._from, 1e-9)
            frac = min(max((self._var.get() - self._from) / span, 0.0), 1.0)
            x = margin + frac * (w - 2 * margin)
            cy = h / 2
            img = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            d.rounded_rectangle((margin * s, (cy - track_h / 2) * s, (w - margin) * s,
                                 (cy + track_h / 2) * s), radius=track_h * s // 2, fill=self._track)
            d.rounded_rectangle((margin * s, (cy - track_h / 2) * s, x * s,
                                 (cy + track_h / 2) * s), radius=track_h * s // 2, fill=self._accent)
            d.ellipse(((x - knob_r) * s, (cy - knob_r) * s, (x + knob_r) * s, (cy + knob_r) * s),
                      fill="#ffffff", outline=self._accent, width=3 * s)
            self._photo = ImageTk.PhotoImage(img.resize((w, h), Image.LANCZOS))
            self.itemconfigure(self._item, image=self._photo)
        except tk.TclError:
            pass


class FlatProgress(tk.Canvas):
    """Rounded progress bar. Supports `bar["value"] = 0..100` like ttk."""

    def __init__(self, parent, bg=None, height=12, accent=None, track=None):
        accent = accent or COLOR_ACCENT_DEEP
        track = track or COLOR_TRACK
        super().__init__(parent, width=60, height=height, bg=bg or parent.cget("bg"),
                         highlightthickness=0, bd=0)
        self._value, self._accent, self._track = 0.0, accent, track
        self._photo = None
        self._item = self.create_image(0, 0, anchor="nw")
        self.bind("<Configure>", lambda e: self._redraw())

    def __setitem__(self, key, val):
        if key == "value":
            self._value = min(max(float(val), 0.0), 100.0)
            self._redraw()
        else:
            super().__setitem__(key, val)

    def __getitem__(self, key):
        return self._value if key == "value" else super().__getitem__(key)

    def _redraw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 10:
            return
        s = 3
        img = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((0, 0, w * s - 1, h * s - 1), radius=h * s // 2, fill=self._track)
        fw = int(w * s * self._value / 100.0)
        if fw > 0:
            d.rounded_rectangle((0, 0, max(fw, h * s) - 1, h * s - 1), radius=h * s // 2,
                                fill=self._accent)
        self._photo = ImageTk.PhotoImage(img.resize((w, h), Image.LANCZOS))
        self.itemconfigure(self._item, image=self._photo)


class Tooltip:
    """Tiny hover tooltip for the icon-only controls."""

    def __init__(self, widget, text):
        self.widget, self.text, self.tip = widget, text, None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")

    def _show(self, _event=None):
        if self.tip is not None:
            return
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        x = self.widget.winfo_rootx()
        y = self.widget.winfo_rooty() - 28
        self.tip.wm_geometry(f"+{x}+{y}")
        tk.Label(self.tip, text=self.text, font=TK_FONT_MUTED, bg=COLOR_TIP_BG, fg=COLOR_TIP_FG,
                 padx=8, pady=3).pack()

    def _hide(self, _event=None):
        if self.tip is not None:
            self.tip.destroy()
            self.tip = None


# --------------------------------------------------------------------------
# Main application
# --------------------------------------------------------------------------

class CamRecApp:
    def __init__(self, root):
        self.root = root
        self.theme = "dark"
        apply_theme(self.theme)
        self.root.title(APP_NAME)
        self.root.geometry("1320x760")
        self.root.minsize(MIN_W, MIN_H)
        self.root.configure(bg=COLOR_BG)

        # --- recording state ---
        self.cap = None
        self.camera_index = 0
        self.available_cameras = []
        self.writer = None
        self.recording = False
        self.paused = False
        self.record_seconds = 0.0
        self.current_file = None
        self.quality = "1080p"
        self.target_w, self.target_h = RESOLUTION_PRESETS[self.quality]
        self.fps = 120.0                   # default FPS target; updated in open_camera()
        self.record_target_fps = self.fps  # updated again right before each recording starts
        self.thumb_cache = []      # keep PhotoImage refs alive
        self._logo_photo_cache = {}  # size -> PhotoImage, keeps refs alive
        self._transport_cache = {}   # cached record/pause/stop button images

        # Color tone / auto-zoom (applied to every frame, both preview + saved file)
        self.fps_choice_var = tk.StringVar(value="120")
        self.tone_var = tk.StringVar(value="Normal")
        self.auto_zoom_var = tk.BooleanVar(value=False)
        self._face_cascade = None      # lazy-loaded OpenCV Haar cascade
        self._face_cascade_tried = False
        self._zoom_box = None           # smoothed (x1,y1,x2,y2) crop box in source-frame pixels
        self._zoom_skip_counter = 0

        # CPU / RAM stats shown in the header (updated on its own timer)
        self.cpu_ram_label = None

        # --- audio state (mic capture, muxed into the video on stop) ---
        self.mic_gain_var = tk.DoubleVar(value=1.0)
        self.audio_stream = None
        self.wave_writer = None
        self.video_temp_path = None
        self.audio_temp_path = None
        self.noise_reduce_var = tk.BooleanVar(value=False)

        # --- compact (mini toolbar) mode ---
        self.compact_mode = False
        self.mini_mode = False
        self._saved_geometry = None
        self._saved_fullscreen = False
        self._saved_state = None
        self._anim_after_id = None
        self.header_frame = None
        self.body_frame = None
        self.bottom_bar_frame = None
        self.compact_frame = None
        self.mini_frame = None
        self.time_label_compact = None
        self._transport_canvases = []   # every canvas showing Record/Pause/Stop; all redrawn together

        # --- simple background blur / replace (classic CV, not AI) ---
        self.bg_mode_var = tk.StringVar(value="None")
        self.bg_status_var = tk.StringVar(value="Not calibrated")
        self.bg_sensitivity_var = tk.DoubleVar(value=25)   # lower = more of the scene treated as foreground
        self.bg_reference = None       # captured "empty room" frame
        self.bg_replace_image = None   # user-chosen background image (cv2 array)
        self._last_raw_frame = None    # most recent frame before any effects, for Calibrate
        self._last_preview_at = 0.0

        # Shifts recorded audio later (+) or earlier (-) to line voice up with lips.
        self.av_offset_ms_var = tk.DoubleVar(value=0)

        # Tk variables may only be read on the Tk thread, so the settings the
        # processing / audio threads need are mirrored into this plain dict.
        self._fx = {}
        for key, var in (("tone", self.tone_var), ("zoom", self.auto_zoom_var),
                         ("bg_mode", self.bg_mode_var), ("bg_sens", self.bg_sensitivity_var),
                         ("gain", self.mic_gain_var), ("av_offset_ms", self.av_offset_ms_var)):
            self._mirror_var(key, var)

        # --- recording pipeline (camera -> processing -> writer threads) ---
        self._measured_fps = 0.0        # frames/s the camera is really delivering
        self._latest_processed = None   # (seq, frame) after effects, for the preview
        self._shown_seq = 0
        self._last_timer_sec = -1
        self._video_queue = None
        self._video_thread = None
        self._audio_queue = None
        self._audio_thread = None
        self._rec_t0 = 0.0              # monotonic time the recording started
        self._paused_total = 0.0        # seconds spent paused so far
        self._pause_started = None
        self._final_media_duration = 0.0

        self._build_ui()
        self._detect_cameras()
        self.open_camera(self.camera_index)
        self._refresh_recent_list()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._start_capture_thread()
        self._update_frame()
        self._update_system_stats()

    # ------------------------------------------------------------------
    # Background camera reader: cap.read() blocks until the next frame, so it
    # must not run on the Tk thread or menus/dropdowns stop responding.
    # ------------------------------------------------------------------
    def _mirror_var(self, key, var):
        def sync(*_):
            try:
                self._fx[key] = var.get()
            except tk.TclError:
                pass
        var.trace_add("write", sync)
        sync()

    def _start_capture_thread(self):
        self._cap_lock = threading.Lock()
        self._frame_cond = threading.Condition()
        self._latest_frame = None
        self._latest_ts = 0.0
        self._latest_seq = 0
        self._capture_running = True
        threading.Thread(target=self._capture_loop, daemon=True).start()
        threading.Thread(target=self._process_loop, daemon=True).start()

    def _capture_loop(self):
        last_ts = None
        while self._capture_running:
            with self._cap_lock:
                cap = self.cap
                ok, frame = (cap.read() if cap is not None and cap.isOpened()
                             else (False, None))
            if not ok:
                last_ts = None
                time.sleep(0.01)
                continue
            ts = time.monotonic()      # when this frame reached us, on the shared A/V clock
            with self._frame_cond:
                self._latest_frame = frame
                self._latest_ts = ts
                self._latest_seq += 1
                self._frame_cond.notify_all()
            if last_ts is not None:
                dt = ts - last_ts
                if 0.001 < dt < 1.0:
                    inst = 1.0 / dt
                    self._measured_fps = (inst if self._measured_fps <= 0
                                          else self._measured_fps * 0.9 + inst * 0.1)
            last_ts = ts

    def _process_loop(self):
        """Apply effects to each new camera frame and hand it to the video
        writer. Runs off the Tk thread so window drags, dropdowns and preview
        drawing can never stall the recording."""
        last_seq = 0
        while self._capture_running:
            with self._frame_cond:
                if self._latest_seq == last_seq:
                    self._frame_cond.wait(0.05)
                if self._latest_seq == last_seq or self._latest_frame is None:
                    continue
                seq, raw, ts = self._latest_seq, self._latest_frame, self._latest_ts
            last_seq = seq
            try:
                frame = conform_to_16_9(raw, self.target_w, self.target_h)
                self._last_raw_frame = frame
                frame = self._apply_background_effect(frame)
                frame = self._apply_auto_zoom(frame)
                frame = self._apply_color_tone(frame)
            except Exception:
                continue

            q = self._video_queue
            if self.recording and not self.paused and q is not None:
                media_t = self._media_time(ts)
                if media_t >= 0:
                    try:
                        q.put_nowait((media_t, frame))
                    except queue.Full:
                        pass   # writer is behind; it fills the gap with the previous frame
            self._latest_processed = (seq, frame)

    # --- shared recording clock ----------------------------------------
    def _media_time(self, ts):
        """Position in the recording (seconds) of something captured at
        monotonic time `ts`, with paused stretches removed."""
        return ts - self._rec_t0 - self._paused_total

    def _current_media_time(self):
        if self.paused and self._pause_started is not None:
            return self._media_time(self._pause_started)
        return self._media_time(time.monotonic())

    def _pick_record_fps(self):
        """Use the rate the camera really delivers (capped by the user's
        choice). Writing at a higher rate than the camera supplies only
        duplicates frames, which costs encoding time and made long
        recordings fall behind the audio."""
        target = self.fps if self.fps and self.fps > 1 else 30.0
        if self._measured_fps > 1:
            target = min(target, self._measured_fps)
        standard = (15, 20, 24, 25, 30, 48, 50, 60, 90, 120, 144, 240)
        return float(min(standard, key=lambda s: abs(s - target)))

    # ------------------------------------------------------------------
    # Branding helpers
    # ------------------------------------------------------------------
    def _get_logo_image(self, size):
        """Return a cached PhotoImage of the NambRec logo at `size`x`size`,
        or None if Logo_NambRec.ico isn't available (caller should fall
        back to a plain text/colour badge in that case)."""
        if size in self._logo_photo_cache:
            return self._logo_photo_cache[size]
        photo = None
        icon_path = resource_path(ICON_FILENAME)
        if os.path.exists(icon_path):
            try:
                img = Image.open(icon_path).convert("RGBA").resize((size, size), Image.LANCZOS)
                photo = ImageTk.PhotoImage(img)
            except Exception:
                photo = None
        self._logo_photo_cache[size] = photo
        return photo

    # ------------------------------------------------------------------
    # UI construction
    #
    # Layout (matches the reference design):
    #   header   : logo + name  |  settings  [ Compact | CPU / RAM ]
    #   body     : rounded live-preview pane  |  "Recent Recordings" card
    #   bottom   : 4 cards -> Recording Controls / Video & Audio Input /
    #              Video Effects / Face Enhancement
    # ------------------------------------------------------------------
    def _build_ui(self):
        self._icon_font = self._detect_icon_font()
        self._setup_styles()
        self._build_header()
        self._build_bottom_bar()     # packed before the body so it always keeps its height

        body = tk.Frame(self.root, bg=COLOR_BG)
        body.pack(fill="both", expand=True, padx=14, pady=(6, 12))
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=0, minsize=RECENT_W)
        body.rowconfigure(0, weight=1)
        self.body_frame = body

        self._build_video_pane(body)
        self._build_recent_panel(body)
        self._build_compact_frame()   # built now, but stays hidden until toggled
        self._build_mini_frame()      # 3-button mini mode, hidden until toggled

    def _toggle_theme(self):
        """Switch between dark and light mode while preserving all app state."""
        cam_vals = list(self.camera_combo["values"]) if hasattr(self, "camera_combo") else []
        cam_sel = self.camera_var.get() if hasattr(self, "camera_var") else "Camera 0"
        mic_sel = self.mic_var.get() if hasattr(self, "mic_var") else "Default Microphone"
        qual_sel = self.quality_var.get() if hasattr(self, "quality_var") else self.quality
        file_txt = self.file_name_label.cget("text") if hasattr(self, "file_name_label") else "No active recording"
        prog_val = self.progress["value"] if hasattr(self, "progress") else 0.0
        timer_txt = format_hms(self.record_seconds) if self.recording else "00:00:00"

        self.theme = "light" if self.theme == "dark" else "dark"
        apply_theme(self.theme)
        self._transport_cache.clear()
        self._transport_canvases.clear()

        for attr in ("mini_status_dot", "mini_status_text", "mini_time_label",
                     "time_label_compact", "header_status_dot", "header_status_text",
                     "cpu_ram_label"):
            setattr(self, attr, None)

        for frame in (self.header_frame, self.body_frame, self.bottom_bar_frame,
                      self.compact_frame, self.mini_frame):
            if frame is not None:
                try:
                    frame.destroy()
                except Exception:
                    pass

        self.root.configure(bg=COLOR_BG)
        self._build_ui()

        if cam_vals:
            self.camera_combo["values"] = cam_vals
        self.camera_var.set(cam_sel)
        self.mic_var.set(mic_sel)
        self.quality_var.set(qual_sel)
        self.file_name_label.config(text=file_txt)
        self.progress["value"] = prog_val
        self._set_timer_text(timer_txt)
        self._draw_transport_buttons()
        self._refresh_recent_list()

    # --- fonts / styles -------------------------------------------------
    def _detect_icon_font(self):
        """Windows ships a monochrome line-icon font (Segoe Fluent Icons on
        Win11, Segoe MDL2 Assets on Win10). Use it if present, otherwise the
        UI falls back to plain emoji so nothing breaks on other systems."""
        try:
            families = set(tkfont.families(self.root))
        except Exception:
            return None
        for name in ("Segoe Fluent Icons", "Segoe MDL2 Assets"):
            if name in families:
                return name
        return None

    def _icon_spec(self, key, size=13):
        glyph, fallback = ICON_GLYPHS[key]
        if self._icon_font:
            return (self._icon_font, size), glyph
        return ("Segoe UI Emoji", max(size - 3, 9)), fallback

    def _icon(self, parent, key, bg=None, fg=None, size=13):
        bg = bg or COLOR_PANEL
        fg = fg or COLOR_TEXT_MUTED
        if key == "fps":      # the reference design uses the word "FPS" instead of an icon
            return tk.Label(parent, text="FPS", font=TK_FONT_TINY_BOLD, fg=fg, bg=bg,
                            anchor="w")
        font, text = self._icon_spec(key, size)
        return tk.Label(parent, text=text, font=font, fg=fg, bg=bg, anchor="w")

    def _setup_styles(self):
        style = ttk.Style()
        style.configure("Nr.TCombobox", fieldbackground=COLOR_PANEL_ALT,
                        background=COLOR_PANEL_ALT, foreground=COLOR_TEXT,
                        bordercolor=COLOR_BORDER, lightcolor=COLOR_PANEL_ALT,
                        darkcolor=COLOR_PANEL_ALT, arrowcolor=COLOR_TEXT_MUTED,
                        arrowsize=13, padding=(8, 3), relief="flat")
        style.map("Nr.TCombobox",
                  fieldbackground=[("readonly", COLOR_PANEL_ALT)],
                  background=[("active", COLOR_CARD_ITEM), ("readonly", COLOR_PANEL_ALT)],
                  foreground=[("readonly", COLOR_TEXT)],
                  selectbackground=[("readonly", COLOR_PANEL_ALT)],
                  selectforeground=[("readonly", COLOR_TEXT)],
                  arrowcolor=[("active", COLOR_TEXT)],
                  bordercolor=[("focus", COLOR_BRAND), ("active", "#34466a")],
                  lightcolor=[("focus", COLOR_PANEL_ALT)],
                  darkcolor=[("focus", COLOR_PANEL_ALT)])
        self.root.option_add("*TCombobox*Listbox.font", TK_FONT_BODY)
        self.root.option_add("*TCombobox*Listbox.background", COLOR_PANEL_ALT)
        self.root.option_add("*TCombobox*Listbox.foreground", COLOR_TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", COLOR_BRAND)
        self.root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
        self.root.option_add("*TCombobox*Listbox.borderWidth", 0)
        self.root.option_add("*TCombobox*Listbox.highlightThickness", 0)

    # --- header ---------------------------------------------------------
    def _build_header(self):
        header = tk.Frame(self.root, bg=COLOR_HEADER, height=HEADER_H)
        header.pack(fill="x", side="top")
        header.pack_propagate(False)
        self.header_frame = header

        tk.Frame(header, bg=COLOR_HEADER_LINE, height=1).pack(fill="x", side="bottom")

        logo_img = self._get_logo_image(36)
        if logo_img is not None:
            logo = tk.Label(header, image=logo_img, bg=COLOR_HEADER)
            logo.image = logo_img
        else:
            logo = tk.Label(header, text="N", font=TK_FONT_LOGO, fg=COLOR_TEXT_LIGHT,
                            bg=COLOR_ACCENT_BLUE, width=2, height=1)
        logo.pack(side="left", padx=(20, 12), pady=12)

        brand = tk.Frame(header, bg=COLOR_HEADER)
        brand.pack(side="left")
        tk.Label(brand, text=APP_NAME, font=TK_FONT_TITLE, fg=COLOR_TEXT,
                 bg=COLOR_HEADER, anchor="w").pack(fill="x")
        tk.Label(brand, text="Camera Recorder", font=TK_FONT_SUBTITLE, fg=COLOR_TEXT_MUTED,
                 bg=COLOR_HEADER, anchor="w").pack(fill="x")

        # live status: Ready / Recording / Paused (updated by _draw_transport_buttons)
        status = RoundedFrame(header, fill=COLOR_PILL, outline=COLOR_PILL_BORDER, radius=15)
        status.pack(side="left", padx=(26, 0), pady=14)
        self.header_status_dot = tk.Label(status.inner, text="\u25CF", font=TK_FONT_SMALL,
                                          fg=COLOR_GREEN, bg=COLOR_PILL)
        self.header_status_dot.pack(side="left", padx=(10, 4))
        self.header_status_text = tk.Label(status.inner, text="Ready", font=TK_FONT_SMALL,
                                           fg=COLOR_TEXT, bg=COLOR_PILL, width=18, anchor="w")
        self.header_status_text.pack(side="left", padx=(0, 8))
        status.fit()

        # right side: [ ● Compact   CPU: --%   RAM: --% ] pill, with Settings to its left
        pill = RoundedFrame(header, fill=COLOR_PILL, outline=COLOR_PILL_BORDER, radius=18)
        pill.pack(side="right", padx=(0, 20), pady=8)
        compact_btn = RoundButton(pill.inner, text="Compact", command=self._toggle_compact_mode,
                                  width=96, height=28, radius=14, fill=COLOR_PILL_BTN,
                                  hover=COLOR_PILL_BTN_HOVER, dot=COLOR_BRAND_LIGHT)
        compact_btn.pack(side="left", padx=(3, 12), pady=3)
        # fixed character width so the pill doesn't jiggle as the numbers change
        self.cpu_ram_label = tk.Label(pill.inner, text="CPU: --%   RAM: --%", font=TK_FONT_SMALL,
                                      fg=COLOR_TEXT_MUTED, bg=COLOR_PILL, width=19, anchor="w")
        self.cpu_ram_label.pack(side="left", padx=(0, 14))
        pill.fit()

        font, text = self._icon_spec("settings", 15)
        gear = tk.Label(header, text=text, font=font, fg=COLOR_TEXT_MUTED, bg=COLOR_HEADER, cursor="hand2")
        gear.pack(side="right", padx=(0, 14))
        gear.bind("<Button-1>", lambda e: self._open_settings())
        gear.bind("<Enter>", lambda e: gear.config(fg=COLOR_TEXT))
        gear.bind("<Leave>", lambda e: gear.config(fg=COLOR_TEXT_MUTED))
        Tooltip(gear, "Settings")

        mini_btn = tk.Canvas(header, width=28, height=28, bg=COLOR_HEADER,
                             highlightthickness=0, bd=0, cursor="hand2")
        mini_btn.pack(side="right", padx=(0, 12), pady=12)

        def _draw_mini_icon(color):
            mini_btn.delete("all")
            # outer window frame
            mini_btn.create_rectangle(4, 6, 24, 22, outline=color, width=1.8)
            # inner mini window (bottom-right)
            mini_btn.create_rectangle(13, 13, 22, 20, fill=color, outline=color)
            # shrink arrow pointing toward the mini window
            mini_btn.create_line(7, 9, 11, 13, fill=color, width=1.6)
            mini_btn.create_line(11, 10, 11, 13, fill=color, width=1.6)
            mini_btn.create_line(8, 13, 11, 13, fill=color, width=1.6)

        _draw_mini_icon(COLOR_TEXT_MUTED)
        mini_btn.bind("<Button-1>", lambda e: self._toggle_mini_mode())
        mini_btn.bind("<Enter>", lambda e: _draw_mini_icon(COLOR_TEXT))
        mini_btn.bind("<Leave>", lambda e: _draw_mini_icon(COLOR_TEXT_MUTED))
        Tooltip(mini_btn, "ย่อหน้าจอ แสดงเฉพาะปุ่มควบคุม 3 ปุ่ม")

        theme_glyph = "\u2600" if self.theme == "dark" else "\u263E"
        theme_tip = "Switch to Light Mode" if self.theme == "dark" else "Switch to Dark Mode"
        theme_btn = tk.Label(header, text=theme_glyph, font=(UI_FONT, 14 + _FS),
                             fg=COLOR_TEXT_MUTED, bg=COLOR_HEADER, cursor="hand2")
        theme_btn.pack(side="right", padx=(0, 12))
        theme_btn.bind("<Button-1>", lambda e: self._toggle_theme())
        theme_btn.bind("<Enter>", lambda e: theme_btn.config(fg=COLOR_TEXT))
        theme_btn.bind("<Leave>", lambda e: theme_btn.config(fg=COLOR_TEXT_MUTED))
        Tooltip(theme_btn, theme_tip)

    # --- video pane + recent recordings ----------------------------------
    def _build_video_pane(self, parent):
        card = RoundedFrame(parent, fill=COLOR_VIDEO_BG, outline=COLOR_VIDEO_BORDER, radius=18)
        card.grid(row=0, column=0, sticky="nsew")
        # A Canvas (not a Label) so the preview can resize with the window
        # without its own image size feeding back into the layout.
        self.video_canvas = tk.Canvas(card.inner, bg=COLOR_VIDEO_BG, highlightthickness=0,
                                      bd=0, width=10, height=10)
        self.video_canvas.pack(fill="both", expand=True, padx=2, pady=2)
        self._video_item = self.video_canvas.create_image(0, 0, anchor="center")
        self._placeholder_item = self.video_canvas.create_text(
            0, 0, text="Waiting for camera\u2026", fill=COLOR_TEXT_FAINT, font=TK_FONT_BODY)

        def center_placeholder(e):
            if self._placeholder_item is not None:
                self.video_canvas.coords(self._placeholder_item, e.width // 2, e.height // 2)
        self.video_canvas.bind("<Configure>", center_placeholder)
        self._preview_photo = None

    def _build_recent_panel(self, parent):
        panel = RoundedFrame(parent, fill=COLOR_PANEL, outline=COLOR_PANEL_BORDER, radius=18,
                             width=RECENT_W)
        panel.grid(row=0, column=1, sticky="nsew", padx=(14, 0))
        inner = panel.inner

        head = tk.Frame(inner, bg=COLOR_PANEL)
        head.pack(fill="x", padx=14, pady=(12, 10))
        self._card_icon(head, "folder").pack(side="left", padx=(0, 10))
        tk.Label(head, text="Recent Recordings", font=TK_FONT_CARD_TITLE, fg=COLOR_TEXT,
                 bg=COLOR_PANEL, anchor="w").pack(side="left")
        self.recent_count_label = tk.Label(head, text="", font=TK_FONT_TINY_BOLD,
                                           fg=COLOR_TEXT_MUTED, bg=COLOR_ICON_TILE, padx=7)
        self.recent_count_label.pack(side="right")

        container = tk.Frame(inner, bg=COLOR_PANEL)
        container.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        canvas = tk.Canvas(container, bg=COLOR_PANEL, highlightthickness=0, bd=0,
                           width=10, height=10, yscrollincrement=24)
        canvas.pack(fill="both", expand=True)
        self.recent_list_frame = tk.Frame(canvas, bg=COLOR_PANEL)
        win = canvas.create_window((0, 0), window=self.recent_list_frame, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))
        self.recent_list_frame.bind(
            "<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

        def on_wheel(event):
            # scroll the list only while the pointer is over the Recent Recordings card
            target = self.root.winfo_containing(event.x_root, event.y_root)
            if target is None or not str(target).startswith(str(panel)):
                return
            box = canvas.bbox("all")
            if box and box[3] > canvas.winfo_height():
                canvas.yview_scroll(int(-event.delta / 120), "units")

        self.root.bind_all("<MouseWheel>", on_wheel, add="+")
        self._recent_canvas = canvas

    # --- bottom row of cards --------------------------------------------
    def _build_bottom_bar(self):
        bar = tk.Frame(self.root, bg=COLOR_BG, height=BOTTOM_H)
        bar.pack(fill="x", side="bottom", padx=14, pady=(0, 14))
        bar.pack_propagate(False)
        bar.grid_propagate(False)
        bar.rowconfigure(0, weight=1)
        # column widths follow the proportions of the reference design
        for col, weight in enumerate((372, 314, 296, 271)):
            bar.columnconfigure(col, weight=weight, uniform="cards")
        self.bottom_bar_frame = bar

        self._build_card_recording(bar)
        self._build_card_input(bar)
        self._build_card_effects(bar)
        self._build_card_face(bar)

    def _card_icon(self, parent, key, size=28):
        """Brand-blue glyph on a small rounded tile, used beside card titles."""
        tile = tk.Canvas(parent, width=size, height=size, bg=parent.cget("bg"),
                         highlightthickness=0, bd=0)
        tile._photo = ImageTk.PhotoImage(solid_rounded(size, size, 8, COLOR_ICON_TILE))
        tile.create_image(0, 0, anchor="nw", image=tile._photo)
        if key == "record":
            r = size * 0.2
            tile.create_oval(size / 2 - r, size / 2 - r, size / 2 + r, size / 2 + r,
                             fill=COLOR_RED, outline="")
        else:
            font, text = self._icon_spec(key, 11 + _FS)
            tile.create_text(size / 2, size / 2, text=text, font=font, fill=COLOR_BRAND_LIGHT)
        return tile

    def _make_card(self, bar, col, title, icon):
        card = RoundedFrame(bar, fill=COLOR_PANEL, outline=COLOR_PANEL_BORDER, radius=16)
        card.grid(row=0, column=col, sticky="nsew", padx=(0, 0 if col == 3 else 14))
        head = tk.Frame(card.inner, bg=COLOR_PANEL)
        head.pack(fill="x", padx=14, pady=(10, 8))
        self._card_icon(head, icon).pack(side="left", padx=(0, 10))
        tk.Label(head, text=title, font=TK_FONT_CARD_TITLE, fg=COLOR_TEXT,
                 bg=COLOR_PANEL, anchor="w").pack(side="left")
        return card.inner, head

    def _build_card_recording(self, bar):
        inner, head = self._make_card(bar, 0, "Recording Controls", "record")

        self.time_label = tk.Label(head, text="00:00:00", font=TK_FONT_TIMER,
                                   fg=COLOR_TEXT_FAINT, bg=COLOR_PANEL)
        self.time_label.pack(side="right")
        self.file_dur_label = self.time_label      # one shared timer readout

        self.rec_status_label = tk.Label(head, text="", font=TK_FONT_TINY_BOLD,
                                         fg=COLOR_RED, bg=COLOR_PANEL)
        self.rec_status_label.pack(side="right", padx=(0, 8))

        self.btn_canvas = tk.Canvas(inner, width=330, height=64, bg=COLOR_PANEL,
                                    highlightthickness=0, bd=0, cursor="hand2")
        self.btn_canvas.pack(fill="x", padx=14)
        self._transport_canvases.append(self.btn_canvas)
        self.btn_canvas._hover_idx = None
        self.btn_canvas.bind("<Button-1>", self._on_transport_click)
        self.btn_canvas.bind("<Motion>", self._on_transport_motion)
        self.btn_canvas.bind("<Leave>", self._on_transport_leave)
        self.btn_canvas.bind("<Configure>", lambda e: self._draw_buttons_on(e.widget))
        self._draw_transport_buttons()

        self.file_name_label = tk.Label(inner, text="No active recording", font=TK_FONT_BODY,
                                        fg=COLOR_TEXT_MUTED, bg=COLOR_PANEL, anchor="w")
        self.file_name_label.pack(fill="x", padx=14, pady=(10, 6))

        prow = tk.Frame(inner, bg=COLOR_PANEL)
        prow.pack(fill="x", padx=14, pady=(0, 12))
        font, glyph = self._icon_spec("folder", 11 + _FS)
        folder = RoundButton(prow, text=glyph, font=font, command=self._open_output_folder,
                             width=36, height=30, radius=9, bg=COLOR_PANEL)
        folder.pack(side="right", padx=(12, 0))
        Tooltip(folder, "Open recordings folder")
        self.progress = FlatProgress(prow, bg=COLOR_PANEL, height=6)
        self.progress.pack(side="left", fill="x", expand=True)

    def _build_card_input(self, bar):
        inner, _ = self._make_card(bar, 1, "Video & Audio Input", "camera")
        rows = tk.Frame(inner, bg=COLOR_PANEL)
        rows.pack(fill="x", padx=14)
        rows.columnconfigure(0, minsize=28)
        rows.columnconfigure(2, weight=1)

        self.camera_var = tk.StringVar(value="Camera 0")
        self.camera_combo = self._make_dropdown(rows, 0, "camera", "Camera", self.camera_var,
                                                [], self._on_camera_change)
        self.mic_var = tk.StringVar(value="Default Microphone")
        self._make_dropdown(rows, 1, "mic", "Microphone", self.mic_var,
                            ["Default Microphone", "None (video only)"], None)
        self.quality_var = tk.StringVar(value=self.quality)
        self._make_dropdown(rows, 2, "resolution", "Resolution", self.quality_var,
                            list(RESOLUTION_PRESETS.keys()), self._on_quality_change)

        # Gain slider + noise-reduction switch share the last row
        self._icon(rows, "volume").grid(row=3, column=0, sticky="w", pady=ROW_PAD)
        tk.Label(rows, text="Gain", font=TK_FONT_BODY, fg=COLOR_TEXT_MUTED, bg=COLOR_PANEL,
                 anchor="w").grid(row=3, column=1, sticky="w", padx=(0, 8), pady=ROW_PAD)
        gain = FlatSlider(rows, self.mic_gain_var, 0.0, 3.0, resolution=0.1, bg=COLOR_PANEL)
        gain.grid(row=3, column=2, sticky="ew", pady=ROW_PAD)
        Tooltip(gain, "Microphone gain")
        noise = ToggleSwitch(rows, self.noise_reduce_var, bg=COLOR_PANEL, width=42, height=24)
        noise.grid(row=3, column=3, sticky="e", padx=(8, 0), pady=ROW_PAD)
        Tooltip(noise, "Reduce background noise")

    def _build_card_effects(self, bar):
        inner, _ = self._make_card(bar, 2, "Video Effects", "palette")
        rows = tk.Frame(inner, bg=COLOR_PANEL)
        rows.pack(fill="x", padx=14)
        rows.columnconfigure(0, minsize=28)
        rows.columnconfigure(2, weight=1)

        self._make_dropdown(rows, 0, "fps", "FPS", self.fps_choice_var, FPS_OPTIONS,
                            self._on_fps_choice_change)
        self._make_dropdown(rows, 1, "palette", "Color Tone", self.tone_var,
                            COLOR_TONE_OPTIONS, None)
        self._make_dropdown(rows, 2, "image", "Background", self.bg_mode_var,
                            BG_MODE_OPTIONS, self._on_bg_mode_change)

        foot = tk.Frame(inner, bg=COLOR_PANEL)
        foot.pack(fill="x", padx=14, pady=(4, 0))
        RoundButton(foot, text="Calibrate", command=self._calibrate_background, width=92,
                    height=28, radius=9, bg=COLOR_PANEL).pack(side="right")
        tk.Label(foot, textvariable=self.bg_status_var, font=TK_FONT_TINY, fg=COLOR_TEXT_MUTED,
                 bg=COLOR_PANEL, anchor="w", justify="left", wraplength=150).pack(side="left")

    def _build_card_face(self, bar):
        inner, _ = self._make_card(bar, 3, "Face Enhancement", "face")

        row = tk.Frame(inner, bg=COLOR_PANEL)
        row.pack(fill="x", padx=14, pady=(4, 0))
        tk.Label(row, text="Auto Zoom to face", font=TK_FONT_BODY, fg=COLOR_TEXT,
                 bg=COLOR_PANEL).pack(side="left")
        ToggleSwitch(row, self.auto_zoom_var, bg=COLOR_PANEL).pack(side="right")
        tk.Label(inner, text="Keeps your face centred in frame", font=TK_FONT_TINY,
                 fg=COLOR_TEXT_MUTED, bg=COLOR_PANEL, anchor="w").pack(fill="x", padx=14)

        bottom = tk.Frame(inner, bg=COLOR_PANEL)
        bottom.pack(side="bottom", fill="x", padx=14, pady=(0, 12))
        font, text = self._icon_spec("image", 15 + _FS)
        pick = RoundButton(bottom, text=text, font=font, command=self._choose_background_image,
                           width=40, height=40, radius=11, fill=COLOR_BTN_NAVY,
                           hover=COLOR_BTN_NAVY_HOVER, bg=COLOR_PANEL)
        pick.pack(side="right")
        Tooltip(pick, "Choose background image")
        tk.Label(bottom, text="Sens", font=TK_FONT_BODY, fg=COLOR_TEXT_MUTED,
                 bg=COLOR_PANEL).pack(side="left", padx=(0, 6))
        sens = FlatSlider(bottom, self.bg_sensitivity_var, 8, 80, resolution=1, bg=COLOR_PANEL)
        sens.pack(side="left", fill="x", expand=True, padx=(0, 12))
        Tooltip(sens, "Background sensitivity")

    def _make_dropdown(self, parent, row, icon, label, var, values, on_change):
        """One 'icon  label  [dropdown]' row inside a card."""
        self._icon(parent, icon).grid(row=row, column=0, sticky="w", pady=ROW_PAD)
        tk.Label(parent, text=label, font=TK_FONT_BODY, fg=COLOR_TEXT_MUTED, bg=COLOR_PANEL,
                 anchor="w").grid(row=row, column=1, sticky="w", padx=(0, 8), pady=ROW_PAD)
        combo = ttk.Combobox(parent, textvariable=var, values=values, state="readonly",
                             style="Nr.TCombobox", font=TK_FONT_BODY, width=10)
        combo.grid(row=row, column=2, columnspan=2, sticky="ew", pady=ROW_PAD)

        def selected(event):
            combo.selection_clear()          # no blue highlight left on the closed box
            if on_change:
                on_change(event)
        combo.bind("<<ComboboxSelected>>", selected)
        return combo

    # ------------------------------------------------------------------
    # Transport buttons (record / pause / stop), drawn as one smooth image
    # ------------------------------------------------------------------
    def _draw_transport_buttons(self):
        # Update the status badge & timer style in the Recording Controls header
        if hasattr(self, "rec_status_label"):
            if self.recording and not self.paused:
                self.rec_status_label.config(text="\u25CF REC", fg=COLOR_RED)
                self.time_label.config(fg=COLOR_TEXT)
                self._set_header_status(COLOR_RED, "Recording")
            elif self.recording and self.paused:
                self.rec_status_label.config(text="PAUSED", fg=COLOR_AMBER)
                self.time_label.config(fg=COLOR_AMBER)
                self._set_header_status(COLOR_AMBER, "Paused")
            else:
                self.rec_status_label.config(text="")
                self.time_label.config(fg=COLOR_TEXT_FAINT)
                self._set_header_status(COLOR_GREEN, "Ready")

        # Redraw on every canvas that shows these buttons (main card + compact bar)
        for canvas in self._transport_canvases:
            self._draw_buttons_on(canvas)

    def _set_header_status(self, dot_color, text):
        if getattr(self, "mini_status_dot", None) is not None:
            self.mini_status_dot.config(fg=dot_color)
            self.mini_status_text.config(text=text, fg=COLOR_TEXT_MUTED if text == "Ready"
                                         else dot_color)
            self.mini_time_label.config(fg={"Ready": COLOR_TEXT_FAINT,
                                            "Paused": COLOR_AMBER}.get(text, COLOR_TEXT))
        if getattr(self, "header_status_dot", None) is None:
            return
        self._header_status_base = text
        self.header_status_dot.config(fg=dot_color)
        if text != "Ready":
            text = f"{text}  \u00B7  {format_hms(self.record_seconds)}"
        self.header_status_text.config(text=text)

    def _transport_photo(self, W, H, on_dark, hover_idx=None):
        key = (W, H, on_dark, self.recording, self.paused, hover_idx)
        photo = self._transport_cache.get(key)
        if photo is not None:
            return photo

        S = 3
        img = Image.new("RGBA", (W * S, H * S), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        gap = max(8, int(W * 0.035))
        bw = (W - 2 * gap) / 3.0
        radius = min(13.0, H * 0.22) * S
        stacked = H >= 56

        label_px = max(11, int(H * (0.18 if stacked else 0.27)))
        font = load_font(label_px * S, bold=True)

        def box(i):
            x0 = i * (bw + gap)
            return (x0 * S, 0, (x0 + bw) * S - 1, H * S - 1)

        def cx(i):
            return (i * (bw + gap) + bw / 2) * S

        icon_w = H * 0.32 * S            # width reserved for the glyph in one-row layout
        spacing = 7 * S

        def group_left(i, text):
            return cx(i) - (icon_w + spacing + d.textlength(text, font=font)) / 2

        def draw_label(i, text, color):
            if stacked:
                d.text((cx(i), H * S * 0.75), text, fill=color, font=font, anchor="mm")
            else:
                d.text((group_left(i, text) + icon_w + spacing, H * S * 0.50), text,
                       fill=color, font=font, anchor="lm")

        def icon_center(i, text):
            if stacked:
                return cx(i), H * S * 0.36
            return group_left(i, text) + icon_w / 2, H * S * 0.50

        # --- Button 0: Record / REC / Paused ---
        h0 = hover_idx == 0
        if self.recording and not self.paused:
            fill0 = "#dc2626" if h0 else COLOR_RED
            d.rounded_rectangle(box(0), radius=radius, fill=fill0)
            dot0, txt0, lbl0 = "#ffffff", "#ffffff", "REC"
        elif self.paused:
            fill0 = "#991b1b" if h0 else COLOR_RED_DARK
            d.rounded_rectangle(box(0), radius=radius, fill=fill0)
            dot0, txt0, lbl0 = "#fecaca", "#fecaca", "Paused"
        else:
            if on_dark:
                fill0 = "#4a1f2b" if h0 else "#341822"
            else:
                fill0 = "#fbd3d3" if h0 else "#fde8e8"
            d.rounded_rectangle(box(0), radius=radius, fill=fill0,
                                outline=COLOR_RED, width=2 * S)
            dot0, txt0, lbl0 = COLOR_RED, COLOR_RED_DARK if not on_dark else "#fecaca", "Record"

        ix, iy = icon_center(0, lbl0)
        r = H * (0.145 if stacked else 0.16) * S
        d.ellipse((ix - r, iy - r, ix + r, iy + r), fill=dot0)
        draw_label(0, lbl0, txt0)

        # --- Button 1: Pause / Resume ---
        active = self.recording
        h1 = active and hover_idx == 1
        if not active:
            if on_dark:
                tile1, glyph1, txt1 = "#172236", "#55647f", "#55647f"
            else:
                tile1, glyph1, txt1 = "#e2e8f0", "#94a3b8", "#94a3b8"
            lbl1 = "Pause"
        elif self.paused:
            tile1 = "#3a8bd2" if h1 else COLOR_BRAND
            glyph1, txt1, lbl1 = "#ffffff", "#ffffff", "Resume"
        else:
            if on_dark:
                tile1 = "#2e4063" if h1 else "#24324d"
            else:
                tile1 = "#1e293b" if h1 else "#334155"
            glyph1, txt1, lbl1 = "#ffffff", "#ffffff", "Pause"

        d.rounded_rectangle(box(1), radius=radius, fill=tile1)
        ix, iy = icon_center(1, lbl1)
        if self.paused:
            t = H * (0.14 if stacked else 0.15) * S
            d.polygon([(ix - t * 0.65, iy - t), (ix - t * 0.65, iy + t),
                       (ix + t * 1.05, iy)], fill=glyph1)
        else:
            bar_w = H * (0.075 if stacked else 0.085) * S
            bar_h = H * (0.26 if stacked else 0.30) * S
            off = H * (0.09 if stacked else 0.10) * S
            for sign in (-1, 1):
                x = ix + sign * off
                d.rounded_rectangle((x - bar_w / 2, iy - bar_h / 2, x + bar_w / 2, iy + bar_h / 2),
                                    radius=2 * S, fill=glyph1)
        draw_label(1, lbl1, txt1)

        # --- Button 2: Stop ---
        h2 = active and hover_idx == 2
        if not active:
            if on_dark:
                tile2, glyph2, txt2 = "#172236", "#55647f", "#55647f"
            else:
                tile2, glyph2, txt2 = "#e2e8f0", "#94a3b8", "#94a3b8"
        else:
            if on_dark:
                tile2 = "#2e4063" if h2 else "#24324d"
            else:
                tile2 = "#1e293b" if h2 else "#334155"
            glyph2, txt2 = "#ffffff", "#ffffff"

        d.rounded_rectangle(box(2), radius=radius, fill=tile2)
        ix, iy = icon_center(2, "Stop")
        sq = H * (0.12 if stacked else 0.13) * S
        d.rounded_rectangle((ix - sq, iy - sq, ix + sq, iy + sq), radius=3 * S, fill=glyph2)
        draw_label(2, "Stop", txt2)

        photo = ImageTk.PhotoImage(img.resize((W, H), Image.LANCZOS))
        if len(self._transport_cache) > 80:
            self._transport_cache.clear()
        self._transport_cache[key] = photo
        return photo

    def _draw_buttons_on(self, c):
        W, H = c.winfo_width(), c.winfo_height()
        if W < 30 or H < 20:       # not laid out yet -> use the requested size
            W, H = int(float(c.cget("width"))), int(float(c.cget("height")))
        on_dark = self.theme == "dark"
        hover_idx = getattr(c, "_hover_idx", None)
        photo = self._transport_photo(W, H, on_dark, hover_idx)
        c.delete("all")
        c.create_image(0, 0, anchor="nw", image=photo)
        c._photo_ref = photo        # keep a reference so Tk doesn't drop the image

    def _on_transport_motion(self, event):
        canvas = event.widget
        W = max(canvas.winfo_width(), 1)
        idx = min(2, max(0, int(event.x * 3 / W)))
        enabled = (idx == 0) or self.recording
        canvas.config(cursor="hand2" if enabled else "arrow")
        if getattr(canvas, "_hover_idx", None) != idx:
            canvas._hover_idx = idx
            self._draw_buttons_on(canvas)

    def _on_transport_leave(self, event):
        canvas = event.widget
        if getattr(canvas, "_hover_idx", None) is not None:
            canvas._hover_idx = None
            self._draw_buttons_on(canvas)

    def _on_transport_click(self, event):
        canvas = event.widget
        W = max(canvas.winfo_width(), 1)
        index = min(2, int(event.x * 3 / W))     # which third of the strip was clicked
        if index == 0:
            self._toggle_record()
        elif index == 1:
            self._toggle_pause()
        else:
            self._stop_recording()

    # ------------------------------------------------------------------
    # Camera handling
    # ------------------------------------------------------------------
    def _detect_cameras(self, max_check=4):
        found = []
        for i in range(max_check):
            test_cap = cv2.VideoCapture(i, CAMERA_BACKEND)
            if test_cap is not None and test_cap.isOpened():
                found.append(i)
                test_cap.release()
        self.available_cameras = found or [0]
        labels = [f"Camera {i}" for i in self.available_cameras]
        self.camera_combo["values"] = labels
        self.camera_var.set(labels[0])

    def open_camera(self, index):
        lock = getattr(self, "_cap_lock", None)
        if lock is not None:
            with lock:
                self._open_camera_locked(index)
        else:
            self._open_camera_locked(index)

    def _open_camera_locked(self, index):
        if self.cap is not None:
            self.cap.release()
        self.cap = cv2.VideoCapture(index, CAMERA_BACKEND)
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.target_w)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.target_h)
        try:
            self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)   # keep camera latency low where supported
        except Exception:
            pass
        self._measured_fps = 0.0

        # Ask the driver for the requested frame rate (or a high number for
        # "Auto (Max)"); it negotiates down to whatever this camera actually
        # supports at this resolution, so reading the value back afterwards
        # tells us the real achievable rate.
        choice = self.fps_choice_var.get() if hasattr(self, "fps_choice_var") else "120"
        requested_fps = 240 if choice == "Auto (Max)" else float(choice)
        self.cap.set(cv2.CAP_PROP_FPS, requested_fps)
        cam_fps = self.cap.get(cv2.CAP_PROP_FPS)
        detected = min(max(cam_fps, 1.0), 240.0) if cam_fps and cam_fps > 1 else 30.0
        self.fps = detected if choice == "Auto (Max)" else requested_fps
        self._active_fps_choice = choice
        self.camera_index = index

    def _on_fps_choice_change(self, _event):
        if self.recording:
            messagebox.showwarning(APP_NAME, "Stop recording before changing the FPS target.")
            self.fps_choice_var.set(self._active_fps_choice)
            return
        self.open_camera(self.camera_index)

    def _on_camera_change(self, _event):
        label = self.camera_var.get()
        index = int(label.replace("Camera ", ""))
        if self.recording:
            messagebox.showwarning(APP_NAME, "Stop recording before switching cameras.")
            self.camera_var.set(f"Camera {self.camera_index}")
            return
        self.open_camera(index)

    def _on_quality_change(self, _event):
        if self.recording:
            messagebox.showwarning(APP_NAME, "Stop recording before changing the resolution.")
            self.quality_var.set(self.quality)
            return
        self.quality = self.quality_var.get()
        self.target_w, self.target_h = RESOLUTION_PRESETS[self.quality]
        self.open_camera(self.camera_index)

    # ------------------------------------------------------------------
    # Recording control
    # ------------------------------------------------------------------
    def _toggle_record(self):
        if not self.recording:
            self._start_recording()
        else:
            self._toggle_pause()

    def _start_recording(self):
        if self.cap is None or not self.cap.isOpened():
            messagebox.showerror(APP_NAME, "Camera is not available.")
            return
        w, h = self.target_w, self.target_h
        ts = datetime.now().strftime("%Y%m%d_%H%M")
        self.current_file = os.path.join(OUTPUT_DIR, f"rec_{ts}.mp4")
        self.video_temp_path = os.path.join(OUTPUT_DIR, f"rec_{ts}_video_temp.mp4")
        self.audio_temp_path = os.path.join(OUTPUT_DIR, f"rec_{ts}_audio_temp.wav")
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        self.record_target_fps = self._pick_record_fps()
        self.writer = cv2.VideoWriter(self.video_temp_path, fourcc, self.record_target_fps, (w, h))
        if not self.writer.isOpened():
            messagebox.showerror(APP_NAME, "Could not create the video file.")
            self.writer = None
            return

        # Video and audio are both placed on one clock (time.monotonic()
        # relative to _rec_t0), so they line up no matter how fast each
        # device starts or how busy the UI is.
        self._rec_t0 = time.monotonic()
        self._paused_total = 0.0
        self._pause_started = None
        self._final_media_duration = 0.0
        self._video_queue = queue.Queue(maxsize=24)
        self._video_thread = threading.Thread(
            target=self._video_writer_loop,
            args=(self.writer, self.record_target_fps, self._video_queue), daemon=True)
        self._video_thread.start()

        self.paused = False
        self.record_seconds = 0.0
        self._last_timer_sec = -1
        self.recording = True

        self._start_audio_capture()

        self.file_name_label.config(text=os.path.basename(self.current_file))
        self._draw_transport_buttons()

    def _video_writer_loop(self, writer, fps, q):
        """Write frames at a constant `fps`. Each frame goes into the slot
        matching the moment it was captured; missing slots repeat the
        previous frame and extra frames are skipped, so the file's timeline
        always equals real recording time (and therefore matches the audio)."""
        written = 0
        last = None
        while True:
            item = q.get()
            if item is None:
                break
            media_t, frame = item
            target = int(round(media_t * fps)) + 1
            if target <= written:
                continue
            if last is not None:
                while written < target - 1:
                    writer.write(last)
                    written += 1
            while written < target:
                writer.write(frame)
                written += 1
            last = frame
        total = int(round(self._final_media_duration * fps))
        while last is not None and written < total:
            writer.write(last)
            written += 1

    def _start_audio_capture(self):
        """Start capturing microphone audio to a temp WAV file, if enabled
        and available. Silently does nothing (video-only recording) if the
        user picked "None (video only)" or sounddevice isn't installed."""
        self.wave_writer = None
        self.audio_stream = None
        self._audio_queue = None
        self._audio_thread = None
        if self.mic_var.get() == "None (video only)" or sd is None:
            return
        try:
            # Record at the mic's native rate: no resampling, cleaner sound.
            try:
                sr = int(sd.query_devices(kind="input")["default_samplerate"])
            except Exception:
                sr = 48000
            if sr < 8000:
                sr = 48000

            self.wave_writer = wave.open(self.audio_temp_path, "wb")
            self.wave_writer.setnchannels(1)
            self.wave_writer.setsampwidth(2)  # 16-bit
            self.wave_writer.setframerate(sr)

            q = queue.Queue()
            input_latency = {"s": 0.0}

            # The callback runs on the audio driver's thread and must return
            # fast, or the driver drops samples (clicks / gaps). So it only
            # timestamps the block and queues it; _audio_writer_loop does the rest.
            def audio_callback(indata, frames, time_info, status):
                now = time.monotonic()
                lag = frames / float(sr) + input_latency["s"]
                try:
                    adc_lag = time_info.currentTime - time_info.inputBufferAdcTime
                    if 0.0 < adc_lag < 1.0:
                        lag = adc_lag
                except Exception:
                    pass
                q.put((indata.copy(), now - lag, self.paused))

            self.audio_stream = sd.InputStream(samplerate=sr, channels=1, dtype="int16",
                                                callback=audio_callback)
            try:
                input_latency["s"] = float(self.audio_stream.latency)
            except Exception:
                pass

            self._audio_queue = q
            offset_s = float(self._fx.get("av_offset_ms", 0.0)) / 1000.0
            self._audio_thread = threading.Thread(
                target=self._audio_writer_loop, args=(q, self.wave_writer, sr, offset_s),
                daemon=True)
            self._audio_thread.start()
            self.audio_stream.start()
        except Exception:
            # Mic unavailable/denied permission/etc. -- fall back to video-only
            # rather than blocking the recording entirely.
            if self._audio_queue is not None:
                self._audio_queue.put(None)
            if self._audio_thread is not None:
                self._audio_thread.join(timeout=2)
            if self.wave_writer is not None:
                try:
                    self.wave_writer.close()
                except Exception:
                    pass
            self.wave_writer = None
            self.audio_stream = None
            self._audio_queue = None
            self._audio_thread = None

    def _audio_writer_loop(self, q, wf, sr, offset_s):
        """Write mic blocks to the WAV so that sample N plays at the same
        moment of the recording as the video frame captured alongside it.
        Normally blocks are just appended; only when the stream has drifted
        (driver hiccup, pause/resume, clock drift) is silence inserted or
        overlap trimmed to pull it back in line."""
        written = 0
        aligned = False
        tolerance = int(0.04 * sr)
        while True:
            item = q.get()
            if item is None:
                break
            data, block_ts, paused = item
            if paused:
                continue
            samples = data.reshape(-1)
            gain = float(self._fx.get("gain", 1.0))
            if gain != 1.0:
                samples = np.clip(samples.astype(np.float32) * gain,
                                  -32768, 32767).astype(np.int16)

            expected = int(round((self._media_time(block_ts) + offset_s) * sr))
            diff = expected - written
            if not aligned or abs(diff) > tolerance:
                if diff > 0:
                    wf.writeframes(np.zeros(diff, dtype=np.int16).tobytes())
                    written += diff
                elif diff < 0:
                    samples = samples[-diff:]
            if samples.size:
                wf.writeframes(samples.tobytes())
                written += samples.size
                aligned = True

        total = int(round(self._final_media_duration * sr))
        if written < total:
            wf.writeframes(np.zeros(total - written, dtype=np.int16).tobytes())

    def _toggle_pause(self):
        if not self.recording:
            return
        now = time.monotonic()
        if not self.paused:
            self._pause_started = now
            self.paused = True
        else:
            self._paused_total += now - (self._pause_started or now)
            self._pause_started = None
            self.paused = False
        self._draw_transport_buttons()

    def _stop_recording(self):
        if not self.recording:
            return
        self._final_media_duration = max(self._current_media_time(), 0.0)
        self.recording = False
        self.paused = False
        self._stop_audio_capture()
        if self._video_thread is not None:
            self._video_queue.put(None)
            self._video_thread.join()
            self._video_thread = None
            self._video_queue = None
        if self.writer is not None:
            self.writer.release()
            self.writer = None
        self._finalize_recording_file()
        self._draw_transport_buttons()
        self.file_name_label.config(text="No active recording")
        self.file_dur_label.config(text="00:00:00")
        self._set_timer_text("00:00:00")
        self.progress["value"] = 0
        self._refresh_recent_list()

    def _stop_audio_capture(self):
        if self.audio_stream is not None:
            try:
                self.audio_stream.stop()
                self.audio_stream.close()
            except Exception:
                pass
            self.audio_stream = None
        if self._audio_thread is not None:
            self._audio_queue.put(None)
            self._audio_thread.join(timeout=10)
            self._audio_thread = None
            self._audio_queue = None
        if self.wave_writer is not None:
            try:
                self.wave_writer.close()
            except Exception:
                pass
            self.wave_writer = None

    def _finalize_recording_file(self):
        """Combine the temp video + temp audio (if any) into self.current_file.
        Falls back to a video-only file if there's no audio, or if ffmpeg
        isn't available to mux them."""
        has_audio = (self.audio_temp_path and os.path.exists(self.audio_temp_path)
                     and os.path.getsize(self.audio_temp_path) > 44)  # 44 bytes = empty WAV header

        if not os.path.exists(self.video_temp_path):
            return  # nothing was actually written (e.g. writer failed to open)

        if not has_audio:
            shutil.move(self.video_temp_path, self.current_file)
            self._cleanup_temp_audio()
            return

        if self.noise_reduce_var.get():
            self._apply_noise_reduction(self.audio_temp_path)

        ffmpeg = get_ffmpeg_path()
        if not ffmpeg:
            shutil.move(self.video_temp_path, self.current_file)
            self._cleanup_temp_audio()
            messagebox.showwarning(
                APP_NAME, "Audio was recorded, but ffmpeg isn't available to combine it "
                           "with the video, so this file was saved as video-only."
            )
            return

        # highpass trims low rumble (desk bumps, AC hum) that muddies voices;
        # apad + -shortest makes the audio track exactly as long as the video.
        cmd = [ffmpeg, "-y", "-i", self.video_temp_path, "-i", self.audio_temp_path,
               "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
               "-af", "highpass=f=80,apad", "-c:a", "aac", "-b:a", "192k",
               "-shortest", "-movflags", "+faststart", self.current_file]
        try:
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            os.remove(self.video_temp_path)
            os.remove(self.audio_temp_path)
        except Exception:
            # Muxing failed -- keep the video-only temp file rather than lose the recording.
            shutil.move(self.video_temp_path, self.current_file)
            self._cleanup_temp_audio()
            messagebox.showwarning(APP_NAME, "Couldn't combine audio with this recording; "
                                              "saved as video-only instead.")

    def _apply_noise_reduction(self, wav_path):
        """Clean steady background noise (fans, hiss, hum) from the recorded
        audio using spectral gating (the `noisereduce` library). This is a
        classic signal-processing technique, not a deep-learning model: it
        works well on constant noise, less so on voices/music in the
        background. If anything goes wrong the original audio is kept."""
        if nr is None:
            messagebox.showwarning(APP_NAME, "Noise reduction isn't available in this build; "
                                              "audio was saved unchanged.")
            return
        try:
            with wave.open(wav_path, "rb") as wf:
                sample_rate = wf.getframerate()
                raw = wf.readframes(wf.getnframes())
            audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
            if audio.size == 0:
                return
            # Stationary mode at 80% strength removes fan/hiss without the
            # "underwater" sound full-strength reduction gives voices.
            try:
                cleaned = nr.reduce_noise(y=audio, sr=sample_rate, stationary=True,
                                          prop_decrease=0.8)
            except TypeError:
                cleaned = nr.reduce_noise(y=audio, sr=sample_rate)
            cleaned = np.clip(cleaned, -32768, 32767).astype(np.int16)
            with wave.open(wav_path, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sample_rate)
                wf.writeframes(cleaned.tobytes())
        except Exception:
            pass  # keep the original audio rather than risk losing the recording

    def _cleanup_temp_audio(self):
        if self.audio_temp_path and os.path.exists(self.audio_temp_path):
            try:
                os.remove(self.audio_temp_path)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Image processing: color tone + auto-zoom (applied to every frame,
    # so they affect both the live preview and the saved recording)
    # ------------------------------------------------------------------
    def _apply_color_tone(self, frame):
        tone = self._fx.get("tone")
        if tone == "Normal" or not tone:
            return frame
        if tone == "Grayscale":
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
        if tone == "Sepia":
            kernel = np.array([[0.272, 0.534, 0.131],
                                [0.349, 0.686, 0.168],
                                [0.393, 0.769, 0.189]])
            sepia = cv2.transform(frame, kernel)
            return np.clip(sepia, 0, 255).astype(np.uint8)
        if tone == "Warm":
            b, g, r = cv2.split(frame)
            r = cv2.add(r, 15)
            b = cv2.subtract(b, 15)
            return cv2.merge((b, g, r))
        if tone == "Cool":
            b, g, r = cv2.split(frame)
            b = cv2.add(b, 15)
            r = cv2.subtract(r, 15)
            return cv2.merge((b, g, r))
        if tone == "Vivid":
            hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV).astype(np.int16)
            hsv[..., 1] = np.clip(hsv[..., 1] * 1.4, 0, 255)
            return cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR)
        return frame

    def _get_face_cascade(self):
        """Lazily load OpenCV's bundled Haar face detector. Returns None
        (and disables the feature quietly) if the cascade file can't be
        found -- e.g. it wasn't bundled into a PyInstaller build."""
        if self._face_cascade_tried:
            return self._face_cascade
        self._face_cascade_tried = True
        try:
            cascade_path = os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml")
            if os.path.exists(cascade_path):
                cascade = cv2.CascadeClassifier(cascade_path)
                if not cascade.empty():
                    self._face_cascade = cascade
        except Exception:
            self._face_cascade = None
        return self._face_cascade

    def _apply_auto_zoom(self, frame):
        """Simple 'smart focus': detect the largest face (OpenCV Haar
        cascade -- not a deep-learning model) and smoothly crop/zoom
        toward it. Falls back to the untouched frame if no face is found
        or the cascade isn't available."""
        if not self._fx.get("zoom"):
            self._zoom_box = None
            return frame

        cascade = self._get_face_cascade()
        if cascade is None:
            return frame

        h, w = frame.shape[:2]

        # Only run detection every few frames -- it's the slow part -- and
        # reuse the last smoothed box in between for a steady preview.
        self._zoom_skip_counter = (self._zoom_skip_counter + 1) % 5
        if self._zoom_skip_counter == 0 or self._zoom_box is None:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            faces = cascade.detectMultiScale(gray, scaleFactor=1.2, minNeighbors=5,
                                              minSize=(80, 80))
            if len(faces) > 0:
                fx, fy, fw, fh = max(faces, key=lambda f: f[2] * f[3])
                pad_w, pad_h = fw * 1.8, fh * 2.6
                cx, cy = fx + fw / 2, fy + fh / 2
                target = (
                    max(0, cx - pad_w / 2), max(0, cy - pad_h / 2),
                    min(w, cx + pad_w / 2), min(h, cy + pad_h / 2),
                )
                if self._zoom_box is None:
                    self._zoom_box = target
                else:
                    alpha = 0.25  # smoothing factor -- lower = smoother/slower to react
                    self._zoom_box = tuple(
                        alpha * t + (1 - alpha) * c for t, c in zip(target, self._zoom_box)
                    )

        if self._zoom_box is None:
            return frame
        x1, y1, x2, y2 = (int(v) for v in self._zoom_box)
        if x2 - x1 < 20 or y2 - y1 < 20:
            return frame
        cropped = frame[y1:y2, x1:x2]
        return cv2.resize(cropped, (w, h))

    # ------------------------------------------------------------------
    # Background effect: simple classic-CV blur/replace (not AI segmentation)
    #
    # How it works: the user clicks "Calibrate" while stepping out of frame,
    # which stores a clean reference image of the empty background. From
    # then on, any pixel that differs enough from that reference is treated
    # as "foreground" (the person) and kept sharp; everything else is
    # blurred or swapped for a chosen image. This is quick and needs no
    # extra ML libraries, but it only works well with a mostly-static
    # background and stable lighting -- moving background objects, or
    # anything else that changes in the room, will show through as
    # "foreground". A proper AI-based version (e.g. mediapipe selfie
    # segmentation) can replace this later if needed.
    # ------------------------------------------------------------------
    def _on_bg_mode_change(self, _event):
        mode = self.bg_mode_var.get()
        if mode != "None" and self.bg_reference is None:
            messagebox.showinfo(
                APP_NAME,
                "Background effects need a reference picture of your empty background.\n\n"
                "1. Click \"Calibrate\"\n"
                "2. Step completely out of the camera's view for 2 seconds\n"
                "3. Step back in -- the background will now be blurred/replaced.\n\n"
                "Until you calibrate, no effect is applied. Re-calibrate any time the "
                "camera moves or the lighting changes."
            )

    # ------------------------------------------------------------------
    # Compact mode: a slim always-on-top toolbar (like ApowerREC's) so the
    # user can keep recording controls handy while working in other apps.
    # ------------------------------------------------------------------
    def _build_compact_frame(self):
        frame = tk.Frame(self.root, bg=COLOR_HEADER)
        self.compact_frame = frame   # NOT packed yet -- shown only in compact mode

        logo_img = self._get_logo_image(30)
        if logo_img is not None:
            logo = tk.Label(frame, image=logo_img, bg=COLOR_HEADER)
            logo.image = logo_img
            logo.pack(side="left", padx=(12, 4))

        canvas = tk.Canvas(frame, width=250, height=50, bg=COLOR_HEADER, highlightthickness=0,
                           bd=0, cursor="hand2")
        canvas.pack(side="left", padx=6, pady=12)
        self._transport_canvases.append(canvas)
        canvas._hover_idx = None
        canvas.bind("<Button-1>", self._on_transport_click)
        canvas.bind("<Motion>", self._on_transport_motion)
        canvas.bind("<Leave>", self._on_transport_leave)
        canvas.bind("<Configure>", lambda e: self._draw_buttons_on(e.widget))

        right = tk.Frame(frame, bg=COLOR_HEADER)
        right.pack(side="left", fill="y", padx=(6, 12))
        self.time_label_compact = tk.Label(right, text="00:00:00", font=TK_FONT_LABEL,
                                           fg=COLOR_TEXT, bg=COLOR_HEADER)
        self.time_label_compact.pack(pady=(12, 4))
        RoundButton(right, text="Expand", command=self._toggle_compact_mode, width=84, height=28,
                    radius=14, fill=COLOR_PILL_BTN, hover=COLOR_PILL_BTN_HOVER,
                    bg=COLOR_HEADER).pack()

        self._draw_transport_buttons()

    def _parse_geometry(self, geom):
        """Parse a Tk geometry string 'WxH+X+Y' into (w, h, x, y)."""
        m = re.match(r"^(\d+)x(\d+)([+-]-?\d+)([+-]-?\d+)$", geom or "")
        if not m:
            return None
        return int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))

    def _animate_geometry(self, target_w, target_h, target_x=None, target_y=None,
                          duration_ms=220, on_done=None):
        """Smoothly ease the window from its current size/position to the target."""
        if self._anim_after_id is not None:
            try:
                self.root.after_cancel(self._anim_after_id)
            except Exception:
                pass
            self._anim_after_id = None

        self.root.update_idletasks()
        parsed = self._parse_geometry(self.root.geometry())
        if parsed is None:
            start_w, start_h = self.root.winfo_width(), self.root.winfo_height()
            start_x, start_y = self.root.winfo_x(), self.root.winfo_y()
        else:
            start_w, start_h, start_x, start_y = parsed

        if target_x is None:
            target_x = start_x
        if target_y is None:
            target_y = start_y

        # Relax constraints while animating so intermediate sizes aren't clamped
        self.root.resizable(True, True)
        self.root.minsize(1, 1)

        dur = max(duration_ms / 1000.0, 0.01)
        t0 = None

        def step():
            nonlocal t0
            now = time.monotonic()
            if t0 is None:
                t0 = now
            p = min((now - t0) / dur, 1.0)
            # ease-out cubic: fast start, smooth settle
            eased = 1.0 - (1.0 - p) ** 3
            w = int(round(start_w + (target_w - start_w) * eased))
            h = int(round(start_h + (target_h - start_h) * eased))
            x = int(round(start_x + (target_x - start_x) * eased))
            y = int(round(start_y + (target_y - start_y) * eased))
            try:
                self.root.geometry(f"{w}x{h}{x:+d}{y:+d}")
            except tk.TclError:
                return
            if p < 1.0:
                self._anim_after_id = self.root.after(12, step)
            else:
                self._anim_after_id = None
                if on_done:
                    on_done()

        # Start on the next tick so window-flag changes (-topmost / resizable)
        # finish before t0 is captured, avoiding a jump on the first frame.
        self._anim_after_id = self.root.after(1, step)

    def _toggle_compact_mode(self):
        if not self.compact_mode:
            self._saved_geometry = self.root.geometry()
            self.header_frame.pack_forget()
            self.body_frame.pack_forget()
            self.bottom_bar_frame.pack_forget()
            self.compact_mode = True

            def finish_compact():
                if not self.compact_mode:
                    return
                self.compact_frame.pack(fill="both", expand=True)
                self.root.minsize(300, 80)
                self.root.resizable(False, False)
                try:
                    self.root.attributes("-topmost", True)   # float above other apps
                except Exception:
                    pass
                self._draw_transport_buttons()

            self._animate_geometry(480, 80, duration_ms=220, on_done=finish_compact)
        else:
            self.compact_mode = False
            self.compact_frame.pack_forget()
            try:
                self.root.attributes("-topmost", False)
            except Exception:
                pass
            saved = self._parse_geometry(self._saved_geometry)
            tw, th, tx, ty = saved if saved else (1320, 760, None, None)

            def finish_expand():
                if self.compact_mode or self.mini_mode:
                    return
                # same packing order as _build_ui: header, bottom bar, then the expanding body
                self.header_frame.pack(fill="x", side="top")
                self.bottom_bar_frame.pack(fill="x", side="bottom", padx=14, pady=(0, 14))
                self.body_frame.pack(fill="both", expand=True, padx=14, pady=(6, 12))
                self.root.resizable(True, True)
                self.root.minsize(MIN_W, MIN_H)

            self._animate_geometry(tw, th, tx, ty, duration_ms=220, on_done=finish_expand)

    # ------------------------------------------------------------------
    # Mini mode: shrinks the window to a one-row toolbar --
    #   [ status + timer ]  [ Record | Pause | Stop ]  [ expand ]
    # ------------------------------------------------------------------
    def _build_mini_frame(self):
        frame = tk.Frame(self.root, bg=COLOR_BG)
        self.mini_frame = frame      # NOT packed yet -- shown only in mini mode

        readout = tk.Frame(frame, bg=COLOR_BG, width=96)
        readout.pack(side="left", fill="y", padx=(16, 6))
        readout.pack_propagate(False)
        stack = tk.Frame(readout, bg=COLOR_BG)
        stack.pack(expand=True, fill="x")
        status = tk.Frame(stack, bg=COLOR_BG)
        status.pack(fill="x")
        self.mini_status_dot = tk.Label(status, text="\u25CF", font=TK_FONT_TINY,
                                        fg=COLOR_GREEN, bg=COLOR_BG)
        self.mini_status_dot.pack(side="left")
        self.mini_status_text = tk.Label(status, text="Ready", font=TK_FONT_TINY_BOLD,
                                         fg=COLOR_TEXT_MUTED, bg=COLOR_BG)
        self.mini_status_text.pack(side="left", padx=(3, 0))
        self.mini_time_label = tk.Label(stack, text="00:00:00", font=TK_FONT_TIMER,
                                        fg=COLOR_TEXT_FAINT, bg=COLOR_BG, anchor="w")
        self.mini_time_label.pack(fill="x")

        expand = RoundButton(frame, text="\u2922", font=TK_FONT_LABEL, width=34, height=34,
                             radius=10, fill=COLOR_PANEL, hover=COLOR_BTN_SLATE_HOVER,
                             fg=COLOR_TEXT_MUTED, command=self._toggle_mini_mode)
        expand.pack(side="right", padx=(8, 14))
        Tooltip(expand, "ขยายจอ")

        canvas = tk.Canvas(frame, width=300, height=44, bg=COLOR_BG,
                           highlightthickness=0, bd=0, cursor="hand2")
        canvas.pack(side="left", fill="x", expand=True, pady=14)
        self._transport_canvases.append(canvas)
        canvas._hover_idx = None
        canvas.bind("<Button-1>", self._on_transport_click)
        canvas.bind("<Motion>", self._on_transport_motion)
        canvas.bind("<Leave>", self._on_transport_leave)
        canvas.bind("<Configure>", lambda e: self._draw_buttons_on(e.widget))

        self._draw_transport_buttons()

    def _toggle_mini_mode(self):
        if not self.mini_mode:
            if self.compact_mode:
                self.compact_frame.pack_forget()
                self.compact_mode = False
            else:
                self._saved_geometry = self.root.geometry()
                try:
                    self._saved_fullscreen = bool(self.root.attributes("-fullscreen"))
                except Exception:
                    self._saved_fullscreen = False
                try:
                    self._saved_state = self.root.state()
                except Exception:
                    self._saved_state = None
                if self._saved_fullscreen:
                    try:
                        self.root.attributes("-fullscreen", False)
                    except Exception:
                        pass
                if self._saved_state == "zoomed":
                    try:
                        self.root.state("normal")
                    except Exception:
                        pass
                self.header_frame.pack_forget()
                self.body_frame.pack_forget()
                self.bottom_bar_frame.pack_forget()

            self.mini_mode = True

            def finish_mini():
                if not self.mini_mode:
                    return
                self.mini_frame.pack(fill="both", expand=True)
                self.root.minsize(470, 72)
                self.root.resizable(False, False)
                try:
                    self.root.attributes("-topmost", True)
                except Exception:
                    pass
                self._draw_transport_buttons()

            self._animate_geometry(470, 72, duration_ms=220, on_done=finish_mini)
        else:
            self.mini_mode = False
            self.mini_frame.pack_forget()
            try:
                self.root.attributes("-topmost", False)
            except Exception:
                pass
            saved = self._parse_geometry(self._saved_geometry)
            tw, th, tx, ty = saved if saved else (1320, 760, None, None)

            def finish_restore():
                if self.mini_mode or self.compact_mode:
                    return
                self.header_frame.pack(fill="x", side="top")
                self.bottom_bar_frame.pack(fill="x", side="bottom", padx=14, pady=(0, 14))
                self.body_frame.pack(fill="both", expand=True, padx=14, pady=(6, 12))
                self.root.resizable(True, True)
                self.root.minsize(MIN_W, MIN_H)
                if self._saved_state == "zoomed":
                    try:
                        self.root.state("zoomed")
                    except Exception:
                        pass
                if self._saved_fullscreen:
                    try:
                        self.root.attributes("-fullscreen", True)
                    except Exception:
                        pass

            self._animate_geometry(tw, th, tx, ty, duration_ms=220, on_done=finish_restore)

    def _set_timer_text(self, text):
        self.time_label.config(text=text)
        base = getattr(self, "_header_status_base", "Ready")
        if base != "Ready":
            self.header_status_text.config(text=f"{base}  \u00B7  {text}")
        if self.time_label_compact is not None:
            self.time_label_compact.config(text=text)
        if getattr(self, "mini_time_label", None) is not None:
            self.mini_time_label.config(text=text)

    def _calibrate_background(self):
        if self._last_raw_frame is None:
            messagebox.showwarning(APP_NAME, "Camera isn't ready yet -- try again in a moment.")
            return
        self.bg_status_var.set("Step out of frame... capturing in 2s")

        def capture_now():
            if self._last_raw_frame is not None:
                self.bg_reference = self._last_raw_frame.copy()
                self.bg_status_var.set("Background calibrated \u2713")
            else:
                self.bg_status_var.set("Calibration failed -- try again")

        self.root.after(2000, capture_now)

    def _choose_background_image(self):
        path = filedialog.askopenfilename(
            title="Choose a background image",
            filetypes=[("Image files", "*.jpg *.jpeg *.png *.bmp"), ("All files", "*.*")],
        )
        if not path:
            return
        img = cv2.imread(path)
        if img is None:
            messagebox.showerror(APP_NAME, "Could not read that image file.")
            return
        self.bg_replace_image = img
        self.bg_mode_var.set("Replace Image")
        self.bg_status_var.set(f"Using: {os.path.basename(path)}")

    def _apply_background_effect(self, frame):
        mode = self._fx.get("bg_mode", "None")
        if mode == "None" or self.bg_reference is None:
            return frame
        if self.bg_reference.shape != frame.shape:
            # Resolution changed since calibration -- reference no longer
            # matches; skip the effect rather than produce garbage output.
            return frame

        # Compare in grayscale, after compensating for global brightness
        # shifts (webcams auto-adjust exposure when you move in/out of
        # frame, which would otherwise make *everything* look "different").
        gray_f = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
        gray_r = cv2.cvtColor(self.bg_reference, cv2.COLOR_BGR2GRAY).astype(np.float32)
        gray_f = cv2.GaussianBlur(gray_f, (5, 5), 0)
        gray_r = cv2.GaussianBlur(gray_r, (5, 5), 0)
        gray_f = gray_f - (np.median(gray_f) - np.median(gray_r))
        gray_diff = np.clip(np.abs(gray_f - gray_r), 0, 255).astype(np.uint8)
        threshold = int(self._fx.get("bg_sens", 25))
        _, mask = cv2.threshold(gray_diff, threshold, 255, cv2.THRESH_BINARY)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
        mask = cv2.GaussianBlur(mask, (21, 21), 0)
        mask_f = (mask.astype(np.float32) / 255.0)[..., None]

        if mode == "Replace Image" and self.bg_replace_image is not None:
            bg = self.bg_replace_image
            if bg.shape[:2] != frame.shape[:2]:
                bg = cv2.resize(bg, (frame.shape[1], frame.shape[0]))
        else:
            bg = cv2.GaussianBlur(frame, (35, 35), 0)

        blended = frame.astype(np.float32) * mask_f + bg.astype(np.float32) * (1 - mask_f)
        return blended.astype(np.uint8)

    # ------------------------------------------------------------------
    # CPU / RAM stats (updates on its own 1-second timer)
    # ------------------------------------------------------------------
    def _update_system_stats(self):
        if psutil is not None and self.cpu_ram_label is not None:
            try:
                cpu = psutil.cpu_percent(interval=None)
                ram = psutil.virtual_memory().percent
                self.cpu_ram_label.config(text=f"CPU: {cpu:.0f}%   RAM: {ram:.0f}%")
            except Exception:
                self.cpu_ram_label.config(text="CPU: N/A   RAM: N/A")
        elif self.cpu_ram_label is not None:
            self.cpu_ram_label.config(text="CPU: N/A   RAM: N/A")
        self.root.after(1000, self._update_system_stats)

    # ------------------------------------------------------------------
    # UI loop: timer + preview only. Capture, effects and file writing run on
    # their own threads (_capture_loop / _process_loop / writer loops).
    # ------------------------------------------------------------------
    def _update_frame(self):
        started = time.time()
        if self.recording:
            secs = max(self._current_media_time(), 0.0)
            self.record_seconds = secs
            if int(secs) != self._last_timer_sec:
                self._last_timer_sec = int(secs)
                text = format_hms(secs)
                self._set_timer_text(text)
                self.file_dur_label.config(text=text)
                self.progress["value"] = (int(secs) % 60) / 60 * 100

        item = self._latest_processed
        # Preview is hidden in compact/mini mode and paused while animating
        if (item is not None and item[0] != self._shown_seq
                and not self.compact_mode and not self.mini_mode
                and self._anim_after_id is None
                and started - self._last_preview_at >= 1 / 30.0):
            self._shown_seq = item[0]
            self._last_preview_at = started
            self._render_preview(item[1])

        self.root.after(10, self._update_frame)

    def _render_preview(self, bgr_frame):
        cv = self.video_canvas
        cw, ch = cv.winfo_width(), cv.winfo_height()
        if cw < 80 or ch < 80:
            return

        # scale the frame to fit the pane (aspect ratio preserved, centred)
        margin = 8
        avail_w, avail_h = cw - 2 * margin, ch - 2 * margin
        fh, fw = bgr_frame.shape[:2]
        ratio = fw / float(fh)
        if avail_w / float(avail_h) > ratio:
            new_h, new_w = avail_h, int(avail_h * ratio)
        else:
            new_w, new_h = avail_w, int(avail_w / ratio)
        new_w, new_h = max(new_w, 2), max(new_h, 2)
        small = cv2.resize(bgr_frame, (new_w, new_h), interpolation=cv2.INTER_AREA)
        img = Image.fromarray(cv2.cvtColor(small, cv2.COLOR_BGR2RGB)).convert("RGBA")
        draw = ImageDraw.Draw(img, "RGBA")

        # translucent "pills" on top of the picture
        if self.recording:
            blink_on = int(time.time() * 2) % 2 == 0 or self.paused
            dot = (239, 68, 68, 255) if blink_on else (127, 29, 29, 255)
            label = "PAUSED" if self.paused else "REC"
            draw_pill(draw, 14, 12, f"{label}  {format_hms(self.record_seconds)}",
                      PIL_FONT_LABEL, anchor="lt", dot=dot)

        if self.recording:
            shown_fps = self.record_target_fps
        else:
            shown_fps = self._measured_fps if self._measured_fps > 1 else self.fps
        draw_pill(draw, new_w - 14, 12, f"{shown_fps:.0f} FPS", PIL_FONT_LABEL, anchor="rt")

        res_text = f"Resolution: {self.target_w}x{self.target_h}"
        draw_pill(draw, new_w - 14, new_h - 12, res_text, PIL_FONT_SMALL, anchor="rb")

        img.putalpha(rounded_mask(new_w, new_h, 16))     # rounded video corners

        photo = ImageTk.PhotoImage(img)
        if self._placeholder_item is not None:
            cv.delete(self._placeholder_item)
            self._placeholder_item = None
        cv.coords(self._video_item, cw // 2, ch // 2)
        cv.itemconfigure(self._video_item, image=photo)
        self._preview_photo = photo  # keep a reference

    # ------------------------------------------------------------------
    # Recent recordings panel
    # ------------------------------------------------------------------
    def _get_video_duration(self, path):
        cap = cv2.VideoCapture(path)
        fps = cap.get(cv2.CAP_PROP_FPS) or 30
        frame_count = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
        cap.release()
        return frame_count / fps if fps else 0

    def _get_thumbnail(self, path, badge=None):
        cap = cv2.VideoCapture(path)
        ret, frame = cap.read()
        cap.release()
        if not ret:
            img = Image.new("RGB", (THUMB_W, THUMB_H), "#1e2a40")
        else:
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            img = Image.fromarray(rgb).resize((THUMB_W, THUMB_H), Image.LANCZOS)
        img = img.convert("RGBA")
        if badge:
            draw = ImageDraw.Draw(img, "RGBA")
            tw = draw.textlength(badge, font=PIL_FONT_BADGE)
            x1, y1 = THUMB_W - 4, THUMB_H - 4
            draw.rounded_rectangle((x1 - tw - 8, y1 - 14, x1, y1), radius=4, fill=(0, 0, 0, 170))
            draw.text((x1 - 4, y1 - 7), badge, font=PIL_FONT_BADGE, fill="#ffffff", anchor="rm")
        img.putalpha(rounded_mask(THUMB_W, THUMB_H, 9))   # rounded thumbnail corners
        photo = ImageTk.PhotoImage(img)
        self.thumb_cache.append(photo)
        return photo

    def _refresh_recent_list(self):
        for widget in self.recent_list_frame.winfo_children():
            widget.destroy()
        self.thumb_cache.clear()

        files = sorted(glob.glob(os.path.join(OUTPUT_DIR, "*.mp4")),
                        key=os.path.getmtime, reverse=True)
        files = [f for f in files if "_video_temp" not in os.path.basename(f)]
        self.recent_count_label.config(text=str(len(files)) if files else "")

        if not files:
            tk.Label(self.recent_list_frame, text="No recordings yet",
                     font=TK_FONT_SMALL, fg=COLOR_TEXT, bg=COLOR_PANEL).pack(pady=(28, 2))
            tk.Label(self.recent_list_frame, text="Press Record to capture your first clip",
                     font=TK_FONT_TINY, fg=COLOR_TEXT_MUTED, bg=COLOR_PANEL).pack()
            return

        for path in files[:20]:
            self._add_recent_item(path)

    def _add_recent_item(self, path):
        item = RoundedFrame(self.recent_list_frame, fill=COLOR_CARD_ITEM, radius=12,
                            height=THUMB_H + 20)
        item.pack(fill="x", pady=(0, 8))
        inner = item.inner
        inner.configure(cursor="hand2")

        seconds = self._get_video_duration(path)
        badge = f"{int(seconds) // 60}:{int(seconds) % 60:02d}"
        thumb = self._get_thumbnail(path, badge)
        thumb_label = tk.Label(inner, image=thumb, bg=COLOR_CARD_ITEM, bd=0)
        thumb_label.pack(side="left", padx=(4, 10), pady=4)

        # Trim (scissors) button: hidden until the pointer is over the row so the
        # file name keeps its full width the rest of the time.
        trim_btn = RoundButton(inner, text="\u2702", font=TK_FONT_SMALL, width=30, height=26,
                               radius=8, fill=COLOR_BTN_SLATE, hover=COLOR_BRAND,
                               bg=COLOR_CARD_ITEM_HOVER,
                               command=lambda p=path: self._open_trim_dialog(p))
        Tooltip(trim_btn, "Trim a copy")

        info = tk.Frame(inner, bg=COLOR_CARD_ITEM)
        info.pack(side="left", fill="both", expand=True, padx=(0, 6))
        text_block = tk.Frame(info, bg=COLOR_CARD_ITEM)
        text_block.pack(expand=True, fill="x")      # expand without fill -> vertically centred

        name = os.path.basename(path)
        tk.Label(text_block, text=name, font=(UI_FONT, 9 + _FS, "bold"), fg=COLOR_TEXT,
                 bg=COLOR_CARD_ITEM, anchor="w", justify="left",
                 wraplength=184).pack(fill="x")

        mtime = datetime.fromtimestamp(os.path.getmtime(path)).strftime("%b %d, %Y  %H:%M")
        tk.Label(text_block, text=mtime, font=TK_FONT_MUTED,
                 fg=COLOR_TEXT_MUTED, bg=COLOR_CARD_ITEM, anchor="w").pack(fill="x")

        clickable = [item, inner, thumb_label, info, text_block] + list(text_block.winfo_children())
        for widget in clickable:
            widget.bind("<Button-1>", lambda e, p=path: open_in_file_explorer(p))
            widget.configure(cursor="hand2")
        tinted = [inner, thumb_label, info, text_block] + list(text_block.winfo_children())

        def pointer_inside():
            w = self.root.winfo_containing(*self.root.winfo_pointerxy())
            return w is not None and str(w).startswith(str(item))

        def show_trim(_e=None):
            item.set_fill(COLOR_CARD_ITEM_HOVER)
            for w in tinted:
                w.configure(bg=COLOR_CARD_ITEM_HOVER)
            trim_btn.place(relx=1.0, x=-6, rely=0.5, anchor="e")
            trim_btn.lift()

        def hide_trim(_e=None):
            if not pointer_inside():
                item.set_fill(COLOR_CARD_ITEM)
                for w in tinted:
                    w.configure(bg=COLOR_CARD_ITEM)
                trim_btn.place_forget()

        for widget in clickable + [trim_btn]:
            widget.bind("<Enter>", show_trim, add="+")
            widget.bind("<Leave>", hide_trim, add="+")

    # ------------------------------------------------------------------
    # Misc actions
    # ------------------------------------------------------------------
    def _open_trim_dialog(self, path):
        duration = self._get_video_duration(path)
        if duration <= 0:
            messagebox.showerror(APP_NAME, "Could not read this video's length.")
            return

        win = tk.Toplevel(self.root)
        win.title(f"Trim - {os.path.basename(path)}")
        win.geometry("400x250")
        win.configure(bg=COLOR_PANEL)
        win.resizable(False, False)

        tk.Label(win, text=os.path.basename(path), font=TK_FONT_CARD_TITLE,
                 bg=COLOR_PANEL, fg=COLOR_TEXT).pack(anchor="w", padx=18, pady=(16, 0))
        tk.Label(win, text=f"Full length {format_hms(duration)}", font=TK_FONT_MUTED,
                 bg=COLOR_PANEL, fg=COLOR_TEXT_MUTED).pack(anchor="w", padx=18, pady=(0, 10))

        start_var = tk.DoubleVar(value=0)
        end_var = tk.DoubleVar(value=duration)

        for title, var in (("Start", start_var), ("End", end_var)):
            row = tk.Frame(win, bg=COLOR_PANEL)
            row.pack(fill="x", padx=18, pady=(4, 0))
            tk.Label(row, text=title, font=TK_FONT_SMALL, bg=COLOR_PANEL,
                     fg=COLOR_TEXT_MUTED).pack(side="left")
            value = tk.Label(row, font=TK_FONT_SMALL, bg=COLOR_PANEL, fg=COLOR_TEXT)
            value.pack(side="right")
            var.trace_add("write", lambda *_, v=var, lbl=value: lbl.config(text=f"{v.get():.1f} s"))
            var.set(var.get())
            FlatSlider(win, var, 0, duration, resolution=0.1, bg=COLOR_PANEL).pack(
                fill="x", padx=12)

        def do_trim():
            start, end = start_var.get(), end_var.get()
            if end <= start:
                messagebox.showerror(APP_NAME, "End time must be after start time.")
                return
            cap = cv2.VideoCapture(path)
            fps = cap.get(cv2.CAP_PROP_FPS) or 30
            w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            start_frame = int(start * fps)
            end_frame = int(end * fps)
            cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame)

            base, ext = os.path.splitext(path)
            out_path = f"{base}_trimmed{ext}"
            fourcc = cv2.VideoWriter_fourcc(*"mp4v")
            writer = cv2.VideoWriter(out_path, fourcc, fps, (w, h))

            idx = start_frame
            while idx < end_frame:
                ok, fr = cap.read()
                if not ok:
                    break
                writer.write(fr)
                idx += 1
            writer.release()
            cap.release()
            win.destroy()
            self._refresh_recent_list()
            messagebox.showinfo(APP_NAME, f"Saved trimmed copy:\n{os.path.basename(out_path)}")

        btns = tk.Frame(win, bg=COLOR_PANEL)
        btns.pack(fill="x", side="bottom", padx=18, pady=16)
        RoundButton(btns, text="Save Trimmed Copy", command=do_trim, width=150, height=32,
                    radius=9, fill=COLOR_BRAND, hover="#3a8bd2", fg="#ffffff").pack(side="right")
        RoundButton(btns, text="Cancel", command=win.destroy, width=84, height=32,
                    radius=9).pack(side="right", padx=(0, 8))

    def _open_output_folder(self):
        open_in_file_explorer(OUTPUT_DIR)

    def _open_settings(self):
        win = tk.Toplevel(self.root)
        win.title("Settings")
        win.geometry("420x288")
        win.configure(bg=COLOR_PANEL)
        win.resizable(False, False)

        tk.Label(win, text="Output folder", font=TK_FONT_CARD_TITLE, bg=COLOR_PANEL,
                 fg=COLOR_TEXT).pack(anchor="w", padx=18, pady=(16, 0))
        tk.Label(win, text="New recordings are saved here", font=TK_FONT_MUTED, bg=COLOR_PANEL,
                 fg=COLOR_TEXT_MUTED).pack(anchor="w", padx=18, pady=(0, 8))

        path_var = tk.StringVar(value=OUTPUT_DIR)
        entry = tk.Entry(win, textvariable=path_var, width=42, font=TK_FONT_SMALL,
                         bg=COLOR_PANEL_ALT, fg=COLOR_TEXT, insertbackground=COLOR_TEXT,
                         relief="flat", highlightthickness=1, highlightbackground=COLOR_BORDER,
                         highlightcolor=COLOR_BRAND)
        entry.pack(padx=18, fill="x", ipady=5)

        sync_head = tk.Frame(win, bg=COLOR_PANEL)
        sync_head.pack(fill="x", padx=18, pady=(16, 0))
        tk.Label(sync_head, text="Audio sync", font=TK_FONT_CARD_TITLE, bg=COLOR_PANEL,
                 fg=COLOR_TEXT).pack(side="left")
        sync_value = tk.Label(sync_head, font=TK_FONT_SMALL, bg=COLOR_PANEL, fg=COLOR_TEXT)
        sync_value.pack(side="right")
        tk.Label(win, text="If the voice comes before the lips move, slide right (+)",
                 font=TK_FONT_MUTED, bg=COLOR_PANEL, fg=COLOR_TEXT_MUTED).pack(anchor="w", padx=18)

        def show_offset(*_):
            try:
                sync_value.config(text=f"{self.av_offset_ms_var.get():+.0f} ms")
            except tk.TclError:
                pass
        trace_id = self.av_offset_ms_var.trace_add("write", show_offset)
        win.bind("<Destroy>", lambda e: e.widget is win and
                 self.av_offset_ms_var.trace_remove("write", trace_id))
        show_offset()
        FlatSlider(win, self.av_offset_ms_var, -300, 300, resolution=10,
                   bg=COLOR_PANEL).pack(fill="x", padx=12)

        def browse():
            chosen = filedialog.askdirectory(initialdir=OUTPUT_DIR)
            if chosen:
                path_var.set(chosen)

        def save():
            global OUTPUT_DIR
            new_path = path_var.get().strip()
            if new_path:
                os.makedirs(new_path, exist_ok=True)
                OUTPUT_DIR = new_path
                self._refresh_recent_list()
            win.destroy()

        btns = tk.Frame(win, bg=COLOR_PANEL)
        btns.pack(fill="x", side="bottom", padx=18, pady=16)
        RoundButton(btns, text="Browse\u2026", command=browse, width=92, height=32,
                    radius=9).pack(side="left")
        RoundButton(btns, text="Save", command=save, width=92, height=32, radius=9,
                    fill=COLOR_BRAND, hover="#3a8bd2", fg="#ffffff").pack(side="right")

    def _on_close(self):
        if self.recording:
            if not messagebox.askyesno(APP_NAME, "A recording is in progress. Stop and quit?"):
                return
            self._stop_recording()
        self._capture_running = False
        with self._cap_lock:
            if self.cap is not None:
                self.cap.release()
                self.cap = None
        self.root.destroy()


def main():
    root = None
    try:
        root = tk.Tk()
        icon_path = resource_path(ICON_FILENAME)
        if os.path.exists(icon_path):
            try:
                root.iconbitmap(icon_path)
            except Exception:
                pass  # not fatal (e.g. unsupported on this platform) -- app still runs fine
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        app = CamRecApp(root)
        root.mainloop()
    except Exception:
        import traceback
        log_path = os.path.join(get_app_dir(), "nambrec_error.log")
        details = traceback.format_exc()
        try:
            with open(log_path, "w", encoding="utf-8") as f:
                f.write(details)
        except Exception:
            pass
        try:
            if root is not None:
                messagebox.showerror(
                    APP_NAME,
                    "NambRec hit an error on startup and needs to close.\n\n"
                    f"Details were saved to:\n{log_path}\n\n"
                    "Please share that file so this can be fixed."
                )
        except Exception:
            pass
        raise


if __name__ == "__main__":
    main()

"""Die Pille: kleine dunkle Anzeige unten am Bildschirm, über der Taskleiste.

Gezeichnet wird mit Pillow. Ein eigenes Windows-Fenster zeigt das Bild mit Transparenz je
Pixel (UpdateLayeredWindow), deshalb sind Rand und Schatten glatt. Es nimmt nie den Fokus und
lässt Klicks durch. Klappt das auf einem Rechner nicht, zeigt ein Tk-Fenster dasselbe Bild,
dann ohne Schatten und mit härterem Rand.

Es gibt nur einen Zeitgeber (_tick). Was zu sehen ist, ergibt sich jedes Mal neu aus dem
Zustand: der Ansicht darunter (_base) und einer Meldung auf Zeit darüber (_flash).
"""

import bisect
import contextlib
import ctypes
import functools
import logging
import math
import time
import tkinter as tk
from collections import deque
from ctypes import wintypes

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageTk

log = logging.getLogger(__name__)

PILL_BG = (28, 29, 33)
PILL_EDGE = (74, 76, 84)
TEXT_FG = (243, 243, 246)
MUTED_FG = (172, 175, 184)
FAINT_FG = (104, 107, 117)  # nur für Zierde, nie für Text
DOT_RECORD = (255, 98, 94)
COLORS = {"ok": (98, 205, 150), "error": (255, 134, 126), "info": (174, 180, 192), "busy": (244, 188, 84)}

# Maße in Pixeln bei 100 %; _screen() liefert die Skalierung dazu
HEIGHT = 40
RADIUS = 20
LINE_HEIGHT = 20
PADDING = 16         # links und rechts vom Inhalt
SHADOW = 20          # Platz rundherum für den Schatten
MARGIN_BOTTOM = 22   # Abstand zur Taskleiste
MAX_TEXT = 560       # breiter wird eine Zeile nicht
ICON = 18
FONT_SIZE, FONT_SIZE_SMALL, FONT_SIZE_KEY = 14, 13, 11
N_BARS, BAR_W, BAR_STEP, BAR_MAX = 28, 2, 4, 18

FADE_IN, FADE_OUT, MORPH = 0.14, 0.20, 0.18  # s
HINT_SECONDS = 4     # so lange steht der Esc-Hinweis am Anfang einer Aufnahme
LAST_SECONDS = 60    # ab hier zählt die Zeit rückwärts, bei kurzem Zeitlimit ab der Hälfte
FRAME_MS = 15        # während eines Übergangs
NEXT_MS = {"busy": 50, "record": 250}  # sonst; bei der Aufnahme geben die Pegel den Takt vor
RETRY = "erneut versuchen"  # darf beim Kürzen nie verloren gehen
SMOOTH = 4           # Formen in vierfacher Größe zeichnen und verkleinern: glatte Kanten


# ---- Windows ----

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
shcore = ctypes.WinDLL("shcore", use_last_error=True)


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
    ]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


def _declare(function, restype, *argtypes):
    function.restype, function.argtypes = restype, argtypes


_declare(user32.CreateWindowExW, wintypes.HWND, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
         ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
         wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID)
_declare(user32.DestroyWindow, wintypes.BOOL, wintypes.HWND)
_declare(user32.ShowWindow, wintypes.BOOL, wintypes.HWND, ctypes.c_int)
_declare(user32.SetWindowPos, wintypes.BOOL, wintypes.HWND, wintypes.HWND,
         ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT)
_declare(user32.UpdateLayeredWindow, wintypes.BOOL, wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
         ctypes.POINTER(wintypes.SIZE), wintypes.HDC, ctypes.POINTER(wintypes.POINT), wintypes.COLORREF,
         ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD)
_declare(user32.GetWindowLongPtrW, ctypes.c_ssize_t, wintypes.HWND, ctypes.c_int)
_declare(user32.SetWindowLongPtrW, ctypes.c_ssize_t, wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t)
_declare(user32.GetForegroundWindow, wintypes.HWND)
_declare(user32.MonitorFromWindow, wintypes.HMONITOR, wintypes.HWND, wintypes.DWORD)
_declare(user32.GetMonitorInfoW, wintypes.BOOL, wintypes.HMONITOR, ctypes.POINTER(MONITORINFO))
_declare(user32.SystemParametersInfoW, wintypes.BOOL, wintypes.UINT, wintypes.UINT, wintypes.LPVOID, wintypes.UINT)
_declare(user32.SetThreadDpiAwarenessContext, wintypes.HANDLE, wintypes.HANDLE)
_declare(shcore.GetDpiForMonitor, ctypes.HRESULT, wintypes.HMONITOR, ctypes.c_int,
         ctypes.POINTER(wintypes.UINT), ctypes.POINTER(wintypes.UINT))
_declare(gdi32.CreateCompatibleDC, wintypes.HDC, wintypes.HDC)
_declare(gdi32.CreateDIBSection, wintypes.HBITMAP, wintypes.HDC, ctypes.POINTER(BITMAPINFOHEADER), wintypes.UINT,
         ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD)
_declare(gdi32.SelectObject, wintypes.HGDIOBJ, wintypes.HDC, wintypes.HGDIOBJ)
_declare(gdi32.DeleteObject, wintypes.BOOL, wintypes.HGDIOBJ)
_declare(gdi32.DeleteDC, wintypes.BOOL, wintypes.HDC)

WS_POPUP = 0x80000000
WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW = 0x8, 0x20, 0x80
WS_EX_LAYERED, WS_EX_NOACTIVATE = 0x80000, 0x08000000
UNTOUCHABLE = WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE  # kein Klick, keine Taskleiste, kein Fokus
PER_MONITOR_V2 = wintypes.HANDLE(-4)


def _checked(result):
    if not result:
        raise ctypes.WinError(ctypes.get_last_error())
    return result


def _screen(monitor=None):
    """(Skalierung, Arbeitsfläche ohne Taskleiste, Bildschirm).

    Ohne Angabe, oder wenn es den angegebenen Bildschirm nicht mehr gibt: der mit dem aktiven Fenster.

    Fragt nur, wo dieses Fenster steht, nicht welches es ist (das darf nur flow.context).
    """
    info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    if not (monitor and user32.GetMonitorInfoW(monitor, info)):
        monitor = user32.MonitorFromWindow(user32.GetForegroundWindow(), 1)  # ohne Fenster: Hauptbildschirm
        _checked(user32.GetMonitorInfoW(monitor, info))
    dpi_x, dpi_y = wintypes.UINT(), wintypes.UINT()
    shcore.GetDpiForMonitor(monitor, 0, dpi_x, dpi_y)
    work = info.rcWork
    return dpi_x.value / 96, (work.left, work.top, work.right, work.bottom), monitor


def _animations_enabled():
    """Windows-Einstellung "Animationseffekte" (Barrierefreiheit)."""
    enabled = wintypes.BOOL(True)
    user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)  # SPI_GETCLIENTAREAANIMATION
    return bool(enabled.value)


class LayeredWindow:
    """Fenster mit Transparenz je Pixel, auf jedem Bildschirm scharf.

    Es rechnet immer in echten Pixeln, egal was für den Rest der App eingestellt ist.
    """

    def __init__(self):
        with self.real_pixels():
            self.hwnd = _checked(user32.CreateWindowExW(
                UNTOUCHABLE | WS_EX_LAYERED | WS_EX_TOPMOST, "Static", "Open-Whisper Anzeige", WS_POPUP,
                0, 0, 1, 1, None, None, None, None))
        self.visible = False

    @staticmethod
    @contextlib.contextmanager
    def real_pixels():
        before = user32.SetThreadDpiAwarenessContext(PER_MONITOR_V2)
        try:
            yield
        finally:
            user32.SetThreadDpiAwarenessContext(before)

    def present(self, img, x, y, alpha):
        header = BITMAPINFOHEADER(biSize=ctypes.sizeof(BITMAPINFOHEADER), biWidth=img.width, biHeight=-img.height,
                                  biPlanes=1, biBitCount=32)
        pixels = img.convert("RGBa").tobytes("raw", "BGRa")
        bits = ctypes.c_void_p()
        bitmap = old = None
        dc = _checked(gdi32.CreateCompatibleDC(None))
        try:
            bitmap = _checked(gdi32.CreateDIBSection(None, header, 0, bits, None, 0))
            ctypes.memmove(bits, pixels, len(pixels))
            old = _checked(gdi32.SelectObject(dc, bitmap))
            _checked(user32.UpdateLayeredWindow(
                self.hwnd, None, wintypes.POINT(x, y), wintypes.SIZE(*img.size), dc, wintypes.POINT(0, 0), 0,
                BLENDFUNCTION(0, 0, round(alpha * 255), 1), 2))
        finally:
            if old:
                gdi32.SelectObject(dc, old)
            if bitmap:
                gdi32.DeleteObject(bitmap)
            gdi32.DeleteDC(dc)
        if not self.visible:
            user32.ShowWindow(self.hwnd, 4)  # SW_SHOWNOACTIVATE
            user32.SetWindowPos(self.hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x13)  # nach vorn, ohne Fokus
            self.visible = True

    def hide(self):
        user32.ShowWindow(self.hwnd, 0)
        self.visible = False

    def close(self):
        user32.DestroyWindow(self.hwnd)


class TkWindow:
    """Ersatz, falls LayeredWindow scheitert: Eine Farbe gilt als durchsichtig."""

    KEY = (1, 2, 3)
    real_pixels = staticmethod(contextlib.nullcontext)

    def __init__(self, root):
        key = "#%02x%02x%02x" % self.KEY
        self.top = tk.Toplevel(root)
        self.top.withdraw()
        self.top.overrideredirect(True)
        self.top.attributes("-topmost", True)
        with contextlib.suppress(tk.TclError):  # dann wird die Pille eckig, bleibt aber nutzbar
            self.top.attributes("-transparentcolor", key)
        self.label = tk.Label(self.top, bg=key, borderwidth=0)
        self.label.pack()
        self.visible = False

    def present(self, img, x, y, alpha):
        solid = Image.new("RGB", img.size, self.KEY)
        solid.paste(img.convert("RGB"), mask=img.getchannel("A").point(lambda a: 255 * (a > 200)))
        self.photo = ImageTk.PhotoImage(solid, master=self.top)  # Tk hält das Bild nicht selbst fest
        self.label.configure(image=self.photo)
        self.top.geometry(f"{img.width}x{img.height}+{x}+{y}")
        self.top.attributes("-alpha", alpha)
        if not self.visible:
            self.top.update_idletasks()
            hwnd = int(self.top.wm_frame(), 16)
            user32.SetWindowLongPtrW(hwnd, -20, user32.GetWindowLongPtrW(hwnd, -20) | UNTOUCHABLE)
            self.top.deiconify()
            self.top.lift()
            self.visible = True

    def hide(self):
        self.top.withdraw()
        self.visible = False


# ---- Formen und Text ----

def _mix(a, b, t):
    """Farbe zwischen a (t=0) und b (t=1)."""
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b, strict=True))


@functools.lru_cache(maxsize=8)
def _font(size):
    try:
        return ImageFont.truetype("segoeui.ttf", size)
    except OSError:
        return ImageFont.load_default(size)


def _text_width(text, scale, size=FONT_SIZE):
    return _font(round(size * scale)).getlength(text) / scale


@functools.lru_cache(maxsize=16)
def _background(w, h, scale):
    """Leere Pille mit Rand und Schatten; ringsum bleibt SHADOW frei."""
    pad, size = round(SHADOW * scale), (w + 2 * round(SHADOW * scale), h + 2 * round(SHADOW * scale))

    def rounded(inset):
        big, i = Image.new("L", (w * SMOOTH, h * SMOOTH), 0), inset * SMOOTH
        ImageDraw.Draw(big).rounded_rectangle((i, i, big.width - 1 - i, big.height - 1 - i),
                                              radius=round(RADIUS * scale * SMOOTH) - i, fill=255)
        mask = Image.new("L", size, 0)
        mask.paste(big.reduce(SMOOTH), (pad, pad))
        return mask

    shape = rounded(0)
    shadow = ImageChops.offset(shape, 0, round(3 * scale)).filter(ImageFilter.GaussianBlur(6 * scale))
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    img.putalpha(shadow.point(lambda a: round(a * 0.38)))
    edge = Image.new("RGBA", size, PILL_EDGE)
    edge.putalpha(shape)
    img.alpha_composite(edge)
    img.paste(PILL_BG, mask=rounded(max(1, round(scale))))
    return img


@functools.lru_cache(maxsize=8)
def _dot(size):
    big = Image.new("L", (size * SMOOTH, size * SMOOTH), 0)
    ImageDraw.Draw(big).ellipse((0, 0, big.width - 1, big.height - 1), fill=255)
    return big.reduce(SMOOTH)


@functools.lru_cache(maxsize=4)
def _keycap(scale):
    """Umriss einer Taste."""
    big = Image.new("L", (round(29 * scale) * SMOOTH, round(18 * scale) * SMOOTH), 0)
    ImageDraw.Draw(big).rounded_rectangle((0, 0, big.width - 1, big.height - 1), radius=round(5 * scale * SMOOTH),
                                          outline=255, width=max(1, round(scale)) * SMOOTH)
    return big.reduce(SMOOTH)


@functools.lru_cache(maxsize=16)
def _icon(kind, scale):
    """Symbol als Maske. Jede Art hat ihre eigene Form, die Farbe ist nur Zugabe."""
    size = round(ICON * scale)
    big = Image.new("L", (size * SMOOTH, size * SMOOTH), 0)
    u = big.width / ICON
    draw = ImageDraw.Draw(big)

    def stroke(points, width, fill=0):
        points, r = [(x * u, y * u) for x, y in points], width * u / 2
        draw.line(points, fill=fill, width=round(2 * r))
        for x, y in points:
            draw.ellipse((x - r, y - r, x + r, y + r), fill=fill)

    if kind == "error":  # Warndreieck
        corners = [(9, 3), (15.8, 14.8), (2.2, 14.8)]
        draw.polygon([(x * u, y * u) for x, y in corners], fill=255)
        stroke([*corners, corners[0]], 2.6, fill=255)
        stroke([(9, 6.8), (9, 10.4)], 1.7)
        stroke([(9, 13.3)], 1.9)
        return big.reduce(SMOOTH)
    draw.ellipse((u, u, 17 * u, 17 * u), fill=255)
    if kind == "ok":  # Haken
        stroke([(5.5, 9.3), (8, 11.8), (12.6, 6.6)], 1.8)
    elif kind == "busy":  # Uhr
        stroke([(9, 4.8), (9, 9.3), (12, 11)], 1.7)
    else:  # i
        stroke([(9, 5.4)], 2)
        stroke([(9, 8.6), (9, 12.8)], 1.8)
    return big.reduce(SMOOTH)


@functools.lru_cache(maxsize=4)
def _wave_fade(size):
    """Zur Vergangenheit hin (links) wird die Welle blasser."""
    return Image.linear_gradient("L").rotate(90).resize(size).point(lambda v: min(255, 60 + round(v * 1.3)))


def _lines(text, font, width):
    """Text in ein bis zwei Zeilen. Was nicht passt, verliert die Mitte: Am Ende steht, was zu tun ist."""
    def fits(part):
        return font.getlength(part) <= width

    full = text = " ".join(text.split())
    if len(text) > 400:
        text = text[:200] + text[-200:]
    if fits(text):
        return [text]
    # so weit reicht die erste Zeile, ab hier passt der Rest in die zweite (Halbierungssuche, Messen ist teuer)
    head = bisect.bisect_right(range(len(text) + 1), width, key=lambda i: font.getlength(text[:i])) - 1
    rest = bisect.bisect_left(range(len(text) + 1), -width, key=lambda i: -font.getlength(text[i:]))
    gaps = [i for i in range(max(0, rest - 1), head + 1) if text[i] == " "]
    if gaps:  # möglichst gleich lange Zeilen, die zweite nicht mit Gedankenstrich beginnen
        best = min(gaps, key=lambda i: (text[i + 1] == "–", max(font.getlength(text[:i]), font.getlength(text[i:]))))
        return [text[:best], text[best + 1:]]
    tail = bisect.bisect_left(range(len(text) + 1), -width, key=lambda i: -font.getlength("… " + text[i:]))
    # an Wortgrenzen trennen, außer ein einzelnes langes Wort (Pfad) füllt die Zeile
    space = text.rfind(" ", 0, head + 1)
    head = space if space > head / 2 else head
    space = text.find(" ", tail)
    tail = space + 1 if 0 <= space < (tail + len(text)) / 2 else tail
    lines = [text[:head], "… " + text[tail:]]
    behind = full.find(" – ", full.find(RETRY)) if RETRY in full and RETRY not in " ".join(lines) else -1
    return lines if behind < 0 else _lines(full[:behind], font, width)  # lieber ohne den Nachsatz


# ---- Ansichten ----

class Picture:
    """Eine Pille mit Inhalt. Koordinaten in Pixeln bei 100 %, Ursprung ist die linke obere Ecke der Pille."""

    def __init__(self, width, scale, lines=1):
        self.scale, self.pad = scale, round(SHADOW * scale)
        self.size = math.ceil(width * scale), round((HEIGHT + (lines - 1) * LINE_HEIGHT) * scale)
        self.middle = self.size[1] / 2 / scale
        self.img = _background(*self.size, scale).copy()
        self.draw = ImageDraw.Draw(self.img)

    def paint(self, mask, x, color):
        """Maske in einer Farbe, senkrecht mittig."""
        top = self.pad + round((self.size[1] - mask.height) / 2)
        self.img.paste(color, (self.pad + round(x * self.scale), top), mask)

    def text(self, x, text, color, size=FONT_SIZE, dy=0):
        font = _font(round(size * self.scale))
        baseline = (self.middle + dy) * self.scale + 0.35 * font.size  # Großbuchstaben sind 0,7 em hoch
        self.draw.text((self.pad + round(x * self.scale), self.pad + round(baseline)), text,
                       fill=color, font=font, anchor="ls")

    def resized(self, size, opacity):
        """Bild in einer Pille anderer Größe, Inhalt links angeschlagen und teils eingeblendet."""
        if size == self.size and opacity >= 1:
            return self.img
        img = _background(*size, self.scale).copy()
        # nur die Fläche mit Inhalt übernehmen, Rand und Rundungen bringt die neue Größe mit
        inset, inset_y = round((PADDING - 2) * self.scale), round(6 * self.scale)
        w, h = min(size[0], self.size[0]) - 2 * inset, min(size[1], self.size[1]) - 2 * inset_y
        x, y = self.pad + inset, self.pad + (self.size[1] - h) // 2
        content = self.img.crop((x, y, x + w, y + h))
        changed = ImageChops.difference(content.convert("RGB"), Image.new("RGB", (w, h), PILL_BG)).convert("L")
        mask = changed.point(lambda v: 255 * (v > 0)).point(lambda v: round(v * opacity))
        img.paste(content, (x, self.pad + (size[1] - h) // 2), mask)
        return img


@functools.lru_cache(maxsize=4)
def _message(text, kind, scale, max_text):
    lines = _lines(text, _font(round(FONT_SIZE * scale)), max_text * scale)
    x = PADDING - 2 + ICON + 9
    p = Picture(x + max(_text_width(line, scale) for line in lines) + PADDING + 2, scale, len(lines))
    p.paint(_icon(kind, scale), PADDING - 2, COLORS.get(kind, COLORS["info"]))
    for i, line in enumerate(lines):
        p.text(x, line, TEXT_FG, dy=(i - (len(lines) - 1) / 2) * LINE_HEIGHT)
    return p


def _busy(text, scale, phase):
    """Drei Punkte, über die ein Leuchten wandert. Bei phase=None stehen sie still."""
    x = PADDING + 3 * 9 + 5
    p = Picture(x + _text_width(text, scale) + PADDING + 2, scale)
    for i in range(3):
        glow = 1.0 if phase is None else max(0.0, math.sin(phase * 4.2 - i * 0.9)) ** 2
        p.paint(_dot(round(5 * scale)), PADDING + 1 + i * 9, _mix(FAINT_FG, TEXT_FG, glow))
    p.text(x, text, TEXT_FG)
    return p


def _clock(seconds):
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def _wave(levels, shift, scale):
    """Die letzten Pegel als Balken; shift schiebt sie um Bruchteile eines Balkens nach links."""
    step, bar = round(BAR_STEP * scale) * SMOOTH, max(1, round(BAR_W * scale)) * SMOOTH
    big = Image.new("L", (N_BARS * step, round(BAR_MAX * scale) * SMOOTH), 0)
    draw = ImageDraw.Draw(big)
    offset = round(shift * step / SMOOTH) * SMOOTH  # ganze Pixel, sonst verschwimmt jedes zweite Bild
    for i, level in enumerate(levels):
        left, half = i * step - offset, max(bar, level * big.height) / 2
        draw.rounded_rectangle((left, big.height / 2 - half, left + bar - 1, big.height / 2 + half - 1),
                               radius=bar // 2, fill=255)
    wave = big.reduce(SMOOTH)
    return ImageChops.multiply(wave, _wave_fade(wave.size))


def _recording(scale, wave, elapsed, remaining, glow):
    last = remaining is not None and remaining <= min(LAST_SECONDS, (elapsed + remaining) / 2)
    timer = f"noch {_clock(math.ceil(max(0.0, remaining)))}" if last else _clock(elapsed)
    hint = 0.0 if last else min(1.0, max(0.0, (HINT_SECONDS - elapsed) / 0.3))
    x_wave = PADDING + 8 + 12
    x_time = x_wave + N_BARS * BAR_STEP + 11
    end = x_time + _text_width(timer, scale, FONT_SIZE_SMALL)
    x_key, x_hint = end + 14, end + 14 + 29 + 7
    if hint:
        end = x_hint + _text_width("bricht ab", scale, FONT_SIZE_SMALL)

    p = Picture(end + PADDING + 2, scale)
    p.paint(_dot(round(8 * scale)), PADDING, _mix(PILL_BG, DOT_RECORD, glow))
    p.paint(wave, x_wave, TEXT_FG)
    p.text(x_time, timer, COLORS["busy"] if last else TEXT_FG, FONT_SIZE_SMALL)
    if hint:
        p.paint(_keycap(scale), x_key, _mix(PILL_BG, FAINT_FG, hint))
        color = _mix(PILL_BG, MUTED_FG, hint)
        p.text(x_key + (29 - _text_width("Esc", scale, FONT_SIZE_KEY)) / 2, "Esc", color, FONT_SIZE_KEY)
        p.text(x_hint, "bricht ab", color, FONT_SIZE_SMALL)
    return p


# ---- Ablauf ----

RECORD = ("record",)


def _never_raise(method):
    """Ein Fehler in der Anzeige darf kein Diktat kosten: ins Log damit und weiter."""
    @functools.wraps(method)
    def wrapped(self, *args, **kwargs):
        try:
            method(self, *args, **kwargs)
        except Exception:
            if not self._failing:  # bei 20 Bildern je Sekunde reicht die erste Meldung
                log.exception("Fehler in der Anzeige (%s)", method.__name__)
            self._failing = True
            with contextlib.suppress(Exception):
                self._vanish()
    return wrapped


class Overlay:
    """Muss aus dem Tk-Hauptthread bedient werden (der Controller stellt das sicher)."""

    def __init__(self, root):
        self.root = root
        self.max_seconds = None  # Zeitlimit der nächsten Aufnahme, setzt die App vor show_recording()
        self._base = None        # RECORD | ("busy", Text) | ("message", Text, Art) | None
        self._flash = None       # ("message", Text, Art) | None
        self._flash_until = 0.0
        self._resume = False     # geht es nach der Meldung mit _base weiter?
        self._rec_started = 0.0
        self._levels = deque([0.0] * (N_BARS + 1), maxlen=N_BARS + 1)
        self._half = False       # zwei Pegel ergeben einen Balken
        self._job = None
        self._failing = False
        # was gerade auf dem Schirm ist
        self._shown = None       # Ansicht
        self._shown_since = 0.0
        self._picture = None
        self._size = None
        self._morph = (None, None, 0.0)  # (von Größe, zu Größe, Beginn)
        self._alpha = 0.0
        self._frame_at = 0.0
        self._scale, self._work, self._monitor = 1.0, (0, 0, 0, 0), None
        self._placed_at = 0.0
        self._animate = True
        self._layered = self._tk_window = None
        try:
            self._layered = LayeredWindow()
            root.bind("<Destroy>", lambda event: event.widget is root and self._layered.close(), add="+")
        except Exception:
            log.exception("Glatte Pille nicht möglich, das Ersatzfenster springt ein")
        self.win = self._layered or self._fallback()

    # ---- öffentliche API ----

    @_never_raise
    def show_recording(self):
        self._levels.extend([0.0] * (N_BARS + 1))
        self._half = False
        self._rec_started = time.monotonic()
        self._show(RECORD)

    @_never_raise
    def set_level(self, rms):
        """Waveform füttern (RMS 0..1); logarithmisch angehoben, mit Abklingen."""
        if self._base != RECORD:
            return
        self._resume = True  # die Aufnahme läuft also noch, auch wenn gerade eine Meldung darüber liegt
        level = min(1.0, (rms * 12.0) ** 0.6) if rms > 0 else 0.0
        if self._half:
            self._levels[-1] = max(self._levels[-1], level)
        else:
            self._levels.append(max(level, self._levels[-1] * 0.55))
        self._half = not self._half
        if not self._flash:
            self._tick()

    @_never_raise
    def show_busy(self, text="Transkribiere"):
        self._show(("busy", text.rstrip(" .…")))

    @_never_raise
    def show(self, text, kind="info"):
        """Dauerhafte Textmeldung (bis hide/flash)."""
        self._show(("message", text, kind))

    @_never_raise
    def flash(self, text, kind="ok", ms=1500):
        """Meldung auf Zeit. Danach geht es mit Aufnahme oder Transkription weiter, falls die noch läuft.

        Woran das zu erkennen ist: Während der Aufnahme kommen weiter Pegel. Während der
        Transkription ist "busy" ein Zwischenruf, jede andere Meldung ist ihr Ergebnis.
        """
        self._resume = kind == "busy" and self._base is not None
        self._flash = ("message", text, kind)
        self._flash_until = time.monotonic() + ms / 1000
        self._tick()

    @_never_raise
    def hide(self):
        self._show(None)

    # ---- Zeitgeber ----

    def _show(self, view):
        self._base, self._flash = view, None
        self._tick()

    def _schedule(self, ms):
        if self._job:
            self.root.after_cancel(self._job)
        self._job = None if ms is None else self.root.after(ms, self._tick)

    @_never_raise
    def _tick(self):
        now = time.monotonic()
        if self._flash and now >= self._flash_until:
            self._flash = None
            if not self._resume:
                self._base = None
        # Ablauf der Meldung vor dem Zeichnen einplanen: Er gilt auch, wenn das Zeichnen scheitert
        rest = max(1, math.ceil((self._flash_until - now) * 1000)) if self._flash else None
        self._schedule(rest)
        view = self._flash or self._base
        moving = self._draw(view, now)
        self._failing = False
        if moving:
            self._schedule(FRAME_MS)
        elif view and view[0] in NEXT_MS:
            self._schedule(NEXT_MS[view[0]])

    def _draw(self, view, now):
        try:
            return self._frame(view, now)
        except Exception:
            if self.win is not self._layered:
                raise
            if not self._failing:
                log.exception("Glatte Pille nicht möglich, das Ersatzfenster springt ein")
            self._vanish()
            self.win = self._fallback()
            return self._frame(view, now)

    def _fallback(self):
        self._tk_window = self._tk_window or TkWindow(self.root)
        return self._tk_window

    def _vanish(self):
        self._shown, self._alpha = None, 0.0
        self.win.hide()

    def _frame(self, view, now):
        """Bringt den Stand von jetzt auf den Schirm. Ergebnis: Ein Übergang läuft noch."""
        dt, self._frame_at = min(now - self._frame_at, 0.03), now
        hidden = self._shown is None
        if view is None:
            if hidden:
                return False
            self._alpha -= dt / FADE_OUT if self._animate else 1
            if self._alpha <= 0:
                self._vanish()
                self.win = self._layered or self.win  # beim nächsten Mal wieder glatt versuchen
                return False
            self._present(self._picture, self._size, 1.0)
            return True

        if view != self._shown or now - self._placed_at > 1:  # Taskleiste und Bildschirme können sich ändern
            with self.win.real_pixels():
                self._scale, self._work, self._monitor = _screen(self._monitor if view == self._shown else None)
            self._placed_at = now
        if view != self._shown:
            self._animate = _animations_enabled()
            # aus dem Nichts erscheint die Pille im Ganzen, sonst nur ihr neuer Inhalt
            self._shown, self._shown_since = view, now if not hidden else now - MORPH
        picture = self._picture = self._render(view, now)

        if hidden or not self._animate:
            self._size, self._morph = picture.size, (picture.size, picture.size, 0.0)
        elif picture.size != self._morph[1]:
            self._morph = self._size, picture.size, now
        self._alpha = min(1.0, self._alpha + dt / FADE_IN) if self._animate else 1.0
        opacity = min(1.0, (now - self._shown_since) / MORPH) if self._animate else 1.0
        old, new, begin = self._morph
        progress = min(1.0, (now - begin) / MORPH)
        self._size = tuple(round(b + (a - b) * (1 - progress) ** 3) for a, b in zip(old, new, strict=True))
        self._present(picture, self._size, opacity)
        return self._alpha < 1 or progress < 1 or opacity < 1

    def _render(self, view, now):
        scale = self._scale
        if view[0] == "message":
            room = (self._work[2] - self._work[0]) / scale - 100
            return _message(view[1], view[2], scale, min(MAX_TEXT, room))
        if view[0] == "busy":
            return _busy(view[1], scale, now - self._shown_since if self._animate else None)
        elapsed = now - self._rec_started
        remaining = None if self.max_seconds is None else self.max_seconds - elapsed
        glow = 0.72 + 0.28 * math.cos(elapsed * math.tau / 2.4) if self._animate else 1.0
        return _recording(scale, _wave(self._levels, 0.5 if self._half else 1.0, scale), elapsed, remaining, glow)

    def _present(self, picture, size, opacity):
        img = picture.resized(size, opacity)
        left, _top, right, bottom = self._work
        x = (left + right - img.width) // 2
        y = bottom - round(MARGIN_BOTTOM * self._scale) + picture.pad - img.height
        with self.win.real_pixels():
            self.win.present(img, x, y, self._alpha)

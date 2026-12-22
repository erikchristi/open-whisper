"""Auswahlfeld, dessen Liste direkt am Feld aufklappt, dazu ein Knopf, der an oder aus ist.

Die Auswahlfelder von customtkinter öffnen ein Menü von Windows. Das sieht aus wie ein Rechtsklick-Menü
und hält beim Aufklappen den Tk-Hauptthread an (gemessen: gut eine halbe Sekunde), also auch Pille und
Hotkeys. Diese Liste ist deshalb nur eine gezeichnete Fläche im selben Fenster und hält nichts an.

Die Tasten gehen immer an das Feld, nie an die Liste. Verliert das Feld den Fokus, ist die Liste zu.
"""

import tkinter as tk
from functools import lru_cache
from tkinter import font as tkfont

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageTk

from flow.overlay import COLORS, MUTED_FG, PILL_BG, PILL_EDGE, TEXT_FG


def _hex(color):
    return "#%02x%02x%02x" % color


BG, EDGE, TEXT, MUTED = map(_hex, (PILL_BG, PILL_EDGE, TEXT_FG, MUTED_FG))
SURFACE, FIELD, HOVER = "#26272c", "#17181b", "#3a3c44"
OK, ERROR = _hex(COLORS["ok"]), _hex(COLORS["error"])
FOCUS = "#7d808c"        # Rand, solange das Feld den Fokus hat
ON, ON_FOCUS = "#20352b", "#b6f0d1"  # eingeschalteter Knopf: Fläche, Rand mit Fokus

# Maße bei 100 %
HEIGHT, RADIUS = 34, 8
PAD, ARROW = 12, 34      # Abstand des Textes vom Rand; Breite der Fläche mit dem Pfeil
ROW, ROWS, INSET = 32, 8, 5
NOTE = 33                # Höhe eines einzeiligen Hinweises unter den Einträgen
FEW = 4                  # passen unten weniger Zeilen hin, klappt die Liste nach oben, wenn dort mehr Platz ist
MARGIN = 10              # Abstand der Liste vom Fensterrand
SMOOTH = 4               # Vergrößerung beim Zeichnen, damit Rundungen glatt werden

NO_HIT = "Kein Treffer. Deine Eingabe bleibt so stehen."


@lru_cache(maxsize=64)
def _box(width, height, radius, fill, back, edge=None, line=1, top=True, bottom=True):
    """Kasten mit glatten runden Ecken. top, bottom: Ist diese Seite rund? Eckige Seiten haben keinen Rand."""
    size = 2 * radius + 2
    tile = Image.new("RGB", (size * SMOOTH, size * SMOOTH), back)
    ImageDraw.Draw(tile).rounded_rectangle((0, 0, size * SMOOTH - 1, size * SMOOTH - 1), radius * SMOOTH, fill,
                                           edge, line * SMOOTH if edge else 0)
    tile = tile.resize((size, size), Image.Resampling.LANCZOS)
    img = Image.new("RGB", (width, height), fill)
    draw = ImageDraw.Draw(img)
    if edge:
        draw.rectangle((0, 0 if top else -line, width - 1, height - 1 if bottom else height + line), None, edge, line)
    left, right = (0, radius), (size - radius, size)
    for (x1, x2), x in ((left, 0), (right, width - radius)):
        if top:
            img.paste(tile.crop((x1, 0, x2, radius)), (x, 0))
        if bottom:
            img.paste(tile.crop((x1, size - radius, x2, size)), (x, height - radius))
    return img


@lru_cache(maxsize=32)
def _stroke(size, width, points, color, back):
    """Glatte Linie, für Pfeil und Häkchen. points in Teilen der Bildgröße."""
    big = size * SMOOTH
    img = Image.new("RGB", (big, big), back)
    draw, half = ImageDraw.Draw(img), width * SMOOTH / 2
    points = [(x * big, y * big) for x, y in points]
    draw.line(points, color, round(2 * half), joint="curve")
    for x, y in points:
        draw.ellipse((x - half, y - half, x + half, y + half), color)
    return img.resize((size, size), Image.Resampling.LANCZOS)


DOWN, UP = ((0.2, 0.36), (0.5, 0.66), (0.8, 0.36)), ((0.2, 0.64), (0.5, 0.34), (0.8, 0.64))
CHECK = ((0.16, 0.54), (0.4, 0.78), (0.84, 0.26))


class _Drawn(ctk.CTkFrame):
    """Selbst gezeichnetes Bedienelement mit fester Größe."""

    def __init__(self, master, width, height):
        super().__init__(master, width=width, height=height, fg_color="transparent", corner_radius=0)
        self.grid_propagate(False)
        self._images = {}  # Tk behält Bilder nicht selbst

    def _px(self, size):
        return round(size * ctk.ScalingTracker.get_widget_scaling(self))

    def _picture(self, canvas, name, x, y, img, anchor="nw"):
        self._images[canvas, name] = photo = ImageTk.PhotoImage(img, master=self)
        canvas.create_image(x, y, image=photo, anchor=anchor)


class ToggleButton(_Drawn):
    """command() nach jedem Umschalten durch den Nutzer, der neue Stand steht dann schon in on."""

    def __init__(self, master, text, command):
        self._font = tkfont.Font(master, family="Segoe UI", size=-13)
        super().__init__(master, width=self._font.measure(text) + 48, height=HEIGHT)
        self.on = False
        self._text, self._command, self._focused = text, command, False
        self._face = tk.Canvas(self, highlightthickness=0, borderwidth=0, bg=BG, cursor="hand2", takefocus=1)
        self._face.place(x=0, y=0, relwidth=1, relheight=1)
        self._face.bind("<Configure>", lambda _event: self._paint())
        self._face.bind("<Button-1>", self._clicked)
        self._face.bind("<FocusIn>", lambda _event: self._focus(True))
        self._face.bind("<FocusOut>", lambda _event: self._focus(False))
        for keysym in ("space", "Return", "KP_Enter"):
            self._face.bind(f"<{keysym}>", lambda _event: self.press())

    def press(self):
        self.set(not self.on)
        self._command()
        return "break"

    def set(self, on):
        self.on = on
        self._paint()

    def _clicked(self, _event):
        before = self.focus_get()
        self.press()
        if not self.on and self.focus_get() is before:  # sonst hat command() den Fokus schon vergeben
            self._face.focus_set()
        return "break"  # der Klick schlösse sonst die Liste, die er gerade geöffnet hat

    def _focus(self, focused):
        self._focused = focused
        self._paint()

    def _paint(self):
        canvas, px, width, height = self._face, self._px, self._face.winfo_width(), self._face.winfo_height()
        if width < px(40):  # noch nicht im Fenster
            return
        self._font.configure(size=-px(13))
        canvas.delete("all")
        fill, edge = (ON, ON_FOCUS if self._focused else OK) if self.on else (FIELD, FOCUS if self._focused else EDGE)
        self._picture(canvas, "face", 0, 0, _box(width, height, px(RADIUS), fill, BG, edge, px(1)))
        size, middle = px(14), height // 2
        self._picture(canvas, "box", px(PAD), middle - size // 2,
                      _box(size, size, px(3), OK if self.on else FIELD, fill, OK if self.on else MUTED, px(1)))
        if self.on:
            self._picture(canvas, "check", px(PAD) + size // 2, middle, _stroke(px(10), px(2), CHECK, ON, OK), "center")
        canvas.create_text(px(PAD) + size + px(8), middle, anchor="w", text=self._text, fill=TEXT, font=self._font)


class SelectBox(_Drawn):
    """editable: Man kann auch selbst etwas eintippen, das filtert dann die Liste.
    command(Wert): nach einer Auswahl aus der Liste. on_open(): beim Aufklappen, zum Beispiel um etwas zu laden.
    on_action(): Klick auf die Zeile ganz unten (siehe show)."""

    def __init__(self, master, variable, values=(), width=280, editable=False, command=None, on_open=None, on_action=None):
        super().__init__(master, width, HEIGHT)
        self.is_open = False
        self._editable, self._command, self._on_open, self._on_action = editable, command, on_open, on_action
        self._values, self._recommended, self._extras = [], "", {}
        self._note, self._note_color, self._action = "", MUTED, ""
        self._typed = None       # Text, nach dem gefiltert wird; None = alles zeigen
        self._shown = []         # Einträge der offenen Liste, nach dem Filtern
        self._active = None      # hervorgehobene Zeile; len(_shown) steht für die Zeile ganz unten
        self._first = 0          # oberste sichtbare Zeile
        self._rows = ROWS        # so viele passen ins Fenster
        self._room = 0           # Platz für die Liste, vom Feld bis zum Rand des Fensters
        self._preset = None      # die Zeile, die vor dem ersten Tastendruck hervorgehoben ist
        self._up = self._focused = False
        self._drag = None        # Abstand der Maus vom Anfang des Balkens, solange man ihn zieht
        self._place = None       # Lage des Fensters beim Aufklappen

        self._field = tk.Canvas(self, highlightthickness=0, borderwidth=0, bg=BG, cursor="hand2",
                                takefocus=0 if editable else 1)
        self._field.place(x=0, y=0, relwidth=1, relheight=1)
        self._font, self._small = tkfont.Font(self, family="Segoe UI"), tkfont.Font(self, family="Segoe UI")
        self._keys = self._field  # hier kommen die Tasten an
        self._entry = self._hint = None
        if editable:
            self._keys = self._entry = tk.Entry(
                self._field, borderwidth=0, highlightthickness=0, bg=FIELD, fg=TEXT, insertbackground=TEXT,
                selectbackground=EDGE, selectforeground=TEXT, font=self._font, validate="key",
                validatecommand=(self.register(self._before_edit), "%V"))
            self._hint = tk.Label(self._entry, bg=FIELD, fg=MUTED, font=self._font, borderwidth=0, padx=0, pady=0,
                                  anchor="w", cursor="xterm")
        top = self._top = self.winfo_toplevel()
        self._list = tk.Canvas(top, highlightthickness=0, borderwidth=0, bg=BG, cursor="hand2", takefocus=0)

        self._field.bind("<Configure>", lambda _event: self._draw_field())
        self._field.bind("<Button-1>", self._field_clicked)
        for part in filter(None, (self._entry, self._hint)):
            part.bind("<Button-1>", self._text_clicked)
        self._keys.bind("<FocusIn>", lambda _event: self._focus(True))
        self._keys.bind("<FocusOut>", lambda _event: self._focus(False))
        for keysym in ("Down", "Up", "Next", "Prior", "Home", "End", "Return", "KP_Enter", "Escape", "space"):
            self._keys.bind(f"<{keysym}>", lambda event, keysym=keysym: self.press(keysym))
        self._list.bind("<Motion>", self._hovered)
        self._list.bind("<Button-1>", self._list_pressed)
        self._list.bind("<B1-Motion>", self._dragged)
        self._list.bind("<ButtonRelease-1>", self._list_released)
        self._list.bind("<MouseWheel>", self._wheel)
        top.bind("<Button-1>", self._elsewhere, add="+")
        top.bind("<MouseWheel>", self._elsewhere, add="+")  # die Seite dahinter rollt weg
        top.bind("<Configure>", self._window_changed, add="+")

        self._variable = self._trace = None
        self.set_variable(variable)
        self.show(values)

    # ---- Inhalt ----

    def set_variable(self, variable):
        """Zeigt ab jetzt diese Tk-Variable."""
        self.close()
        if self._variable:
            self._variable.trace_remove("write", self._trace)
        self._variable = variable
        self._trace = variable.trace_add("write", lambda *_: self._refresh())
        if self._entry:
            self._entry.configure(textvariable=variable)
        self._refresh()

    def show(self, values, recommended="", note="", error=False, action="", extras=None):
        """values: die Einträge, recommended kommt davon nach oben. extras: {Eintrag: blasser Zusatz dahinter}.
        note steht unter den Einträgen, zum Beispiel ein Fehler. action: Beschriftung der Zeile ganz unten, leer = keine."""
        self._values = sorted(values, key=lambda value: value != recommended) if recommended else list(values)
        self._recommended, self._extras = recommended, extras or {}
        self._note, self._note_color, self._action = note, ERROR if error else MUTED, action
        self._refresh()

    def set_hint(self, text):
        """Steht blass im leeren Feld."""
        self._hint.configure(text=text)
        self._refresh()

    def _refresh(self):
        if self._hint:
            if self._variable.get():
                self._hint.place_forget()
            else:
                self._hint.place(x=1, y=0, relwidth=1, relheight=1)
        self._draw_field()
        if self.is_open:
            self._filter()

    @property
    def _current(self):
        return self._variable.get().strip() or self._recommended

    # ---- Auf und zu ----

    def open(self, typed=None):
        """Klappt die Liste auf. typed: nur Einträge, in denen das vorkommt; sonst alle."""
        self._keys.focus_set()
        fresh, self.is_open, self._typed = not self.is_open, True, typed
        if fresh:
            self._place = self._geometry()
            self._choose_side()
        self._filter()
        if fresh and self._on_open:
            self._on_open()

    def close(self):
        if self.is_open:
            self.is_open, self._drag = False, None
            self._list.place_forget()
            self._draw_field()

    def _geometry(self):
        return self._top.winfo_rootx(), self._top.winfo_rooty(), self._top.winfo_width(), self._top.winfo_height()

    def _choose_side(self):
        """Nach unten, außer dort ist kaum Platz. Das bleibt so, solange die Liste offen ist."""
        above = self.winfo_rooty() - self._top.winfo_rooty() - self._px(MARGIN)
        below = self._top.winfo_height() - above - 2 * self._px(MARGIN) - self.winfo_height()
        extra = self._px(NOTE + ROW + 3 * INSET) if self._on_action else self._px(2 * INSET)
        wanted = min(len(self._values), ROWS) if not self._on_open else ROWS  # beim Laden kommen noch welche dazu
        fit = (below - extra) // self._px(ROW)
        self._up = fit < min(wanted, FEW) and above > below
        self._room = above if self._up else below

    def _filter(self):
        words = (self._typed or "").casefold().split()
        self._shown = [value for value in self._values if all(word in value.casefold() for word in words)]
        self._active = self._preset = next((i for i, value in enumerate(self._shown) if value == self._current), None)
        self._first = 0
        self._fit_rows()
        if self._active is not None:
            self._first = self._active - self._rows // 2
        self._draw_list()

    def _fit_rows(self):
        """So viele Zeilen, dass auch Hinweis und unterste Zeile noch ins Fenster passen."""
        px, rest = self._px, 2 * self._px(INSET)
        if self._note_text:
            text = self._draw_note(0)
            rest += self._list.bbox(text)[3] + px(7)
            self._list.delete(text)
        if self._action:
            rest += px(1) + px(ROW) + 2 * px(INSET)
        self._rows = max(1, min(ROWS, (self._room - rest) // px(ROW)))

    # ---- Bedienung ----

    def _field_clicked(self, _event):
        """Der Pfeil, ohne Texteingabe das ganze Feld."""
        if self.is_open and self._typed is None:
            self.close()
        else:
            self.open()
        return "break"  # customtkinter gäbe sonst der angeklickten Fläche den Fokus

    def _text_clicked(self, event):
        if not self.is_open:
            self.open()
        return "break" if event.widget is self._hint else None

    def _before_edit(self, reason):
        if reason == "key":  # "forced": die App schreibt selbst ins Feld
            self.after_idle(self._edited)
        return True

    def _edited(self):
        text = self._entry.get().strip()
        if self.is_open or self._values:
            self.open(typed=text or None)

    def _focus(self, focused):
        self._focused = focused
        if not focused:
            self.close()
        self._draw_field()

    def _elsewhere(self, event):
        if event.widget not in (self._field, self._entry, self._hint, self._list) or event.num == "??":
            self.close()

    def _window_changed(self, event):
        if self.is_open and event.widget is self._top and self._geometry() != self._place:
            self.close()

    def press(self, keysym):
        """Taste im Feld. "break" heißt: Sie ist hier verbraucht und kommt nicht mehr beim Fenster an."""
        if not self.is_open:
            if keysym in ("Down", "Up") or keysym in ("Return", "KP_Enter", "space") and not self._editable:
                self.open()
                return "break"
            return None
        if keysym == "space" and self._editable:
            return None
        if keysym == "Escape":
            self.close()
        elif keysym in ("Return", "KP_Enter", "space"):
            # Unverändert heißt unverändert: Ein leeres Feld bleibt leer und folgt weiter der Vorgabe.
            self._choose(self._active if self._active != self._preset else None)
        else:
            self._move(keysym)
        return "break"

    def _move(self, keysym):
        last = len(self._shown) - (0 if self._action else 1)
        if last < 0:
            return
        now, page = self._active, max(1, self._rows - 1)
        if keysym == "Home" or now is None:
            target = max(0, len(self._shown) - 1) if keysym in ("End", "Up") else 0
        else:
            target = {"Down": now + 1, "Up": now - 1, "Next": now + page, "Prior": now - page,
                      "End": len(self._shown) - 1}[keysym]
            if keysym == "Next":  # die Zeile ganz unten erreicht man nur mit Pfeil ab
                target = max(now, min(target, len(self._shown) - 1))
        self._active = max(0, min(last, target))
        if self._active < len(self._shown):
            self._first = max(self._active - self._rows + 1, min(self._first, self._active))
        self._draw_list()

    def _choose(self, index):
        if index is not None and index == len(self._shown) and self._action:
            self._typed = None
            self._on_action()
            return
        self.close()
        if index is not None and index < len(self._shown):
            value = self._shown[index]
            self._variable.set(value)
            if self._entry:
                self._entry.icursor("end")
            if self._command:
                self._command(value)

    def _row_at(self, x, y):
        """Nummer der Zeile unter der Maus oder None."""
        for index, (top, bottom) in self._lines.items():
            if top <= y < bottom and 0 <= x < self._list.winfo_width():
                return index
        return None

    def _hovered(self, event):
        row = self._row_at(event.x, event.y)
        if row != self._active and row is not None:
            self._active = row
            self._draw_list()

    def _list_pressed(self, event):
        if self._bar and event.x >= self._bar[0]:
            _left, top, bottom = self._bar
            self._drag = event.y - top if top <= event.y < bottom else (bottom - top) // 2
            self._dragged(event)
        return "break"

    def _dragged(self, event):
        if self._drag is not None and self._bar:
            _left, top, bottom = self._bar
            track, start = self._track
            free = max(1, track - (bottom - top))
            self._scroll(round((event.y - self._drag - start) / free * (len(self._shown) - self._rows)))

    def _list_released(self, event):
        if self._drag is None:
            row = self._row_at(event.x, event.y)
            if row is not None:
                self._choose(row)
        self._drag = None
        return "break"

    def _wheel(self, event):
        steps = -event.delta / 120
        self._scroll(self._first + (3 * round(steps) or (1 if steps > 0 else -1)))
        self._hovered(event)
        return "break"

    def _scroll(self, first):
        self._first = first
        self._draw_list()

    # ---- Zeichnen ----

    def _short(self, text, width, font):
        """Kürzt mit Auslassungspunkten."""
        if font.measure(text) <= width:
            return text
        low, high = 0, len(text)
        while low < high:
            middle = (low + high + 1) // 2
            low, high = (middle, high) if font.measure(text[:middle].rstrip() + "…") <= width else (low, middle - 1)
        return text[:low].rstrip() + "…"

    @property
    def _edge(self):
        return FOCUS if self._focused or self.is_open else EDGE

    def _draw_field(self):
        canvas, px = self._field, self._px
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width <= px(ARROW) + px(PAD):  # noch nicht im Fenster
            return
        for font, size in ((self._font, -px(14)), (self._small, -px(13))):
            if font.cget("size") != size:  # auch ein gleicher Wert ließe Tk alles neu berechnen, gut 0,1 s
                font.configure(size=size)
        canvas.delete("all")
        open_up, open_down = self.is_open and self._up, self.is_open and not self._up
        self._picture(canvas, "box", 0, 0, _box(width, height, px(RADIUS), FIELD, BG, self._edge, px(1),
                                                top=not open_up, bottom=not open_down))
        if self.is_open:
            y = 0 if open_up else height - px(1)
            canvas.create_rectangle(px(1), y, width - px(1), y + px(1), fill=HOVER, width=0)
        self._picture(canvas, "arrow", width - px(ARROW) // 2 - px(2), height // 2,
                      _stroke(px(14), px(16) / 10, UP if self.is_open else DOWN, MUTED, FIELD), "center")
        room = width - px(PAD) - px(ARROW) - px(4)
        if self._entry:
            self._entry.place(x=px(PAD) - 1, y=(height - px(24)) // 2, width=room, height=px(24))
        else:
            canvas.create_text(px(PAD), height // 2, anchor="w", font=self._font, fill=TEXT,
                               text=self._short(self._variable.get(), room, self._font))

    @property
    def _list_width(self):
        return max(self.winfo_width(), self._px(120))

    @property
    def _note_text(self):
        if self._typed and not self._shown and self._note_color == MUTED and (self._action or not self._note):
            return f"{NO_HIT} {self._note}".strip()  # nicht beim Laden
        return self._note

    def _draw_note(self, y):
        pad = self._px(PAD)
        return self._list.create_text(pad, y + self._px(7), anchor="nw", width=self._list_width - 2 * pad,
                                      text=self._note_text, fill=self._note_color, font=self._small)

    def _draw_list(self):
        """Zeichnet die offene Liste neu und legt sie an das Feld."""
        self._draw_field()
        canvas, px = self._list, self._px
        width, row, inset = self._list_width, px(ROW), px(INSET)
        count = min(len(self._shown), self._rows)
        self._first = max(0, min(self._first, len(self._shown) - count))
        canvas.delete("all")
        self._lines, self._bar, self._track = {}, None, (0, 0)

        note = self._note_text
        y = inset + count * row
        if note:
            text = self._draw_note(y)
            y = canvas.bbox(text)[3] + px(7)
        y += inset
        if self._action:
            action_line, y = y, y + px(1) + inset
            self._lines[len(self._shown)] = (y, y + row)
            y += row + inset
        height = y

        canvas.configure(width=width, height=height)
        self._picture(canvas, "box", 0, 0, _box(width, height, px(RADIUS), FIELD, BG, self._edge, px(1),
                                                top=self._up, bottom=not self._up))
        scrolls = len(self._shown) > count
        right = width - inset - (px(11) if scrolls else 0)
        for line in range(count):
            index = self._first + line
            top = inset + line * row
            self._lines[index] = (top, top + row)
            self._draw_row(index, top, right)
        if scrolls:
            track = count * row
            thumb = max(px(28), track * count // len(self._shown))
            top = inset + (track - thumb) * self._first // (len(self._shown) - count)
            self._track, self._bar = (track, inset), (right + px(2), top, top + thumb)
            self._picture(canvas, "bar", width - inset - px(6), top, _box(px(6), thumb, px(3), EDGE, FIELD))
        if self._action:
            canvas.create_rectangle(px(1), action_line, width - px(1), action_line + px(1), fill=HOVER, width=0)
            top, _bottom = self._lines[len(self._shown)]
            if self._active == len(self._shown):
                self._picture(canvas, "active", inset, top, _box(width - 2 * inset, row, px(6), HOVER, FIELD))
            canvas.create_text(px(PAD), top + row // 2, anchor="w", text=self._action, fill=TEXT, font=self._small)
        if note:
            canvas.tag_raise(text)

        x = self.winfo_rootx() - self._top.winfo_rootx()
        y = self.winfo_rooty() - self._top.winfo_rooty()
        canvas.place(x=x, y=y - height if self._up else y + self.winfo_height(), width=width, height=height)
        tk.Misc.tkraise(canvas)  # über die Seite; Canvas.tkraise meint etwas anderes

    def _draw_row(self, index, top, right):
        canvas, px, inset, middle = self._list, self._px, self._px(INSET), top + self._px(ROW) // 2
        value, chosen, back = self._shown[index], self._shown[index] == self._current, FIELD
        if index == self._active or chosen:
            back = HOVER if index == self._active else SURFACE
            self._picture(canvas, "active" if index == self._active else "chosen", inset, top,
                          _box(right - inset, self._px(ROW), px(6), back, FIELD))
        room = right - px(PAD) - px(34)
        extra = ", ".join(filter(None, ("empfohlen" if value == self._recommended else "", self._extras.get(value))))
        if extra:
            room -= self._small.measure(extra) + px(10)
        text = self._short(value, room, self._font)
        canvas.create_text(px(PAD), middle, anchor="w", text=text, fill=TEXT, font=self._font)
        if extra:
            canvas.create_text(px(PAD) + self._font.measure(text) + px(10), middle, anchor="w", text=extra, fill=MUTED,
                               font=self._small)
        if chosen:
            self._picture(canvas, "check", right - px(18), middle, _stroke(px(14), px(18) / 10, CHECK, OK, back), "center")

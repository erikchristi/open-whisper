"""Das Auswahlfeld (flow/select_box.py) mit echten Klicks und Tasten in einem echten Fenster.

Das Fenster liegt auf einem eigenen, unsichtbaren Desktop. So bekommt es den Fokus, ohne ihn dem Nutzer
wegzunehmen. Ein Thread gehört in Windows zu genau einem Desktop, deshalb laufen alle Tests in einem eigenen.
"""

import ctypes
import functools
import gc
import os
import queue
import threading
import time
import tkinter as tk

import pytest

MODELS = [f"modell-{n:02}" for n in range(1, 26)]
user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.CreateDesktopW.restype = ctypes.c_void_p
user32.SetThreadDesktop.argtypes = [ctypes.c_void_p]


@pytest.fixture(scope="module")
def desk():
    """run(fn) führt fn(Bühne) im Thread des unsichtbaren Desktops aus."""
    jobs, results = queue.Queue(), queue.Queue()

    def work():
        handle = user32.CreateDesktopW(f"ow-test-{os.getpid()}", None, None, 0, 0x10000000, None)
        stage = None
        try:
            assert handle and user32.SetThreadDesktop(handle), "Kein eigener Desktop"
            stage = Stage()
        except BaseException as exc:
            results.put(exc)
            return
        results.put(None)
        for job in iter(jobs.get, None):
            try:
                stage.clear()
                job(stage)
                results.put(None)
            except BaseException as exc:
                results.put(exc)
        stage.root.destroy()
        del stage, job
        gc.collect()  # Tk-Objekte dürfen nur in ihrem eigenen Thread verschwinden

    thread = threading.Thread(target=work)
    thread.start()

    def run(job=None):
        if job:
            jobs.put(job)
        error = results.get(timeout=60)
        if error:
            raise error

    run()
    yield run
    jobs.put(None)
    thread.join()


def on_desk(test):
    @functools.wraps(test)
    def wrapped(desk):
        desk(test)
    del wrapped.__wrapped__  # sonst sucht pytest nach einer Fixture "stage"
    return wrapped


class Stage:
    """Ein Fenster, in dem immer ein Auswahlfeld und ein anderes Feld stehen."""

    def __init__(self):
        import customtkinter as ctk

        self.ctk = ctk
        self.root = tk.Tk()
        self.root.withdraw()
        self.win = ctk.CTkToplevel(self.root)
        self.win.geometry("600x600+80+80")
        self.escapes = []
        self.win.bind("<Escape>", self.escapes.append)
        self.pause(0.5)
        self.win.deiconify()
        self.box = None

    def clear(self):
        if self.box:
            self.box.close()
        for child in self.win.winfo_children():
            child.destroy()
        if self.ctk.ScalingTracker.get_widget_scaling(self.win) != 1:
            self.ctk.set_widget_scaling(1.0)
            self.pause(1.2)  # so lange hält customtkinter die Fenstergröße fest
        self.win.geometry("600x600+80+80")
        self.escapes.clear()
        self.chosen, self.opened = [], []

    def make(self, values=MODELS, value="", y=40, master=None, **options):
        from flow.select_box import SelectBox

        self.variable = tk.StringVar(self.win, value)
        self.box = SelectBox(master or self.win, self.variable, values, width=300, command=self.chosen.append, **options)
        self.other = tk.Entry(self.win)
        if master:
            self.box.pack()
        else:
            self.box.place(x=50, y=y)
            self.other.place(x=400, y=5)
        self.pause(0.05)
        self.win.focus_force()
        self.other.focus_set()
        self.pause(0.05)
        return self.box

    def pause(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.root.update()
            time.sleep(0.005)

    def click(self, widget, x=5, y=5):
        widget.event_generate("<Button-1>", x=x, y=y)
        widget.event_generate("<ButtonRelease-1>", x=x, y=y)
        self.root.update()

    def click_arrow(self):
        self.click(self.box._field, self.box.winfo_width() - 12, 12)

    def click_row(self, index):
        self.click(self.box._list, 30, sum(self.box._lines[index]) // 2)

    def key(self, *keysyms):
        """Geht wie eine echte Taste an das Feld mit dem Fokus."""
        for keysym in keysyms:
            self.root.focus_get().event_generate(f"<Key-{keysym}>")
            self.root.update()

    @property
    def rows(self):
        """Die sichtbaren Einträge von oben nach unten, ohne Zusätze."""
        lines = sorted(i for i in self.box._lines if i < len(self.box._shown))
        return [self.box._shown[i] for i in lines]

    @property
    def texts(self):
        canvas = self.box._list
        return [canvas.itemcget(item, "text") for item in canvas.find_all() if canvas.type(item) == "text"]


@pytest.mark.parametrize("scale", [1.0, 1.5])
def test_list_belongs_to_the_field(desk, scale):
    """Direkt am Feld, genau so breit, im selben Fenster und ohne Menü von Windows."""
    def test(stage):
        stage.ctk.set_widget_scaling(scale)
        box = stage.make()
        stage.click_arrow()
        stage.pause(0.05)
        field, panel = box, box._list
        assert box.is_open and panel.winfo_viewable()
        assert (panel.winfo_rootx(), panel.winfo_width()) == (field.winfo_rootx(), field.winfo_width())
        assert panel.winfo_rooty() == field.winfo_rooty() + field.winfo_height()
        assert field.winfo_width() == round(300 * scale) and len(stage.rows) == 8
        assert panel.winfo_toplevel() is stage.win
        assert panel.winfo_containing(panel.winfo_rootx() + 30, panel.winfo_rooty() + 30) is panel, "etwas liegt darüber"
        stage.click_arrow()
        assert not box.is_open and not panel.winfo_viewable()

    desk(test)


@on_desk
def test_opens_upwards_at_the_bottom(stage):
    box = stage.make(y=540)
    stage.click_arrow()
    stage.pause(0.05)
    assert box._list.winfo_rooty() + box._list.winfo_height() == box.winfo_rooty()
    assert box._list.winfo_rooty() >= stage.win.winfo_rooty() and len(stage.rows) == 8


@on_desk
def test_small_window_shows_fewer_rows(stage):
    stage.win.geometry("600x260+80+80")
    box = stage.make(y=40)
    stage.pause(0.1)
    stage.click_arrow()
    stage.pause(0.05)
    assert 3 <= len(stage.rows) < 8
    assert box._list.winfo_y() + box._list.winfo_height() <= stage.win.winfo_height()


@on_desk
def test_chosen_entry_is_visible_and_marked(stage):
    box = stage.make(value="modell-20")
    stage.click_arrow()
    assert "modell-20" in stage.rows and box._active == 19
    assert (box._list, "check") in box._images and box._list.find_withtag("all")
    stage.click_row(20)
    assert stage.variable.get() == "modell-21" and stage.chosen == ["modell-21"] and not box.is_open


@on_desk
def test_wheel_scrolls_the_list_not_the_page(stage):
    page = stage.ctk.CTkScrollableFrame(stage.win, width=500, height=400)
    page.pack()
    box = stage.make(master=page)
    for _ in range(40):
        tk.Label(page, text="Zeile").pack()
    stage.pause(0.1)
    stage.click_arrow()
    box._list.event_generate("<MouseWheel>", delta=-120, x=20, y=20)
    stage.root.update()
    assert stage.rows[0] == "modell-04" and page._parent_canvas.yview()[0] == 0
    for _ in range(20):
        box._list.event_generate("<MouseWheel>", delta=-120, x=20, y=20)
    stage.root.update()
    assert stage.rows == MODELS[-8:] and page._parent_canvas.yview()[0] == 0 and box.is_open
    # Rollt dagegen die Seite, ginge das Feld unter der Liste weg
    box._field.event_generate("<MouseWheel>", delta=-120, x=20, y=10)
    stage.root.update()
    assert page._parent_canvas.yview()[0] > 0 and not box.is_open


@on_desk
def test_scrollbar_can_be_dragged(stage):
    box = stage.make()
    stage.click_arrow()
    left, top, bottom = box._bar
    panel = box._list
    panel.event_generate("<Button-1>", x=left + 3, y=top + 5)
    panel.event_generate("<B1-Motion>", x=left + 3, y=top + 600)
    stage.root.update()
    assert stage.rows == MODELS[-8:]
    panel.event_generate("<ButtonRelease-1>", x=left + 3, y=100)
    stage.root.update()
    assert box.is_open and stage.chosen == [], "Loslassen des Balkens hat etwas gewählt"


@on_desk
def test_typing_filters_and_keeps_the_input(stage):
    box = stage.make(editable=True)
    box._entry.focus_set()
    stage.root.update()
    for letter in "ll-2":
        stage.key("minus" if letter == "-" else letter)
    stage.pause(0.05)
    assert box.is_open and stage.rows == MODELS[19:25]
    assert box._active is None, "Enter überschriebe die Eingabe"
    stage.key("Return")
    assert stage.variable.get() == "ll-2" and not box.is_open

    stage.key("x")
    stage.pause(0.05)
    from flow.select_box import NO_HIT
    assert stage.rows == [] and NO_HIT in stage.texts and stage.variable.get() == "ll-2x"
    stage.click_arrow()
    assert len(box._shown) == 25 and stage.variable.get() == "ll-2x", "Der Pfeil zeigt nicht alle"

    box._entry.delete(0, "end")
    box._entry.insert(0, "LL 07")
    stage.pause(0.05)
    assert stage.rows == ["modell-07"]
    stage.key("Down", "Return")
    assert stage.variable.get() == "modell-07" and stage.chosen == ["modell-07"]


@on_desk
def test_values_from_the_app_do_not_open_the_list(stage):
    box = stage.make(editable=True)
    box._entry.focus_set()
    stage.root.update()
    stage.variable.set("modell-03")
    stage.pause(0.05)
    assert not box.is_open
    stage.click_arrow()
    stage.variable.set("modell-05")
    stage.pause(0.05)
    assert len(box._shown) == 25 and box._active == 4


@on_desk
def test_recommended_comes_first(stage):
    box = stage.make(editable=True)
    box.show(MODELS, recommended="modell-09")
    box.set_hint("Vorgabe: modell-09")
    stage.root.update()
    assert box._hint.winfo_viewable()
    stage.click(box._hint)
    assert stage.rows[:3] == ["modell-09", "modell-01", "modell-02"] and stage.texts.count("empfohlen") == 1
    assert box._active == 0, "Ein leeres Feld heißt: die Vorgabe gilt"
    stage.key("a")
    stage.pause(0.05)
    assert not box._hint.winfo_viewable()


@on_desk
def test_keyboard(stage):
    box = stage.make()
    stage.key("Tab")
    assert stage.root.focus_get() is box._keys, "Tab erreicht das Feld nicht"
    stage.key("Down")
    assert box.is_open and box._active is None
    stage.key("Down", "Down")
    assert box._active == 1
    stage.key("Next")
    assert box._active == 8 and stage.rows[-1] == "modell-09"
    stage.key("End")
    assert box._active == 24 and stage.rows[-1] == "modell-25"
    stage.key("Down")
    assert box._active == 24
    stage.key("Prior", "Up")
    assert box._active == 16
    stage.key("Home")
    assert box._active == 0 and stage.rows[0] == "modell-01"
    stage.key("Down", "Return")
    assert stage.chosen == ["modell-02"] and not box.is_open
    stage.key("space")
    assert box.is_open


@pytest.mark.parametrize("editable", [False, True])
def test_escape_closes_only_the_list(desk, editable):
    def test(stage):
        box = stage.make(value="modell-03", editable=editable)
        box._keys.focus_set()
        stage.root.update()
        stage.key("Down", "Down", "Escape")
        assert not box.is_open and stage.variable.get() == "modell-03" and stage.escapes == []
        stage.key("Escape")
        assert len(stage.escapes) == 1, "Bei geschlossener Liste gehört Esc dem Fenster"

    desk(test)


@pytest.mark.parametrize("how", ["daneben", "verschieben", "größe", "fokus", "fremdes fenster"])
def test_what_closes_the_list(desk, how):
    def test(stage):
        box = stage.make()
        label = tk.Label(stage.win, text="daneben")
        label.place(x=400, y=200)
        stage.pause(0.1)
        stage.click_arrow()
        stage.pause(0.1)
        assert box.is_open
        if how == "daneben":
            stage.click(label)
        elif how == "fokus":
            stage.key("Tab")
        elif how == "fremdes fenster":
            stage.root.deiconify()
            stage.root.focus_force()
        else:
            stage.win.geometry("+120+80" if how == "verschieben" else "640x600")
        stage.pause(0.2)
        stage.root.withdraw()
        assert not box.is_open and not box._list.winfo_viewable() and stage.variable.get() == ""

    desk(test)


@on_desk
def test_app_keeps_running_while_the_list_is_open(stage):
    """Die Schleife der App (hier alle 30 ms) darf nicht stehen. Ein Menü von Windows hält sie gut eine halbe Sekunde an."""
    ticks = []

    def tick():
        ticks.append(time.monotonic())
        stage.root.after(30, tick)

    box = stage.make(editable=True)
    tick()
    stage.click_arrow()
    stage.pause(0.5)
    stage.key("Down", "Down", "a")
    stage.pause(0.5)
    assert box.is_open
    gaps = [b - a for a, b in zip(ticks, ticks[1:], strict=False)]
    assert len(ticks) > 15 and max(gaps) < 0.3, f"Längste Pause {max(gaps):.2f} s"
    ticks.clear()


@on_desk
def test_moving_through_the_list_leaves_fonts_alone(stage):
    """Eine Schrift neu einzustellen lässt Tk alle Fenster neu berechnen, auch bei gleicher Größe. Im
    Einstellungsfenster hielt das F8 und F9 bei jeder Mausbewegung rund 0,15 s auf."""
    box = stage.make(editable=True)
    stage.click_arrow()
    changes = []
    for font in (box._font, box._small):
        font.configure = lambda **options: changes.append(options)
    stage.key("Down", "Down", "Next", "Up")
    assert box._active is not None and changes == []


@on_desk
def test_long_note_stays_inside_the_window(stage):
    """Ein langer Hinweis kostet Zeilen, die Liste ragt aber nicht aus dem Fenster."""
    for y in (230, 330, 420):
        box = stage.make(MODELS, value=MODELS[12], y=y, editable=True, on_open=lambda: None, on_action=lambda: None)
        box.show(MODELS, note="Der gespeicherte Key ging nicht mit, die Adresse ist neu. " * 3, action="Liste neu laden")
        stage.click_arrow()
        stage.root.update()
        top = box._list.winfo_rooty() - stage.win.winfo_rooty()
        assert top >= 0 and top + box._list.winfo_height() <= stage.win.winfo_height(), f"Feld bei {y}"
        assert MODELS[12] in stage.texts, "Der gewählte Eintrag ist nicht zu sehen"
        box.close()


@on_desk
def test_enter_without_moving_changes_nothing(stage):
    """Leer heißt: Es gilt die Vorgabe, auch eine künftige. Enter trägt sie nicht fest ein."""
    box = stage.make(MODELS, editable=True)
    box.show(MODELS, recommended=MODELS[3])
    stage.click_arrow()
    stage.key("Return")
    assert not box.is_open and stage.variable.get() == "" and stage.chosen == []
    stage.click_arrow()
    stage.key("Down", "Return")
    assert stage.variable.get() == MODELS[0]


@on_desk
def test_long_names_are_shortened(stage):
    name = "anbieter/ein-wirklich-sehr-langer-modellname-mit-datum-und-vielen-zusätzen-2512"
    box = stage.make([name, "kurz"], value=name)
    stage.click_arrow()
    canvas = box._list
    [text] = [i for i in canvas.find_all() if canvas.type(i) == "text" and "langer" in canvas.itemcget(i, "text")]
    assert canvas.itemcget(text, "text").endswith("…") and canvas.bbox(text)[2] < canvas.winfo_width() - 30
    [field] = [i for i in box._field.find_all() if box._field.type(i) == "text"]
    assert box._field.itemcget(field, "text").endswith("…") and box._field.bbox(field)[2] < box.winfo_width() - 30
    stage.click_row(0)
    assert stage.variable.get() == name, "Gewählt wird der ganze Name"


@on_desk
def test_loading_error_and_retry(stage):
    box = stage.make([], editable=True, on_open=lambda: stage.opened.append(1), on_action=lambda: stage.opened.append(2))
    stage.click_arrow()
    assert stage.opened == [1]
    box.show([], note="Lade Modelle …")
    assert stage.texts == ["Lade Modelle …"]
    box._entry.insert(0, "xyz")
    stage.pause(0.05)
    box._typed = "xyz"
    box.show(MODELS, note="Lade Modelle …")
    assert stage.texts == ["Lade Modelle …"], "Kein Treffer, bevor die Liste da ist"
    box._entry.delete(0, "end")
    stage.pause(0.05)
    box.show([], note="Anbieter nicht erreichbar. " * 6, error=True, action="Noch einmal versuchen")
    stage.root.update()
    canvas = box._list
    [note] = [i for i in canvas.find_all() if canvas.type(i) == "text" and "Anbieter" in canvas.itemcget(i, "text")]
    assert canvas.bbox(note)[2] <= canvas.winfo_width() and canvas.bbox(note)[3] <= box._lines[0][0], "Meldung ohne Platz"
    stage.click_row(0)
    assert stage.opened == [1, 2] and box.is_open
    box.show(MODELS, action="Liste neu laden")
    stage.key("End", "Down", "Return")
    assert stage.opened == [1, 2, 2] and stage.chosen == []


# ---- Knopf zum Ein- und Ausschalten ----

@on_desk
def test_toggle_by_click_and_key(stage):
    """Ein Klick oder die Leertaste schaltet um, Tab erreicht den Knopf, und an sieht anders aus als aus."""
    from flow.select_box import ToggleButton

    stage.make(editable=True)
    states = []
    button = ToggleButton(stage.win, "Nur kostenlose", lambda: states.append(button.on))
    button.place(x=50, y=5)
    stage.pause(0.1)
    looks = [len(button._face.find_all())]
    stage.click(button._face)
    looks.append(len(button._face.find_all()))
    assert states == [True] and looks[1] > looks[0], "Das Häkchen fehlt"
    stage.click(button._face)
    assert states == [True, False]

    stage.box._entry.focus_set()
    stage.pause(0.05)
    for _step in range(10):
        if stage.root.focus_get() is button._face:
            break
        stage.root.focus_get().tk_focusNext().focus_set()
        stage.pause(0.02)
    stage.key("space", "Return")
    assert states == [True, False, True, False]


@on_desk
def test_toggle_may_open_the_list(stage):
    """Der Klick, der die Liste öffnet, darf sie nicht gleich wieder schließen."""
    from flow.select_box import ToggleButton

    box = stage.make(editable=True)
    button = ToggleButton(stage.win, "Nur kostenlose", lambda: button.on and box.open())
    button.place(x=50, y=5)
    stage.pause(0.1)
    stage.click(button._face)
    stage.pause(0.2)
    assert box.is_open and stage.root.focus_get() is box._entry
    stage.click(button._face)
    stage.pause(0.2)
    assert not box.is_open and not button.on


@on_desk
def test_extra_text_behind_an_entry(stage):
    box = stage.make()
    box.show(MODELS[:3], MODELS[0], extras={MODELS[0]: "kostenlos", MODELS[1]: "kostenlos"})
    stage.click_arrow()
    texts = [box._list.itemcget(i, "text") for i in box._list.find_all() if box._list.type(i) == "text"]
    assert "empfohlen, kostenlos" in texts and texts.count("kostenlos") == 1

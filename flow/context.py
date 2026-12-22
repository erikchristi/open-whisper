"""Aktives Fenster, damit der Stil zur Anwendung passt.

Programmname und Titel bleiben auf diesem Rechner. Hinaus geht nur die Kategorie.
"""

import ctypes
import re
from ctypes import wintypes

MAIL, CHAT, CODE, OTHER = "Mail", "Chat", "Code", "Sonstiges"

# Programmnamen ohne .exe, klein geschrieben
PROGRAMS = {
    MAIL: "outlook olk hxoutlook hxmail thunderbird betterbird mailclient mailbird postbox thebat".split() + ["proton mail"],
    CHAT: """slack teams ms-teams whatsapp whatsapp.root telegram signal discord element mattermost rocket.chat
             skype zoom threema webex ciscocollabhost beeper messenger""".split(),
    CODE: """code cursor windsurf antigravity vscodium devenv idea64 pycharm64 webstorm64 phpstorm64 rider64 clion64
             goland64 rubymine64 rustrover64 datagrip64 studio64 sublime_text notepad++ zed gvim emacs
             windowsterminal windowsterminalpreview openconsole conhost cmd powershell powershell_ise pwsh mintty
             wezterm-gui alacritty conemu64 hyper tabby warp putty kitty""".split(),
}
BROWSERS = "chrome msedge firefox brave opera vivaldi arc librewolf chromium waterfox zen".split()
# Web-Anwendungen am Seitentitel, z. B. "Posteingang (3) - max@example.com - Gmail - Google Chrome"
TITLES = {
    MAIL: re.compile(r"\b(gmail|outlook|roundcube|proton mail|gmx|web\.de|zimbra)\b", re.I),
    CHAT: re.compile(r"\b(whatsapp|slack|microsoft teams|discord|telegram|messenger|google chat|mattermost)\b", re.I),
    CODE: re.compile(r"\b(visual studio code|github\.dev|codespaces|jupyterlab|colab)\b", re.I),
}

_user32 = ctypes.WinDLL("user32")
_kernel32 = ctypes.WinDLL("kernel32")
_user32.GetForegroundWindow.argtypes = []
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetWindowTextW.restype = ctypes.c_int
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
_user32.FindWindowExW.restype = wintypes.HWND
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                 ctypes.POINTER(wintypes.DWORD)]
_kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000  # reicht für den Namen, auch bei Programmen mit Adminrechten


def active_window():
    """(Programmname, Fenstertitel) des aktiven Fensters, z. B. ("OUTLOOK.EXE", "Angebot"),
    oder ("", ""), wenn es sich nicht ermitteln lässt.

    Die App ruft das im Tk-Hauptthread auf, unmittelbar vor jeder Aufnahme. Es muss deshalb in
    wenigen Millisekunden fertig sein und darf nie eine Exception auslösen.
    """
    try:
        window = _user32.GetForegroundWindow()
        if not window:
            return "", ""
        program = _program(window)
        if program.lower() == "applicationframehost.exe":  # Store-App: das Programm steckt im inneren Fenster
            inner = _user32.FindWindowExW(window, None, "Windows.UI.Core.CoreWindow", None)
            program = inner and _program(inner) or program
        if not program:
            return "", ""
        title = ctypes.create_unicode_buffer(512)
        _user32.GetWindowTextW(window, title, len(title))  # liest nur mit, wartet nie auf das andere Programm
        return program, title.value
    except Exception:
        return "", ""


def _program(window):
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
    process = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not process:
        return ""
    try:
        path = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(path))
        found = _kernel32.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size))
        return path.value.rsplit("\\", 1)[-1] if found else ""
    finally:
        _kernel32.CloseHandle(process)


def category(window):
    """MAIL, CHAT, CODE oder OTHER für ein Ergebnis von active_window()."""
    program, title = window
    name = program.lower().removesuffix(".exe")
    if name in BROWSERS:
        return next((kind for kind, pattern in TITLES.items() if pattern.search(title)), OTHER)
    return next((kind for kind, names in PROGRAMS.items() if name in names), OTHER)

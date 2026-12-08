"""Bestanden uit de Verkenner (of Finder, of een Linux-bestandsbeheerder) op het editorvenster slepen.

Dear PyGui kent geen 'bestand losgelaten'-gebeurtenis. Op Windows hangen we ons met ctypes tussen de berichten van het venster
(WM_DROPFILES). Op Linux en macOS gebruikt Dear PyGui GLFW; als zijn bibliotheek de GLFW-functies zichtbaar heeft, zetten we met
glfwSetDropCallback een eigen callback op het venster (niet getest op die systemen: lukt het niet, dan geeft install() False en
open je patches met Openen...). De paden komen in een lijst die de hoofdlus met take() ophaalt; in de callback doen we niets anders.
"""
import os
import sys

_dropped = []
_keep = []            # verwijzingen naar de callback en de oude vensterprocedure: mogen niet opgeruimd worden


def take():
    """De paden die sinds de vorige aanroep zijn losgelaten (en leegt de lijst)."""
    out = _dropped[:]
    del _dropped[:]
    return out


def install(title):
    """Laat het venster met deze titel (van dit proces) bestanden aannemen. True als het gelukt is."""
    try:
        return _install_win(title) if sys.platform == "win32" else _install_glfw()
    except Exception:                                        # noqa: BLE001  slepen is een extraatje: de editor werkt ook zonder
        return False


def _install_glfw():
    """Linux/macOS: de drop-callback van GLFW op het venster van Dear PyGui. Moet in de hoofdthread draaien, na het eerste
    frame (dan bestaat het venster en is zijn context de huidige)."""
    import ctypes
    import dearpygui._dearpygui as native

    lib = ctypes.CDLL(native.__file__)                       # al geladen: dlopen geeft dezelfde bibliotheek terug
    get_ctx, set_drop = lib.glfwGetCurrentContext, lib.glfwSetDropCallback   # AttributeError als GLFW niet zichtbaar is
    get_ctx.restype = ctypes.c_void_p
    win = get_ctx()
    if not win:                                              # geen OpenGL-context (bijv. Metal op macOS): venster onbekend
        return False
    DROPFUN = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_char_p))
    set_drop.argtypes = [ctypes.c_void_p, DROPFUN]
    set_drop.restype = ctypes.c_void_p

    def on_drop(_w, n, paths):
        for i in range(n):
            _dropped.append(paths[i].decode("utf-8", "replace"))
    cb = DROPFUN(on_drop)
    set_drop(win, cb)
    _keep.append(cb)
    return True


def _install_win(title):
    import ctypes
    from ctypes import wintypes

    user32, shell32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("shell32")
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    WM_DROPFILES, GWLP_WNDPROC = 0x0233, -4

    # ons venster vinden: zichtbaar, van dit proces, met de titel van de viewport
    pid, found = os.getpid(), []
    ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]

    def each(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid:
            buf = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, buf, 512)
            if buf.value == title:
                found.append(hwnd)
        return True
    user32.EnumWindows(ENUMPROC(each), 0)
    if not found:
        return False
    hwnd = found[0]

    set_proc = user32.SetWindowLongPtrW if ctypes.sizeof(ctypes.c_void_p) == 8 else user32.SetWindowLongW
    set_proc.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
    set_proc.restype = ctypes.c_void_p
    user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.CallWindowProcW.restype = LRESULT
    shell32.DragQueryFileW.argtypes = [ctypes.c_void_p, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
    shell32.DragQueryFileW.restype = wintypes.UINT
    shell32.DragFinish.argtypes = [ctypes.c_void_p]
    shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]

    old = []

    def proc(h, msg, wp, lp):
        if msg == WM_DROPFILES:
            try:
                n = shell32.DragQueryFileW(wp, 0xFFFFFFFF, None, 0)
                for i in range(n):
                    size = shell32.DragQueryFileW(wp, i, None, 0) + 1
                    buf = ctypes.create_unicode_buffer(size)
                    shell32.DragQueryFileW(wp, i, buf, size)
                    _dropped.append(buf.value)
            finally:
                shell32.DragFinish(wp)
            return 0
        return user32.CallWindowProcW(old[0], h, msg, wp, lp)

    cb = WNDPROC(proc)
    prev = set_proc(hwnd, GWLP_WNDPROC, ctypes.cast(cb, ctypes.c_void_p))
    if not prev:
        return False
    old.append(prev)
    _keep.extend([cb, prev])
    shell32.DragAcceptFiles(hwnd, True)
    return True

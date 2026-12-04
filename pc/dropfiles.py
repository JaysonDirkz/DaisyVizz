"""Bestanden uit de Verkenner op het editorvenster slepen (alleen Windows).

Dear PyGui kent geen 'bestand losgelaten'-gebeurtenis, dus we hangen ons met ctypes tussen de berichten van het venster
(WM_DROPFILES). De paden komen in een lijst die de hoofdlus met take() ophaalt; in de venster-callback zelf doen we niets anders.
Op andere systemen doet install() niets en geeft het False terug.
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
    if sys.platform != "win32":
        return False
    try:
        return _install_win(title)
    except Exception:                                        # noqa: BLE001  slepen is een extraatje: de editor werkt ook zonder
        return False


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

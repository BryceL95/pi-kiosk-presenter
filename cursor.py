"""
cursor.py - hide the mouse pointer on every screen.

Asks the X server to hide it (XFixesHideCursor), so it stays hidden over any
page, link or iframe, and between pages. CSS alone can't do that. The X server
shows the pointer again when this process ends.

Uses libX11 and libXfixes, which Chromium already needs; nothing to install.
"""

import ctypes

_display = None     # keep the connection open: closing it shows the pointer


def hide():
    """Hide the pointer. Returns True when hidden, False if it can't be."""
    global _display
    if _display:
        return True
    try:
        x11 = ctypes.CDLL("libX11.so.6")
        xfixes = ctypes.CDLL("libXfixes.so.3")
    except OSError as e:
        print(f"Could not hide the cursor: {e}")
        return False

    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x11.XDefaultRootWindow.restype = ctypes.c_ulong
    x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    int_p = ctypes.POINTER(ctypes.c_int)
    for query in (xfixes.XFixesQueryExtension, xfixes.XFixesQueryVersion):
        query.argtypes = [ctypes.c_void_p, int_p, int_p]
    xfixes.XFixesHideCursor.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    xfixes.XFixesHideCursor.restype = None

    display = x11.XOpenDisplay(None)        # $DISPLAY
    if not display:
        print("Could not hide the cursor: cannot open the X display")
        return False

    # HideCursor needs XFixes 4. Check first: Xlib ends the process on a
    # request the server doesn't support.
    a, b = ctypes.c_int(4), ctypes.c_int(0)
    if (not xfixes.XFixesQueryExtension(display, ctypes.byref(a), ctypes.byref(b))
            or not xfixes.XFixesQueryVersion(display, ctypes.byref(a), ctypes.byref(b))
            or a.value < 4):
        print("Could not hide the cursor: the X server lacks XFixes 4")
        x11.XCloseDisplay(display)
        return False

    xfixes.XFixesHideCursor(display, x11.XDefaultRootWindow(display))
    x11.XSync(display, 0)
    _display = display
    print("Cursor hidden")
    return True

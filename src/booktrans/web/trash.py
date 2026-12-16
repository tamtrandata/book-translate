"""Move a library directory through macOS's native Trash service."""
from __future__ import annotations

import ctypes
import sys
from pathlib import Path


def move_to_trash(path: Path) -> None:
    if sys.platform != "darwin":
        raise OSError("Hệ điều hành này chưa hỗ trợ chuyển vào Thùng rác.")
    objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
    ctypes.CDLL("/System/Library/Frameworks/Foundation.framework/Foundation")
    objc.objc_getClass.argtypes = [ctypes.c_char_p]
    objc.objc_getClass.restype = ctypes.c_void_p
    objc.sel_registerName.argtypes = [ctypes.c_char_p]
    objc.sel_registerName.restype = ctypes.c_void_p
    address = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value

    def send(receiver, selector, restype, types=(), args=()):
        fn = ctypes.CFUNCTYPE(restype, ctypes.c_void_p, ctypes.c_void_p, *types)(address)
        return fn(receiver, objc.sel_registerName(selector), *args)

    pool = send(objc.objc_getClass(b"NSAutoreleasePool"), b"new", ctypes.c_void_p)
    try:
        text = send(objc.objc_getClass(b"NSString"), b"stringWithUTF8String:", ctypes.c_void_p,
                    (ctypes.c_char_p,), (str(path).encode(),))
        url = send(objc.objc_getClass(b"NSURL"), b"fileURLWithPath:", ctypes.c_void_p,
                   (ctypes.c_void_p,), (text,))
        manager = send(objc.objc_getClass(b"NSFileManager"), b"defaultManager", ctypes.c_void_p)
        error = ctypes.c_void_p()
        ok = send(manager, b"trashItemAtURL:resultingItemURL:error:", ctypes.c_bool,
                  (ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)),
                  (url, None, ctypes.byref(error)))
        if not ok:
            raise OSError("Hệ điều hành từ chối thao tác chuyển vào Thùng rác.")
    finally:
        send(pool, b"drain", None)

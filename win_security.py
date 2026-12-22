"""Current-user DPAPI and local TCP peer checks. No administrator rights needed."""

import ctypes as c
import socket
import struct
from ctypes import wintypes as w
from pathlib import PureWindowsPath


class Blob(c.Structure):
    _fields_ = [("size", w.DWORD), ("data", c.c_void_p)]


def dpapi(raw, *, decrypt=False):
    crypt = c.WinDLL("crypt32", use_last_error=True)
    kernel = c.WinDLL("kernel32", use_last_error=True)
    func = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    func.argtypes = [
        c.POINTER(Blob),
        c.c_void_p,
        c.POINTER(Blob),
        c.c_void_p,
        c.c_void_p,
        w.DWORD,
        c.POINTER(Blob),
    ]
    func.restype = w.BOOL
    kernel.LocalFree.argtypes = [c.c_void_p]
    kernel.LocalFree.restype = c.c_void_p
    buf = c.create_string_buffer(raw)
    inp = Blob(len(raw), c.cast(buf, c.c_void_p))
    out = Blob()
    # CRYPTPROTECT_UI_FORBIDDEN, user scope only.
    if not func(c.byref(inp), None, None, None, None, 1, c.byref(out)):
        raise c.WinError(c.get_last_error())
    try:
        return c.string_at(out.data, out.size)
    finally:
        c.memset(out.data, 0, out.size)
        kernel.LocalFree(out.data)


def _connection_pid(table, client_port, server_port):
    # MIB_TCPTABLE_OWNER_PID. Each IPv4 row contains six DWORD fields.
    loop = socket.inet_aton("127.0.0.1")
    count = struct.unpack_from("<I", table)[0]
    for index in range(count):
        state, local, lp, remote, rp, pid = struct.unpack_from("<I4sI4sII", table, 4 + index * 24)
        if (
            state == 5
            and local == remote == loop
            and socket.ntohs(lp & 65535) == server_port
            and socket.ntohs(rp & 65535) == client_port
        ):
            return pid
    raise OSError("Cannot verify the VTS connection owner.")


def peer_image(client_port, server_port):
    helper = c.WinDLL("iphlpapi")
    query = helper.GetExtendedTcpTable
    query.argtypes = [c.c_void_p, c.POINTER(w.DWORD), w.BOOL, w.ULONG, w.ULONG, w.ULONG]
    query.restype = w.DWORD
    size = w.DWORD(16384)
    for _ in range(4):
        if size.value > 32 * 1024 * 1024:
            raise OSError("Local connection table too large.")
        buf = c.create_string_buffer(size.value)
        rc = query(buf, c.byref(size), False, socket.AF_INET, 5, 0)
        if rc == 0:
            break
        if rc != 122:
            raise c.WinError(rc)
    else:
        raise OSError("Cannot read the local connection table.")
    pid = _connection_pid(buf.raw, client_port, server_port)
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    kernel.OpenProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    kernel.CloseHandle.restype = w.BOOL
    kernel.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD)]
    kernel.QueryFullProcessImageNameW.restype = w.BOOL
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        raise c.WinError(c.get_last_error())
    try:
        length = w.DWORD(32768)
        path = c.create_unicode_buffer(length.value)
        if not kernel.QueryFullProcessImageNameW(handle, 0, path, c.byref(length)):
            raise c.WinError(c.get_last_error())
        return PureWindowsPath(path.value)
    finally:
        kernel.CloseHandle(handle)

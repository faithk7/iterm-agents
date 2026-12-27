"""Process-table snapshots from macOS libproc, with a ps fallback.

These blocking readers run in the server's worker thread. Every snapshot
retains all parent links; session_pids only limits full argument reads in
the native backend, allowing the detector to walk ancestors reliably.
"""

from __future__ import annotations

import contextlib
import ctypes
import functools
import os
import re
import subprocess
import sys

from iterm_agents.models import ProcessInfo


def build_process_table(session_pids: set[int] | None = None) -> dict[int, ProcessInfo]:
    """Read the process table in-process, falling back to `ps`."""
    with contextlib.suppress(OSError, AttributeError):
        return _libproc_process_table(session_pids)
    return _ps_process_table()


class _ProcBSDInfo(ctypes.Structure):
    """`struct proc_bsdinfo` from <sys/proc_info.h>."""

    _fields_ = [
        ("flags", ctypes.c_uint32),
        ("status", ctypes.c_uint32),
        ("xstatus", ctypes.c_uint32),
        ("pid", ctypes.c_uint32),
        ("ppid", ctypes.c_uint32),
        ("uid", ctypes.c_uint32),
        ("gid", ctypes.c_uint32),
        ("ruid", ctypes.c_uint32),
        ("rgid", ctypes.c_uint32),
        ("svuid", ctypes.c_uint32),
        ("svgid", ctypes.c_uint32),
        ("rfu", ctypes.c_uint32),
        ("comm", ctypes.c_char * 16),
        ("name", ctypes.c_char * 32),
        ("nfiles", ctypes.c_uint32),
        ("pgid", ctypes.c_uint32),
        ("pjobc", ctypes.c_uint32),
        ("tdev", ctypes.c_uint32),
        ("tpgid", ctypes.c_uint32),
        ("nice", ctypes.c_int32),
        ("start_sec", ctypes.c_uint64),
        ("start_usec", ctypes.c_uint64),
    ]


_PROC_PIDTBSDINFO = 3
_CTL_KERN = 1
_KERN_PROCARGS2 = 49


@functools.cache
def _libsystem() -> ctypes.CDLL:
    """Load and configure native call signatures once per process."""
    libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
    libc.proc_listallpids.argtypes = [ctypes.c_void_p, ctypes.c_int]
    libc.proc_pidinfo.argtypes = [
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint64,
        ctypes.c_void_p,
        ctypes.c_int,
    ]
    libc.sysctl.argtypes = [
        ctypes.POINTER(ctypes.c_int),
        ctypes.c_uint,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_size_t),
        ctypes.c_void_p,
        ctypes.c_size_t,
    ]
    libc.sysctlbyname.argtypes = [
        ctypes.c_char_p,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_size_t),
        ctypes.c_void_p,
        ctypes.c_size_t,
    ]
    return libc


@functools.cache
def _power_libraries() -> tuple[ctypes.CDLL, ctypes.CDLL]:
    """Configure the IOKit snapshot and Core Foundation collection APIs once."""
    io = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ptr = ctypes.c_void_p
    index = ctypes.c_long
    io.IOPMCopyAssertionsByProcess.argtypes = [ctypes.POINTER(ptr)]
    cf.CFDictionaryGetCount.argtypes = [ptr]
    cf.CFDictionaryGetCount.restype = index
    cf.CFDictionaryGetKeysAndValues.argtypes = [ptr, ctypes.POINTER(ptr), ctypes.POINTER(ptr)]
    cf.CFDictionaryGetKeysAndValues.restype = None
    cf.CFDictionaryGetValue.argtypes = [ptr, ptr]
    cf.CFDictionaryGetValue.restype = ptr
    cf.CFArrayGetCount.argtypes = [ptr]
    cf.CFArrayGetCount.restype = index
    cf.CFArrayGetValueAtIndex.argtypes = [ptr, index]
    cf.CFArrayGetValueAtIndex.restype = ptr
    cf.CFNumberGetValue.argtypes = [ptr, index, ptr]
    cf.CFNumberGetValue.restype = ctypes.c_bool
    cf.CFStringCreateWithCString.argtypes = [ptr, ctypes.c_char_p, ctypes.c_uint32]
    cf.CFStringCreateWithCString.restype = ptr
    cf.CFEqual.argtypes = [ptr, ptr]
    cf.CFEqual.restype = ctypes.c_bool
    cf.CFRelease.argtypes = [ptr]
    cf.CFRelease.restype = None
    return io, cf


def assertion_pids(reason: str) -> set[int]:
    """Read the same per-process power assertions as pmset without launching it."""
    io, cf = _power_libraries()
    snapshot = ctypes.c_void_p()
    if io.IOPMCopyAssertionsByProcess(ctypes.byref(snapshot)) or not snapshot:
        raise OSError("No power assertion snapshot")
    key = name = None
    try:
        utf8 = 0x08000100  # kCFStringEncodingUTF8
        key = cf.CFStringCreateWithCString(None, b"AssertName", utf8)
        name = cf.CFStringCreateWithCString(None, reason.encode(), utf8)
        if not key or not name:
            raise OSError("No assertion key")
        # IOPMLib.h specifies CFNumber (kCFNumberIntType) keys and arrays of dictionaries.
        count = cf.CFDictionaryGetCount(snapshot)
        pids = (ctypes.c_void_p * count)()
        groups = (ctypes.c_void_p * count)()
        cf.CFDictionaryGetKeysAndValues(snapshot, pids, groups)
        active: set[int] = set()
        for pid, group in zip(pids, groups, strict=True):
            for index in range(cf.CFArrayGetCount(group)):
                assertion = cf.CFArrayGetValueAtIndex(group, index)
                value = cf.CFDictionaryGetValue(assertion, key)
                if value and cf.CFEqual(value, name):
                    owner = ctypes.c_int()
                    if not cf.CFNumberGetValue(pid, 9, ctypes.byref(owner)):
                        raise OSError("Bad PID")
                    active.add(owner.value)
                    break
        return active
    finally:
        # The dictionary owns all its keys and values.
        for obj in (key, name, snapshot):
            if obj:
                cf.CFRelease(obj)


def _parse_procargs(raw: bytes) -> list[str]:
    """Read KERN_PROCARGS2 argv without including the environment.

    Layout: argc, the executable path, NUL padding, argc NUL-terminated args,
    then environment strings.
    """
    if len(raw) < 4:
        return []
    argc = int.from_bytes(raw[:4], sys.byteorder)
    start = raw.find(b"\0", 4)
    if start < 0:
        return []
    while start < len(raw) and raw[start] == 0:
        start += 1
    args = raw[start:].split(b"\0", argc)[:argc]
    return [arg.decode(errors="replace") for arg in args]


def _read_argv(pid: int, buffer: ctypes.Array[ctypes.c_char]) -> list[str]:
    mib = (ctypes.c_int * 3)(_CTL_KERN, _KERN_PROCARGS2, pid)
    size = ctypes.c_size_t(ctypes.sizeof(buffer))
    if _libsystem().sysctl(mib, 3, buffer, ctypes.byref(size), None, 0):
        return []
    return _parse_procargs(ctypes.string_at(buffer, size.value))


def foreground_arguments(pid: int, agent: str) -> list[str] | None:
    """Check the launch arguments even when the CLI hides iTerm's prompt marks."""
    started = foreground_agent(pid, agent)
    if started is None:
        return None
    argv = _read_argv(pid, ctypes.create_string_buffer(os.sysconf("SC_ARG_MAX")))
    if argv and foreground_agent(pid, agent) == started:
        return argv[1:]
    return None


def _libproc_process_table(session_pids: set[int] | None) -> dict[int, ProcessInfo]:
    """Read the process table without spawning `ps` on each scan.

    Only processes under a session shell need full arguments; other rows
    carry the process name, which is enough for ancestor walks to rule out.
    """
    libc = _libsystem()
    count = libc.proc_listallpids(None, 0)
    if count <= 0:
        raise OSError("proc_listallpids failed")
    pids = (ctypes.c_int * (count + 64))()
    count = libc.proc_listallpids(pids, ctypes.sizeof(pids))
    if count <= 0:
        raise OSError("proc_listallpids failed")

    info = _ProcBSDInfo()
    rows: dict[int, tuple[int, str]] = {}
    for pid in pids[:count]:
        read = libc.proc_pidinfo(pid, _PROC_PIDTBSDINFO, 0, ctypes.byref(info), ctypes.sizeof(info))
        if read == ctypes.sizeof(info):
            rows[pid] = (info.ppid, (info.name or info.comm).decode(errors="replace"))
    if not rows:
        raise OSError("no readable processes")

    if session_pids is None:
        wanted = set(rows)
    else:
        children: dict[int, list[int]] = {}
        for pid, (ppid, _) in rows.items():
            children.setdefault(ppid, []).append(pid)
        wanted, stack = set(), list(session_pids)
        while stack:
            pid = stack.pop()
            if pid not in wanted:
                wanted.add(pid)
                stack.extend(children.get(pid, []))

    argmax = ctypes.c_int()
    size = ctypes.c_size_t(ctypes.sizeof(argmax))
    if libc.sysctlbyname(b"kern.argmax", ctypes.byref(argmax), ctypes.byref(size), None, 0):
        raise OSError("kern.argmax unavailable")
    buffer = ctypes.create_string_buffer(argmax.value)
    table: dict[int, ProcessInfo] = {}
    for pid, (ppid, name) in rows.items():
        command = None
        if pid in wanted:
            command = " ".join(_read_argv(pid, buffer))
        table[pid] = ProcessInfo(pid=pid, ppid=ppid, command=command or name)
    return table


def _ps_process_table() -> dict[int, ProcessInfo]:
    """Build a process table from ps output.

    `command` includes arguments. Cursor Agent's on-disk launcher is a shell
    wrapper that execs a private `node` binary, so the executable basename
    alone is not enough to tell it from any other Node process.
    """
    result = subprocess.run(
        ["ps", "-axww", "-o", "pid,ppid,command"],
        capture_output=True,
        text=True,
        timeout=5,
    )
    if result.returncode != 0:
        raise RuntimeError("iterm-agents: process scan failed")

    table: dict[int, ProcessInfo] = {}
    for line in result.stdout.splitlines():
        parts = line.split(None, 2)
        if len(parts) < 3:
            continue
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
        except ValueError:
            continue
        table[pid] = ProcessInfo(pid=pid, ppid=ppid, command=parts[2].strip())
    if not table:
        raise RuntimeError("iterm-agents: process scan returned no valid rows")
    return table


def foreground_agent(pid: int, agent: str) -> float | None:
    """Identify a native CLI by its start time, only while it owns its terminal."""
    if sys.platform != "darwin" or pid <= 0:
        return None
    info = _ProcBSDInfo()
    size = ctypes.sizeof(info)
    read = _libsystem().proc_pidinfo(pid, _PROC_PIDTBSDINFO, 0, ctypes.byref(info), size)
    names = {"codex": (b"codex",), "agy": (b"agy", b"antigravity")}
    if (
        read != size
        or info.pid != pid
        or info.uid != os.getuid()
        or info.name not in names.get(agent, ())
        or not info.pgid
        or info.pgid != info.tpgid
        or info.tdev == 0xFFFFFFFF
    ):
        return None
    return float(info.start_sec + info.start_usec / 1_000_000)


_ROLLOUT = re.compile(
    rb"n/.*/sessions/\d{4}/\d{2}/\d{2}/rollout-\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}-"
    rb"([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\.jsonl"
)


def codex_session_id(pid: int) -> str | None:
    """Read only open file names of this Codex PID. Multiple threads are ambiguous."""
    started = foreground_agent(pid, "codex")
    if started is None:
        return None
    try:
        listing = subprocess.run(
            ["/usr/sbin/lsof", "-nP", "-F0n", "-p", str(pid)],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    ids = {
        match[1].decode("ascii")
        for field in listing.stdout.split(b"\0")
        if (match := _ROLLOUT.fullmatch(field))
    }
    if len(ids) == 1 and foreground_agent(pid, "codex") == started:
        return ids.pop()
    return None

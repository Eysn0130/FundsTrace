"""Run the review Harness on Windows where no socket reaches outside it.

The Harness and one relay process run in an AppContainer without any
capability, inside a Job that ends with this process. Such a token reaches no
network, the loopback addresses outside the container included, and reads only
what its container SID is granted. The single way out is a named pipe created
for one review; this module copies its bytes to that review's loopback gate
after checking that the peer holds the container token. Before the Harness
starts, the relay proves from inside that listeners of this process stay out of
reach. A check that fails ends the review; nothing falls back to a direct path.

Layouts and constants import on any system. Every call needs Windows x64.
"""
import ctypes
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import subprocess
import sys
import threading
import time

if sys.platform == "win32":
    import _winapi
    import msvcrt


CONTAINER = "FundsTrace.BackgroundReview"
_DESCRIPTION = "FundsTrace background review"
_JOB_MEMORY = 3 * 1024 ** 3
_CAPTURE = 1024 * 1024
_READY_SECONDS = 20
_BUFFER = 65536
_POLL_MS = 200
_PIPE_INSTANCES = 8
_EXIT_TERMINATED = 1

# Fixed widths: ctypes.wintypes maps DWORD to c_ulong, eight bytes on LP64 hosts.
BOOL = ctypes.c_int32
BYTE = ctypes.c_uint8
WORD = ctypes.c_uint16
DWORD = ctypes.c_uint32
HANDLE = PVOID = PSID = ctypes.c_void_p
LPCWSTR = ctypes.c_wchar_p
SIZE_T = ULONG_PTR = ctypes.c_size_t
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

CREATE_SUSPENDED = 0x00000004
DETACHED_PROCESS = 0x00000008
CREATE_UNICODE_ENVIRONMENT = 0x00000400
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
STARTF_USESTDHANDLES = 0x00000100
PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
WAIT_OBJECT_0 = 0
JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x00000400
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_EXTENDED_LIMIT_INFORMATION = 9
TOKEN_QUERY = 0x0008
TOKEN_USER_CLASS = 1
TOKEN_INTEGRITY_LEVEL_CLASS = 25
TOKEN_IS_APPCONTAINER_CLASS = 29
TOKEN_CAPABILITIES_CLASS = 30
TOKEN_APPCONTAINER_SID_CLASS = 31
SECURITY_MANDATORY_LOW_RID = 0x1000
SE_FILE_OBJECT = 1
DACL_SECURITY_INFORMATION = 0x00000004
LABEL_SECURITY_INFORMATION = 0x00000010
SDDL_REVISION_1 = 1
GRANT_ACCESS = 1
NO_INHERITANCE = 0x0
SUB_CONTAINERS_AND_OBJECTS_INHERIT = 0x3
INHERIT_ONLY_ACE = 0x08
TRUSTEE_IS_SID = 0
TRUSTEE_IS_WELL_KNOWN_GROUP = 5
ACCESS_ALLOWED_ACE_TYPE = 0
FILE_GENERIC_READ = 0x00120089
FILE_GENERIC_WRITE = 0x00120116
FILE_GENERIC_EXECUTE = 0x001200A0
READ_EXECUTE = FILE_GENERIC_READ | FILE_GENERIC_EXECUTE
MODIFY = 0x001301BF | 0x0040
PIPE_ACCESS_DUPLEX = 0x00000003
FILE_FLAG_OVERLAPPED = 0x40000000
FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
PIPE_REJECT_REMOTE_CLIENTS = 0x00000008
PIPE_CLIENT_ACCESS = FILE_GENERIC_READ | FILE_GENERIC_WRITE
HRESULT_ALREADY_EXISTS = 0x800700B7
_PIPE_CLOSED = (109, 232, 233, 995)


class SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Sid", PSID), ("Attributes", DWORD)]


class SECURITY_CAPABILITIES(ctypes.Structure):
    _fields_ = [("AppContainerSid", PSID), ("Capabilities", ctypes.POINTER(SID_AND_ATTRIBUTES)),
                ("CapabilityCount", DWORD), ("Reserved", DWORD)]


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [("cb", DWORD), ("lpReserved", PVOID), ("lpDesktop", PVOID), ("lpTitle", PVOID), ("dwX", DWORD),
                ("dwY", DWORD), ("dwXSize", DWORD), ("dwYSize", DWORD), ("dwXCountChars", DWORD),
                ("dwYCountChars", DWORD), ("dwFillAttribute", DWORD), ("dwFlags", DWORD), ("wShowWindow", WORD),
                ("cbReserved2", WORD), ("lpReserved2", PVOID), ("hStdInput", HANDLE), ("hStdOutput", HANDLE),
                ("hStdError", HANDLE)]


class STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", PVOID)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", HANDLE), ("hThread", HANDLE), ("dwProcessId", DWORD), ("dwThreadId", DWORD)]


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", DWORD), ("lpSecurityDescriptor", PVOID), ("bInheritHandle", BOOL)]


class TRUSTEE_W(ctypes.Structure):
    _fields_ = [("pMultipleTrustee", PVOID), ("MultipleTrusteeOperation", DWORD), ("TrusteeForm", DWORD),
                ("TrusteeType", DWORD), ("ptstrName", PVOID)]


class EXPLICIT_ACCESS_W(ctypes.Structure):
    _fields_ = [("grfAccessPermissions", DWORD), ("grfAccessMode", DWORD), ("grfInheritance", DWORD),
                ("Trustee", TRUSTEE_W)]


class ACL(ctypes.Structure):
    _fields_ = [("AclRevision", BYTE), ("Sbz1", BYTE), ("AclSize", WORD), ("AceCount", WORD), ("Sbz2", WORD)]


class ACE_HEADER(ctypes.Structure):
    _fields_ = [("AceType", BYTE), ("AceFlags", BYTE), ("AceSize", WORD)]


class ACCESS_ALLOWED_ACE(ctypes.Structure):
    _fields_ = [("Header", ACE_HEADER), ("Mask", DWORD), ("SidStart", DWORD)]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", DWORD), ("MinimumWorkingSetSize", SIZE_T), ("MaximumWorkingSetSize", SIZE_T),
                ("ActiveProcessLimit", DWORD), ("Affinity", ULONG_PTR), ("PriorityClass", DWORD),
                ("SchedulingClass", DWORD)]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", ctypes.c_uint64 * 6),
                ("ProcessMemoryLimit", SIZE_T), ("JobMemoryLimit", SIZE_T), ("PeakProcessMemoryUsed", SIZE_T),
                ("PeakJobMemoryUsed", SIZE_T)]


# Win64 sizes from the Windows SDK headers. A test compares the layouts above on any 64-bit host.
WIN64_SIZES = {
    SID_AND_ATTRIBUTES: 16, SECURITY_CAPABILITIES: 24, STARTUPINFOW: 104, STARTUPINFOEXW: 112,
    PROCESS_INFORMATION: 24, SECURITY_ATTRIBUTES: 24, TRUSTEE_W: 32, EXPLICIT_ACCESS_W: 48, ACL: 8, ACE_HEADER: 4,
    ACCESS_ALLOWED_ACE: 12, JOBOBJECT_BASIC_LIMIT_INFORMATION: 64, JOBOBJECT_EXTENDED_LIMIT_INFORMATION: 144,
}


class Unavailable(Exception):
    """The container could not be set up, failed its own check or was cancelled.

    `reason` is a fixed code and `facts` what was found before it stopped; neither carries a path or value.
    """

    def __init__(self, reason, facts=None):
        super().__init__(reason)
        self.reason = reason
        self.facts = dict(facts or {})


_API = None


def _api():
    global _API
    if _API is not None:
        return _API
    if sys.platform != "win32":
        raise Unavailable("windows only")

    class Api:
        pass

    w = Api()
    k32 = w.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    adv = w.adv = ctypes.WinDLL("advapi32", use_last_error=True)
    env = w.env = ctypes.WinDLL("userenv", use_last_error=True)
    P = ctypes.POINTER

    def bind(dll, name, restype, *argtypes):
        function = getattr(dll, name)
        function.restype, function.argtypes = restype, argtypes

    bind(k32, "CreateDirectoryW", BOOL, LPCWSTR, P(SECURITY_ATTRIBUTES))
    bind(k32, "CreateProcessW", BOOL, LPCWSTR, PVOID, PVOID, PVOID, BOOL, DWORD, PVOID, LPCWSTR, PVOID,
         P(PROCESS_INFORMATION))
    bind(k32, "InitializeProcThreadAttributeList", BOOL, PVOID, DWORD, DWORD, P(SIZE_T))
    bind(k32, "UpdateProcThreadAttribute", BOOL, PVOID, DWORD, ULONG_PTR, PVOID, SIZE_T, PVOID, PVOID)
    bind(k32, "DeleteProcThreadAttributeList", None, PVOID)
    bind(k32, "CreateJobObjectW", HANDLE, PVOID, LPCWSTR)
    bind(k32, "SetInformationJobObject", BOOL, HANDLE, ctypes.c_int, PVOID, DWORD)
    bind(k32, "QueryInformationJobObject", BOOL, HANDLE, ctypes.c_int, PVOID, DWORD, P(DWORD))
    bind(k32, "AssignProcessToJobObject", BOOL, HANDLE, HANDLE)
    bind(k32, "TerminateJobObject", BOOL, HANDLE, DWORD)
    bind(k32, "TerminateProcess", BOOL, HANDLE, DWORD)
    bind(k32, "ResumeThread", DWORD, HANDLE)
    bind(k32, "WaitForSingleObject", DWORD, HANDLE, DWORD)
    bind(k32, "GetExitCodeProcess", BOOL, HANDLE, P(DWORD))
    bind(k32, "CloseHandle", BOOL, HANDLE)
    bind(k32, "LocalFree", PVOID, PVOID)
    bind(k32, "GetCurrentProcess", HANDLE)
    bind(k32, "OpenProcess", HANDLE, DWORD, BOOL, DWORD)
    bind(k32, "CreateNamedPipeW", HANDLE, LPCWSTR, DWORD, DWORD, DWORD, DWORD, DWORD, DWORD, PVOID)
    bind(k32, "GetNamedPipeClientProcessId", BOOL, HANDLE, P(DWORD))
    bind(k32, "FlushFileBuffers", BOOL, HANDLE)
    bind(adv, "OpenProcessToken", BOOL, HANDLE, DWORD, P(HANDLE))
    bind(adv, "GetTokenInformation", BOOL, HANDLE, ctypes.c_int, PVOID, DWORD, P(DWORD))
    bind(adv, "ConvertSidToStringSidW", BOOL, PSID, P(PVOID))
    bind(adv, "EqualSid", BOOL, PSID, PSID)
    bind(adv, "GetSidSubAuthorityCount", P(ctypes.c_ubyte), PSID)
    bind(adv, "GetSidSubAuthority", P(DWORD), PSID, DWORD)
    bind(adv, "GetNamedSecurityInfoW", DWORD, LPCWSTR, ctypes.c_int, DWORD, PVOID, PVOID, P(PVOID), PVOID, P(PVOID))
    bind(adv, "SetNamedSecurityInfoW", DWORD, LPCWSTR, ctypes.c_int, DWORD, PSID, PSID, PVOID, PVOID)
    bind(adv, "SetEntriesInAclW", DWORD, DWORD, P(EXPLICIT_ACCESS_W), PVOID, P(PVOID))
    bind(adv, "GetAce", BOOL, PVOID, DWORD, P(PVOID))
    bind(adv, "ConvertStringSecurityDescriptorToSecurityDescriptorW", BOOL, LPCWSTR, DWORD, P(PVOID), PVOID)
    bind(adv, "GetSecurityDescriptorSacl", BOOL, PVOID, P(BOOL), P(PVOID), P(BOOL))
    bind(env, "CreateAppContainerProfile", ctypes.c_int32, LPCWSTR, LPCWSTR, LPCWSTR, PVOID, DWORD, P(PSID))
    bind(env, "DeriveAppContainerSidFromAppContainerName", ctypes.c_int32, LPCWSTR, P(PSID))
    bind(env, "DeleteAppContainerProfile", ctypes.c_int32, LPCWSTR)
    _API = w
    return w


def _check(result):
    if not result:
        raise ctypes.WinError(ctypes.get_last_error())
    return result


def _check_status(status):
    if status:
        raise ctypes.WinError(status)


def _sid_text(sid):
    w = _api()
    text = PVOID()
    _check(w.adv.ConvertSidToStringSidW(sid, ctypes.byref(text)))
    try:
        return ctypes.wstring_at(text.value)
    finally:
        w.k32.LocalFree(text)


def _token_buffer(token, info_class):
    w = _api()
    needed = DWORD(0)
    w.adv.GetTokenInformation(token, info_class, None, 0, ctypes.byref(needed))
    if not needed.value:
        raise ctypes.WinError(ctypes.get_last_error())
    data = ctypes.create_string_buffer(needed.value)
    _check(w.adv.GetTokenInformation(token, info_class, data, needed.value, ctypes.byref(needed)))
    return data


def _token_facts(process):
    """What the check relies on: container token, its SID, no capability, low integrity."""
    w = _api()
    token = HANDLE()
    _check(w.adv.OpenProcessToken(process, TOKEN_QUERY, ctypes.byref(token)))
    try:
        contained, size = DWORD(0), DWORD(0)
        _check(w.adv.GetTokenInformation(token, TOKEN_IS_APPCONTAINER_CLASS, ctypes.byref(contained),
                                         ctypes.sizeof(contained), ctypes.byref(size)))
        holder = _token_buffer(token, TOKEN_APPCONTAINER_SID_CLASS)
        sid = ctypes.cast(holder, ctypes.POINTER(PSID))[0]
        capabilities = ctypes.cast(_token_buffer(token, TOKEN_CAPABILITIES_CLASS), ctypes.POINTER(DWORD))[0]
        label = _token_buffer(token, TOKEN_INTEGRITY_LEVEL_CLASS)
        label_sid = ctypes.cast(label, ctypes.POINTER(SID_AND_ATTRIBUTES))[0].Sid
        rid = w.adv.GetSidSubAuthority(label_sid, w.adv.GetSidSubAuthorityCount(label_sid)[0] - 1)[0]
        return {"contained": bool(contained.value), "sid": _sid_text(sid) if sid else None,
                "capabilities": capabilities, "low_integrity": rid == SECURITY_MANDATORY_LOW_RID}
    finally:
        w.k32.CloseHandle(token)


def _own_user_sid():
    w = _api()
    token = HANDLE()
    _check(w.adv.OpenProcessToken(w.k32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)))
    try:
        user = _token_buffer(token, TOKEN_USER_CLASS)
        return _sid_text(ctypes.cast(user, ctypes.POINTER(SID_AND_ATTRIBUTES))[0].Sid)
    finally:
        w.k32.CloseHandle(token)


def private_workspace(parent):
    """Create the review tree with access for the calling user only.

    A Windows temp directory can give its creator WRITE_DAC but not WRITE_OWNER,
    which the mandatory label on the workspace and its children requires. Keep
    the parent's permissions untouched. Only grant() adds the container later.
    """
    w = _api()
    path = parent / "r"
    descriptor = PVOID()
    _check(w.adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        f"D:P(A;OICI;FA;;;{_own_user_sid()})", SDDL_REVISION_1, ctypes.byref(descriptor), None))
    try:
        attributes = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), descriptor.value, 0)
        _check(w.k32.CreateDirectoryW(str(path), ctypes.byref(attributes)))
    finally:
        w.k32.LocalFree(descriptor)
    return path


def container_sid(name=CONTAINER, *, create=True):
    """The container's SID pointer and text. The SID depends only on the name."""
    w = _api()
    sid = PSID()
    if create:
        result = w.env.CreateAppContainerProfile(name, name, _DESCRIPTION, None, 0, ctypes.byref(sid)) & 0xFFFFFFFF
        if result == 0:
            return sid, _sid_text(sid)
        if result != HRESULT_ALREADY_EXISTS:
            raise Unavailable("container profile")
    if w.env.DeriveAppContainerSidFromAppContainerName(name, ctypes.byref(sid)) != 0:
        raise Unavailable("container identity")
    return sid, _sid_text(sid)


def delete_container(name=CONTAINER):
    """Remove the container profile, as an uninstall does. True when it is gone."""
    return _api().env.DeleteAppContainerProfile(name) == 0


def _has_allow(dacl, sid, mask):
    w = _api()
    if not dacl:
        return False
    for index in range(ctypes.cast(dacl, ctypes.POINTER(ACL))[0].AceCount):
        ace = PVOID()
        if not w.adv.GetAce(dacl, index, ctypes.byref(ace)):
            continue
        entry = ctypes.cast(ace, ctypes.POINTER(ACCESS_ALLOWED_ACE))[0]
        if entry.Header.AceType != ACCESS_ALLOWED_ACE_TYPE or entry.Header.AceFlags & INHERIT_ONLY_ACE:
            continue
        if w.adv.EqualSid(ace.value + ACCESS_ALLOWED_ACE.SidStart.offset, sid) and entry.Mask & mask == mask:
            return True
    return False


def _label_low(path, folder):
    """Container tokens run at low integrity and write only to objects labelled low."""
    w = _api()
    descriptor = PVOID()
    _check(w.adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        "S:(ML;OICI;NW;;;LW)" if folder else "S:(ML;;NW;;;LW)", SDDL_REVISION_1, ctypes.byref(descriptor), None))
    try:
        present, defaulted, sacl = BOOL(0), BOOL(0), PVOID()
        _check(w.adv.GetSecurityDescriptorSacl(descriptor, ctypes.byref(present), ctypes.byref(sacl),
                                               ctypes.byref(defaulted)))
        _check_status(w.adv.SetNamedSecurityInfoW(path, SE_FILE_OBJECT, LABEL_SECURITY_INFORMATION,
                                                  None, None, None, sacl))
    finally:
        w.k32.LocalFree(descriptor)


def grant(path, sid, *, write=False):
    """Let the container read and run (or modify) `path` and what is below it. True when an entry was added.

    An entry that already covers the access is left alone, so a start after an
    update adds it again only where the files were replaced.
    """
    w = _api()
    path = os.path.abspath(path)
    folder = os.path.isdir(path)
    mask = MODIFY if write else READ_EXECUTE
    old, descriptor = PVOID(), PVOID()
    _check_status(w.adv.GetNamedSecurityInfoW(path, SE_FILE_OBJECT, DACL_SECURITY_INFORMATION, None, None,
                                              ctypes.byref(old), None, ctypes.byref(descriptor)))
    try:
        added = not _has_allow(old, sid, mask)
        if added:
            entry = EXPLICIT_ACCESS_W()
            entry.grfAccessPermissions, entry.grfAccessMode = mask, GRANT_ACCESS
            entry.grfInheritance = SUB_CONTAINERS_AND_OBJECTS_INHERIT if folder else NO_INHERITANCE
            entry.Trustee.TrusteeForm, entry.Trustee.TrusteeType = TRUSTEE_IS_SID, TRUSTEE_IS_WELL_KNOWN_GROUP
            entry.Trustee.ptstrName = sid.value if isinstance(sid, ctypes.c_void_p) else sid
            new = PVOID()
            _check_status(w.adv.SetEntriesInAclW(1, ctypes.byref(entry), old, ctypes.byref(new)))
            try:
                # Inheritable entries reach the existing children through this call.
                _check_status(w.adv.SetNamedSecurityInfoW(path, SE_FILE_OBJECT, DACL_SECURITY_INFORMATION,
                                                          None, None, new, None))
            finally:
                w.k32.LocalFree(new)
    finally:
        w.k32.LocalFree(descriptor)
    if write:
        _label_low(path, folder)
        for base, folders, files in os.walk(path) if folder else ():
            for name in folders:
                _label_low(os.path.join(base, name), True)
            for name in files:
                _label_low(os.path.join(base, name), False)
    return added


def links_in(root):
    """Count links and junctions in a tree. The realpath answer inside the container is right only at zero."""
    found = 0
    for base, folders, files in os.walk(root):
        for name in (*folders, *files):
            entry = os.lstat(os.path.join(base, name))
            if entry.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT or stat.S_ISLNK(entry.st_mode):
                found += 1
    return found


def environment(folder, extra):
    """The whole environment of a contained process: system basics, its own folder, the named extras."""
    root = os.environ["SystemRoot"]
    values = {
        "SystemRoot": root, "windir": root, "SystemDrive": os.environ.get("SystemDrive", "C:"),
        "PATH": f"{root}\\System32;{root}", "PATHEXT": ".COM;.EXE;.BAT;.CMD", "OS": "Windows_NT",
        "NUMBER_OF_PROCESSORS": os.environ.get("NUMBER_OF_PROCESSORS", "1"),
        "PROCESSOR_ARCHITECTURE": os.environ.get("PROCESSOR_ARCHITECTURE", "AMD64"),
        "TEMP": folder, "TMP": folder, "USERPROFILE": folder,
        # Creating a process in an AppContainer fails (203, variable not found) without these two.
        "APPDATA": os.path.join(folder, "roaming"), "LOCALAPPDATA": os.path.join(folder, "local"), **extra,
    }
    for name in ("APPDATA", "LOCALAPPDATA"):
        os.makedirs(values[name], exist_ok=True)
    for name, value in values.items():
        if not name or "=" in name or "\0" in name or "\0" in value:
            raise ValueError("Invalid environment entry")
    return values


def _environment_block(values):
    raw = ("".join(f"{name}={values[name]}\0" for name in sorted(values, key=str.upper)) + "\0").encode("utf-16-le")
    return ctypes.create_string_buffer(raw, len(raw))


def _spawn(command, folder, block, stdio, sid):
    """One suspended process inside the container, inheriting exactly its three standard handles."""
    w = _api()
    handles = (HANDLE * len(set(stdio)))(*sorted(set(stdio)))
    capabilities = SECURITY_CAPABILITIES()
    capabilities.AppContainerSid = sid.value if isinstance(sid, ctypes.c_void_p) else sid
    size = SIZE_T(0)
    w.k32.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(size))
    if not size.value:
        raise ctypes.WinError(ctypes.get_last_error())
    attributes = (ctypes.c_ubyte * size.value)()
    _check(w.k32.InitializeProcThreadAttributeList(attributes, 2, 0, ctypes.byref(size)))
    try:
        # The list stores these pointers, so both objects outlive CreateProcessW.
        _check(w.k32.UpdateProcThreadAttribute(attributes, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST, handles,
                                               ctypes.sizeof(handles), None, None))
        _check(w.k32.UpdateProcThreadAttribute(attributes, 0, PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
                                               ctypes.byref(capabilities), ctypes.sizeof(capabilities), None, None))
        startup = STARTUPINFOEXW()
        startup.StartupInfo.cb = ctypes.sizeof(startup)
        startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES
        startup.StartupInfo.hStdInput, startup.StartupInfo.hStdOutput, startup.StartupInfo.hStdError = stdio
        startup.lpAttributeList = ctypes.addressof(attributes)
        info = PROCESS_INFORMATION()
        line = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
        # No console and no console host: a host process would count against the Job.
        flags = EXTENDED_STARTUPINFO_PRESENT | CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT | DETACHED_PROCESS
        _check(w.k32.CreateProcessW(command[0], line, None, None, True, flags, block, folder,
                                    ctypes.byref(startup), ctypes.byref(info)))
    finally:
        w.k32.DeleteProcThreadAttributeList(attributes)
    return info


class _Process:
    """One contained process with its three pipes. Output is kept up to a fixed size."""

    def __init__(self, command, folder, block, sid, expected, job, payload=b"", prefixes=(), *, before_resume=None):
        w = _api()
        self.lines = {}
        self._seen = threading.Condition()
        self.output = {"stdout": bytearray(), "stderr": bytearray()}
        child, parent = [], []
        try:
            for index in range(3):
                read, write = _winapi.CreatePipe(None, 0)
                child.append(read if index == 0 else write)
                parent.append(write if index == 0 else read)
            for handle in child:
                os.set_handle_inheritable(handle, True)
            info = _spawn(command, folder, block, tuple(child), sid)
        except BaseException:
            for handle in child + parent:
                _winapi.CloseHandle(handle)
            raise
        for handle in child:
            _winapi.CloseHandle(handle)
        self.handle, self.pid = info.hProcess, info.dwProcessId
        try:
            facts = _token_facts(info.hProcess)
            if not (facts["contained"] and facts["sid"] == expected and facts["capabilities"] == 0
                    and facts["low_integrity"]):
                raise Unavailable("container token")
            _check(w.k32.AssignProcessToJobObject(job, info.hProcess))
            # Spawning and checking the suspended process can outlast the grant.
            # On refusal the cleanup below kills it before stdin carries any material.
            if before_resume is not None:
                before_resume()
            if w.k32.ResumeThread(info.hThread) == 0xFFFFFFFF:
                raise ctypes.WinError(ctypes.get_last_error())
        except BaseException:
            w.k32.TerminateProcess(info.hProcess, _EXIT_TERMINATED)
            w.k32.CloseHandle(info.hProcess)
            for handle in parent:
                _winapi.CloseHandle(handle)
            raise
        finally:
            w.k32.CloseHandle(info.hThread)
        self._threads = [threading.Thread(target=self._feed, args=(parent[0], payload), daemon=True)]
        for name, handle in (("stdout", parent[1]), ("stderr", parent[2])):
            self._threads.append(threading.Thread(target=self._drain, args=(name, handle, prefixes), daemon=True))
        for thread in self._threads:
            thread.start()

    @staticmethod
    def _feed(handle, payload):
        try:
            with os.fdopen(msvcrt.open_osfhandle(handle, 0), "wb", buffering=0) as writer:
                writer.write(payload)
        except OSError:
            pass

    def _drain(self, name, handle, prefixes):
        kept, pending = self.output[name], b""
        with os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY), "rb", buffering=0) as reader:
            while True:
                try:
                    chunk = reader.read(_BUFFER)
                except OSError:
                    break
                if not chunk:
                    break
                kept += chunk[:max(0, _CAPTURE - len(kept))]
                if name == "stdout" and prefixes:
                    *complete, pending = (pending + chunk)[-_BUFFER:].split(b"\n")
                    for line in complete:
                        tag, _, rest = line.decode("utf-8", "replace").strip().partition(" ")
                        if tag in prefixes:
                            with self._seen:
                                self.lines.setdefault(tag, rest[:4096])
                                self._seen.notify_all()

    def line(self, tag, deadline):
        """The first stdout line with this tag, or None once the process ended or time ran out."""
        with self._seen:
            while tag not in self.lines and time.monotonic() < deadline:
                if self.wait(0) is not None:
                    # Give the reader a moment: the last line may be the answer.
                    self._seen.wait(1.0)
                    break
                self._seen.wait(0.05)
            return self.lines.get(tag)

    def wait(self, seconds):
        """The exit code, or None while the process is still running."""
        w = _api()
        if w.k32.WaitForSingleObject(self.handle, max(0, int(seconds * 1000))) != WAIT_OBJECT_0:
            return None
        code = DWORD(0)
        _check(w.k32.GetExitCodeProcess(self.handle, ctypes.byref(code)))
        return code.value

    def close(self):
        for thread in self._threads:
            thread.join(5)
        _api().k32.CloseHandle(self.handle)


class _PipeRelay:
    """Copies bytes between one named pipe and the review's loopback gate.

    The pipe admits this user and the container, carries a low label, refuses
    remote clients and must be the first of its name. A peer is identified from
    its process token before any byte moves; one that is not the container is dropped.
    """

    def __init__(self, gate_port, expected):
        w = _api()
        self.name = "\\\\.\\pipe\\FundsTrace.Review." + secrets.token_hex(16)
        self.gate_port, self.expected = gate_port, expected
        self.stop = threading.Event()
        self.relayed = self.dropped = 0
        self._count = threading.Lock()
        sddl = f"D:P(A;;FA;;;{_own_user_sid()})(A;;0x{PIPE_CLIENT_ACCESS:08x};;;{expected})S:(ML;;NW;;;LW)"
        self._descriptor = PVOID()
        _check(w.adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, SDDL_REVISION_1, ctypes.byref(self._descriptor), None))
        self._attributes = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), self._descriptor.value, 0)
        instances = [self._instance(first=True)]
        instances += [self._instance() for _ in range(_PIPE_INSTANCES - 1)]
        self._threads = [threading.Thread(target=self._serve, args=(handle,), daemon=True) for handle in instances]
        for thread in self._threads:
            thread.start()

    def _instance(self, first=False):
        flags = PIPE_ACCESS_DUPLEX | FILE_FLAG_OVERLAPPED | (FILE_FLAG_FIRST_PIPE_INSTANCE if first else 0)
        handle = _api().k32.CreateNamedPipeW(self.name, flags, PIPE_REJECT_REMOTE_CLIENTS, _PIPE_INSTANCES,
                                             _BUFFER, _BUFFER, 0, ctypes.byref(self._attributes))
        if handle in (None, INVALID_HANDLE_VALUE):
            raise ctypes.WinError(ctypes.get_last_error())
        return handle

    def _wait(self, overlapped, cancelled):
        """Bytes moved by one overlapped operation, or None when it ended."""
        while _winapi.WaitForMultipleObjects([overlapped.event], False, _POLL_MS) != _winapi.WAIT_OBJECT_0:
            if cancelled():
                overlapped.cancel()
                break
        try:
            moved, error = overlapped.GetOverlappedResult(True)
        except OSError:
            return None
        return None if error in _PIPE_CLOSED else moved

    def _serve(self, handle):
        while True:
            try:
                try:
                    pending = _winapi.ConnectNamedPipe(handle, overlapped=True)
                    connected = self._wait(pending, self.stop.is_set) is not None and not self.stop.is_set()
                except OSError:
                    connected = False
                if connected:
                    try:
                        self._relay(handle)
                    except OSError:
                        pass
            finally:
                _winapi.CloseHandle(handle)
            if self.stop.is_set():
                return
            try:
                handle = self._instance()
            except OSError:
                return

    def _is_container(self, handle):
        w = _api()
        pid = DWORD(0)
        _check(w.k32.GetNamedPipeClientProcessId(handle, ctypes.byref(pid)))
        process = _check(w.k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value))
        try:
            facts = _token_facts(process)
        finally:
            w.k32.CloseHandle(process)
        return facts["contained"] and facts["sid"] == self.expected and facts["capabilities"] == 0

    def _relay(self, handle):
        try:
            admitted = self._is_container(handle)
        except OSError:
            admitted = False
        if not admitted:
            with self._count:
                self.dropped += 1
            return
        upstream = socket.create_connection(("127.0.0.1", self.gate_port), timeout=5)
        upstream.settimeout(None)
        with self._count:
            self.relayed += 1
        done = threading.Event()

        def to_client():
            try:
                while data := upstream.recv(_BUFFER):
                    view = memoryview(data)
                    while view:
                        pending, _ = _winapi.WriteFile(handle, bytes(view), overlapped=True)
                        sent = self._wait(pending, self.stop.is_set)
                        if not sent:
                            return
                        view = view[sent:]
            except OSError:
                pass
            finally:
                done.set()

        worker = threading.Thread(target=to_client, daemon=True)
        worker.start()
        try:
            while not done.is_set():
                pending, _ = _winapi.ReadFile(handle, _BUFFER, overlapped=True)
                if not self._wait(pending, lambda: done.is_set() or self.stop.is_set()):
                    break
                upstream.sendall(pending.getbuffer())
        except OSError:
            pass
        if self.stop.is_set():
            # The review is over: nothing waits for the rest of a reply.
            upstream.close()
        else:
            try:
                # The client stopped sending. Let the gate finish its reply.
                if not done.is_set():
                    upstream.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            # The gate finishes its reply, unless the review ends meanwhile.
            limit = time.monotonic() + 30
            while not done.wait(0.2) and not self.stop.is_set() and time.monotonic() < limit:
                pass
            upstream.close()
        worker.join(5)
        # Closing without DisconnectNamedPipe leaves buffered reply bytes readable by the client.
        _api().k32.FlushFileBuffers(handle)

    def close(self):
        self.stop.set()
        for thread in self._threads:
            thread.join(5)
        _api().k32.LocalFree(self._descriptor)


class _Canaries:
    """Listeners of this process that the container must not reach."""

    def __init__(self):
        self.sockets, self.hits = [], 0
        self._count = threading.Lock()
        try:
            first = None
            for family, address in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET, "127.0.0.2"),
                                    (socket.AF_INET6, "::1")):
                listener = socket.socket(family, socket.SOCK_STREAM)
                self.sockets.append(listener)
                try:
                    listener.bind((address, first or 0))
                except OSError:
                    if first is None:
                        raise
                    # A shared port is optional. Every address must have a working listener.
                    listener.bind((address, 0))
                listener.listen(8)
                first = first or listener.getsockname()[1]
            for listener in self.sockets:
                threading.Thread(target=self._accept, args=(listener,), daemon=True).start()
            self._control()
        except BaseException as error:
            self.close()
            if isinstance(error, (OSError, RuntimeError)):
                raise Unavailable("canary") from None
            raise

    def _control(self):
        self.targets = [{"host": listener.getsockname()[0], "port": listener.getsockname()[1]}
                        for listener in self.sockets]
        # An address outside this machine (documentation range): it must stay unreachable too.
        self.outside = {"host": "203.0.113.7", "port": 443}
        # The control: from outside the container every canary answers.
        for target in self.targets:
            socket.create_connection((target["host"], target["port"]), timeout=5).close()
        deadline = time.monotonic() + 5
        while self.hits < len(self.targets) and time.monotonic() < deadline:
            time.sleep(0.01)
        self.control = self.hits
        if self.control != len(self.targets):
            raise Unavailable("canary control")

    def _accept(self, listener):
        while True:
            try:
                peer, _ = listener.accept()
            except OSError:
                return
            with self._count:
                self.hits += 1
            peer.close()

    def close(self):
        for listener in self.sockets:
            try:
                listener.close()
            except OSError:
                pass


def _job(processes):
    """Ends with this process, holds exactly the expected processes, lets none leave."""
    w = _api()
    job = _check(w.k32.CreateJobObjectW(None, None))
    limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    limits.BasicLimitInformation.LimitFlags = (JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_ACTIVE_PROCESS
                                               | JOB_OBJECT_LIMIT_JOB_MEMORY
                                               | JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION)
    limits.BasicLimitInformation.ActiveProcessLimit = processes
    limits.JobMemoryLimit = _JOB_MEMORY
    try:
        _check(w.k32.SetInformationJobObject(job, JOB_EXTENDED_LIMIT_INFORMATION, ctypes.byref(limits),
                                             ctypes.sizeof(limits)))
    except BaseException:
        w.k32.CloseHandle(job)
        raise
    return job


@dataclass
class Result:
    returncode: int | None
    stdout: bytes
    stderr: bytes
    facts: dict


# The review's Node runs under this file name, so that the crash-report exclusion
# below concerns it alone and not every node.exe of the user.
NODE_NAME = "fundstrace-review-node.exe"


def _check_local_dumps():
    """Refuse a review whose crash dump could be written outside this computer; returns the state.

    W2 runner evidence (windows-2022 and windows-2025, 2026-12-16), fail-fast crashes:
    - the LocalDumps key dumps every program by its presence alone, with or without
      values, with a subkey for another program only, and also while WER is switched
      off by machine policy; the per-user WER exclusion and a per-user LocalDumps
      entry do not stop it;
    - a machine-wide LocalDumps subkey for the review's Node with DumpCount 0 does;
    - an ordinary crash (access violation) inside the container leaves no dump: the
      Job ends it before WER.
    A dump in a local folder stays on this computer with the case data it was made
    from; a dump folder on a network share does not. Read the least favourable way:
    the review's Node counts as switched off only when the layer in force says
    DumpCount 0 explicitly (its own subkey when there is one, else the global key);
    otherwise every DumpFolder named in either layer, and WER's default folder, must
    resolve to a fixed local drive. Never records a folder or changes the policy.
    """
    return _local_dumps_policy()[0]


def _local_dumps_policy():
    """(state, folders): absent / off_for_review / local_folder, and the local folders a dump may land in."""
    import winreg

    base = r"SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps"

    def values(path):
        found = {}
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            for name in ("DumpFolder", "DumpCount"):
                try:
                    found[name] = winreg.QueryValueEx(key, name)[0]
                except FileNotFoundError:
                    pass
        return found

    try:
        machine = values(base)
    except FileNotFoundError:
        return "absent", []
    except OSError:
        raise Unavailable("local_dumps_unknown") from None
    try:
        own = values(base + "\\" + NODE_NAME)
    except FileNotFoundError:
        own = None
    except OSError:
        raise Unavailable("local_dumps_unknown") from None
    in_force = own if own is not None else machine
    if "DumpCount" in in_force and in_force["DumpCount"] == 0:
        return "off_for_review", []
    named = [layer["DumpFolder"] for layer in (own or {}, machine) if "DumpFolder" in layer]
    local = os.environ.get("LOCALAPPDATA")
    folders = []
    for folder in [*named, os.path.join(local, "CrashDumps") if local else None]:
        resolved = _resolve_local_folder(folder)
        if resolved is None:
            raise Unavailable("local_dumps_configured")
        folders.append(resolved)
    return "local_folder", folders


def _resolve_local_folder(folder):
    """The folder resolved through links and junctions when it lies on a fixed local drive, else None."""
    if not isinstance(folder, str):
        return None
    folder = os.path.expandvars(folder)
    if not _drive_path(folder):
        return None
    try:
        resolved = os.path.realpath(folder)
    except (OSError, ValueError):
        return None
    if resolved.startswith("\\\\?\\") and not resolved.upper().startswith("\\\\?\\UNC\\"):
        resolved = resolved[4:]
    if not _drive_path(resolved):
        return None  # a share, a \\?\UNC path or anything else that is not a drive letter
    return resolved if _on_fixed_local_drive(resolved) else None


def _drive_path(path):
    return len(path) >= 3 and path[0].isalpha() and path[1:3] in (":\\", ":/")


def clear_review_dumps(folders=None):
    """Delete crash dumps of the review's Node from the local folders a dump may land in.

    Before each review: a fail-fast crash of an earlier review may have left one (see
    _check_local_dumps). Only files named after the review's Node; by default only
    %LOCALAPPDATA%\\CrashDumps. A file that cannot be removed is counted, not raised.
    Returns (removed, left).
    """
    if folders is None:
        local = os.environ.get("LOCALAPPDATA")
        folders = [os.path.join(local, "CrashDumps")] if local and os.path.isabs(local) else []
    removed = left = 0
    prefix = NODE_NAME.lower() + "."
    for folder in dict.fromkeys(folders):
        try:
            entries = list(Path(folder).iterdir())
        except OSError:
            continue
        for entry in entries:
            name = entry.name.lower()
            if not (name.startswith(prefix) and name.endswith(".dmp")):
                continue
            try:
                if entry.is_symlink() or not entry.is_file():
                    left += 1
                    continue
                entry.unlink()
                removed += 1
            except OSError:
                left += 1
    return removed, left


def _on_fixed_local_drive(folder):
    """True only for a drive-letter path on a fixed local disk (DRIVE_FIXED)."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetDriveTypeW.restype, kernel.GetDriveTypeW.argtypes = ctypes.c_uint, (LPCWSTR,)
    return kernel.GetDriveTypeW(folder[:2] + "\\") == 3


def exclude_from_crash_reports(executable):
    """Keep Windows Error Reporting from collecting or sending a crash of the review's Node.

    Per user, without administrator rights. Only the dedicated file name is
    excluded; any other name is left alone and reported as not excluded.
    """
    if os.path.basename(executable).lower() != NODE_NAME:
        return False
    wer = ctypes.WinDLL("wer", use_last_error=True)
    add = wer.WerAddExcludedApplication
    add.restype, add.argtypes = ctypes.c_int32, (LPCWSTR, BOOL)
    return add(NODE_NAME, 0) == 0


def _probe_outcome(probe, *, dns=False, resolver=None):
    """Only an explicit denial or timeout counts as a negative control."""
    if not isinstance(probe, dict):
        return "error"
    outcome, code = probe.get("outcome"), probe.get("code")
    if code is None and outcome in ("timeout", "resolved" if dns else "connected"):
        return outcome
    if outcome == "error":
        if code in ("EACCES", "EPERM") or (not dns and code == "ECONNREFUSED"):
            return "refused"
        # Node's dns.lookup also reports ENOTFOUND for resource exhaustion, so ENOTFOUND counts only
        # when the same container then resolved a hosts-file name: the resolver works, the network
        # answer was refused. Windows Server 2025 (build 26100) answers a contained lookup this way,
        # where 2022 times out (W2 runner evidence, 2026-12-16).
        if (dns and code == "ENOTFOUND" and isinstance(resolver, dict)
                and resolver.get("outcome") == "resolved" and resolver.get("code") is None):
            return "refused"
        if code == "ETIMEDOUT":
            return "timeout"
    # A missing code, a local failure (e.g. EMFILE) or an unknown result proves nothing.
    return "error"


class Container:
    """One review inside the container. `cancel` may come from any thread."""

    def __init__(self, name=CONTAINER):
        self.name = name
        self._guard = threading.Lock()
        self._running = None
        self._cancelled = False
        # `interrupt` ends the run it finds and no later one: a run is ended by an interruption
        # that came at or after its own start.
        self._interrupted_at = None
        self._run_started = None
        self._prepared = None

    def prepare(self, readable, node):
        """Once per installation and run of the application: check the review files and grant access.

        This lies outside every review's time. A start after an update replaces the
        files and prepares again, so the access entries are added where they were lost.
        """
        self._prepared = None
        local_dumps = _check_local_dumps()
        # Where a dump may land: the named local folders as well as WER's default one.
        removed, left = clear_review_dumps(_local_dumps_policy()[1] if local_dumps == "local_folder" else None)
        facts = {"local_dumps": local_dumps, "dumps_removed": removed, "dumps_left": left}
        started = time.monotonic()
        try:
            sid, expected = container_sid(self.name)
            facts["container_sid"] = expected
            facts["links"] = sum(links_in(path) for path in readable if os.path.isdir(path))
            if facts["links"]:
                raise Unavailable("links_in_review_files", facts)
            facts["granted"] = sum(grant(path, sid) for path in readable)
            facts["crash_reports_excluded"] = exclude_from_crash_reports(node)
        except OSError:
            raise Unavailable("container_access", facts) from None
        facts["prepare_seconds"] = round(time.monotonic() - started, 1)
        if not facts["crash_reports_excluded"]:
            # A crash of the review's Node must not leave a report with review material.
            raise Unavailable("crash_reports_not_excluded", facts)
        self._prepared = (tuple(readable), facts)
        return facts

    def cancel(self):
        with self._guard:
            self._cancelled = True
            self.cancel_at = time.monotonic()
            if self._running is not None:
                self.cancel_terminated = bool(_api().k32.TerminateJobObject(self._running, _EXIT_TERMINATED))

    def interrupt(self, at=None):
        """End the review running now and only that one. Never waits; safe from any thread.

        `at` is when the interruption was decided (time.monotonic), if earlier than this call: a run that
        began after it is left alone.

        Each run creates its own Job and closes it in its own `finally`, so this only terminates the
        Job it finds: it neither latches like `cancel` nor clears `_running`. The next run starts a
        new Job and is served as before.
        """
        with self._guard:
            at = time.monotonic() if at is None else at
            self._interrupted_at = at if self._interrupted_at is None else max(self._interrupted_at, at)
            if self._running is not None and (self._run_started is None or at >= self._run_started):
                self.interrupt_terminated = bool(_api().k32.TerminateJobObject(self._running, _EXIT_TERMINATED))

    def run(self, *, relay, harness, payload, folder, readable, extra, gate_port, deadline, before_request=None,
            check_prompt=None, started=None):
        """Run `harness` (a command line) with `payload` on stdin; its model and tool are behind `gate_port`.

        `relay` is the command line of the in-container relay. `folder` is this
        review's own directory, the only place the container may write; `readable`
        are the installation paths it may read. `extra` adds environment entries;
        `FUNDS_TRACE_REVIEW_GATE` is set here to the relay's port inside the container.
        Any failure before the Harness ends raises `Unavailable` with its reason and the facts found so far.
        `started` is when the caller began this review (monotonic), if earlier than this call: an
        interruption since then ends this run too.
        """
        facts = {"isolation": "windows-appcontainer"}
        with self._guard:
            self._run_started = time.monotonic() if started is None else started
            self.interrupt_terminated = None
        try:
            return self._run(facts, relay, harness, payload, folder, readable, extra, gate_port, deadline,
                             before_request, check_prompt)
        except Unavailable as stopped:
            raise Unavailable(stopped.reason, {**facts, **stopped.facts}) from None
        except (OSError, TypeError, ValueError, KeyError) as error:
            # The class and Windows code only: never a message, which may carry a path.
            import traceback
            where = [f"{frame.name}:{frame.lineno}" for frame in traceback.extract_tb(error.__traceback__)][-3:]
            raise Unavailable("container_start", {**facts, "error": type(error).__name__, "at": where,
                                                  "winerror": getattr(error, "winerror", None)}) from None

    def _ended(self):
        # Under self._guard. Cancelled for good, or interrupted since this run began.
        return self._cancelled or (self._interrupted_at is not None and self._interrupted_at >= self._run_started)

    def _cancelled_now(self):
        with self._guard:
            return self._ended()

    def _run(self, facts, relay, harness, payload, folder, readable, extra, gate_port, deadline, before_request,
             check_prompt):
        w = _api()
        started = time.monotonic()
        sid, expected = container_sid(self.name)
        if self._prepared is None or self._prepared[0] != tuple(readable):
            raise Unavailable("container_not_prepared")
        facts.update(self._prepared[1])
        try:
            grant(folder, sid, write=True)
        except OSError:
            raise Unavailable("container_access") from None
        canaries = pipe = job = None
        processes = []
        main = None
        try:
            facts["step"] = "canaries"
            canaries = _Canaries()
            facts["step"] = "pipe"
            pipe = _PipeRelay(gate_port, expected)
            facts["step"] = "job"
            job = _job(2)
            with self._guard:
                # In the step that publishes the Job: an interruption either came before (and ends the
                # run here) or finds the Job and terminates it.
                if self._ended():
                    raise Unavailable("cancelled")
                self._running = job
            facts["step"] = "relay"
            base = environment(folder, {key: value for key, value in extra.items()
                                        if key != "FUNDS_TRACE_REVIEW_KEY"})
            targets = [*canaries.targets, canaries.outside]
            side = _Process(relay, folder, _environment_block({
                **base, "FUNDS_TRACE_REVIEW_PIPE": pipe.name,
                "FUNDS_TRACE_REVIEW_PROBES": json.dumps(targets)}), sid, expected, job,
                prefixes=("READY", "CHECK", "ERROR"))
            processes.append(side)
            # Its token was checked: a container token without any capability.
            facts["capabilities"] = 0
            if self._cancelled_now():
                raise Unavailable("cancelled")
            limit = min(deadline, time.monotonic() + _READY_SECONDS)
            try:
                port = json.loads(side.line("READY", limit) or "null")["port"]
                check = json.loads(side.line("CHECK", limit) or "null")
                tested = [{"host": probe["host"], "port": probe["port"]} for probe in check["probes"]]
                outcomes = [_probe_outcome(probe) for probe in check["probes"]]
                resolved = _probe_outcome(check["dns"], dns=True, resolver=check.get("resolver"))
                status = re.fullmatch(r"(HTTP/1\.[01] 405)(?: [^\r\n]*)?", check["pipe"])
                if any(type(probe["port"]) is not int for probe in tested):
                    raise TypeError
            except (TypeError, KeyError, ValueError):
                # A review cancelled or out of time while the relay checked is not an isolation fault.
                if self._cancelled_now():
                    raise Unavailable("cancelled") from None
                if time.monotonic() >= deadline:
                    raise Unavailable("deadline") from None
                raise Unavailable("container_relay") from None
            facts.update(probes=outcomes, dns=resolved, canary_hits=canaries.hits - canaries.control,
                         pipe_check=status[1] if status else "invalid")
            if (type(port) is not int or not 1 <= port <= 65535 or len(tested) != 4 or tested != targets
                    or resolved not in ("refused", "timeout")
                    or any(outcome not in ("refused", "timeout") for outcome in outcomes)
                    or facts["canary_hits"] != 0 or not status):
                raise Unavailable("container_check")
            # The installation may have been prepared long before this review.
            _check_local_dumps()

            # The relay's probes and the last policy check spend the same grant
            # as the Harness. Recheck the source before the task can reach it.
            def check_time():
                if self._cancelled_now():
                    raise Unavailable("cancelled")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise Unavailable("deadline")
                return max(1, int(remaining * 1000))

            def check_grant():
                if before_request is not None:
                    before_request()
                return check_time()

            def check_delivery():
                # A model load, connection or source check may have outlived
                # the last policy read. Keep the reason with this review only.
                try:
                    _check_local_dumps()
                    check_time()
                except Unavailable as stopped:
                    facts["stopped"] = stopped.reason
                    raise

            remaining_ms = check_grant()
            if check_prompt is not None:
                # Loading the model and counting the prompt spend the original
                # grant. Recheck policy and freshness before starting the Harness.
                check_prompt(check_delivery)
                _check_local_dumps()
                remaining_ms = check_grant()
            if "FUNDS_TRACE_REVIEW_MS" in base:
                base["FUNDS_TRACE_REVIEW_MS"] = str(min(remaining_ms, int(base["FUNDS_TRACE_REVIEW_MS"])))

            def before_resume():
                check_grant()
                check_delivery()

            facts["step"] = "harness"
            main = _Process(harness, folder, _environment_block({**base, "FUNDS_TRACE_REVIEW_GATE": str(port),
                                                                 "FUNDS_TRACE_REVIEW_KEY": extra["FUNDS_TRACE_REVIEW_KEY"]}),
                            sid, expected, job, payload, before_resume=before_resume)
            processes.append(main)
            if self._cancelled_now():
                raise Unavailable("cancelled")
            code = main.wait(max(0, deadline - time.monotonic()))
            facts.update(timed_out=code is None, pipe_clients=pipe.relayed, pipe_dropped=pipe.dropped,
                         harness_ended=round(time.monotonic() - started, 1))
            facts.pop("step")
        finally:
            with self._guard:
                self._running = None
            for step in (lambda: pipe is not None and pipe.stop.set(),
                         lambda: job is not None and w.k32.TerminateJobObject(job, _EXIT_TERMINATED),
                         *[(lambda process=process: (process.wait(5), process.close())) for process in processes],
                         lambda: pipe is not None and pipe.close(),
                         # Counted once every contained process is gone and before the listeners close.
                         lambda: canaries is not None and facts.update(canary_hits=canaries.hits - canaries.control),
                         lambda: canaries is not None and canaries.close(),
                         lambda: job is not None and w.k32.CloseHandle(job)):
                try:
                    step()
                except (OSError, ValueError):
                    pass
            with self._guard:
                if self._interrupted_at is not None and self._interrupted_at >= self._run_started:
                    # None when the interruption came before this run had a Job to terminate.
                    facts["interrupt_terminated"] = self.interrupt_terminated
        facts["cleaned_up"] = round(time.monotonic() - started, 1)
        if getattr(self, "cancel_at", None) is not None:
            facts.update(cancel_after=round(self.cancel_at - started, 1),
                         cancel_terminated=getattr(self, "cancel_terminated", None))
        if facts["canary_hits"] != 0:
            raise Unavailable("container_check")
        # The gate refuses a later delivery on a request thread. Propagate
        # its refusal on the owning thread even if the Harness exits normally.
        if "stopped" in facts:
            raise Unavailable(facts["stopped"])
        if self._cancelled_now():
            raise Unavailable("cancelled")
        stderr = bytes(main.output["stderr"])
        for line in stderr.splitlines():
            if line.startswith(b"fundstrace-realpath: "):
                facts["realpath"] = _realpath_counts(line.split(b" ", 1)[1])
        return Result(code, bytes(main.output["stdout"]), stderr, facts)


def _realpath_counts(raw):
    """The support module's count line, reduced to small non-negative counts. Anything else is dropped."""
    try:
        value = json.loads(raw[:2048])
    except ValueError:
        return None
    if type(value) is not dict:
        return None
    counts = {key: value.get(key) for key in ("calls", "native", "answered")}
    passed = value.get("passed_on")
    if (any(type(count) is not int or count < 0 for count in counts.values()) or type(passed) is not dict
            or len(passed) > 8 or any(not isinstance(code, str) or len(code) > 16 or type(count) is not int
                                      or count < 0 for code, count in passed.items())):
        return None
    return {**counts, "passed_on": passed}

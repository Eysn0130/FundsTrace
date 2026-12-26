//! The Win32 calls this program makes, declared by hand.
#![allow(non_snake_case, clippy::upper_case_acronyms)]
use std::ffi::c_void;

pub type HANDLE = *mut c_void;
pub type BOOL = i32;
pub type PSID = *mut c_void;

pub const INVALID_HANDLE_VALUE: HANDLE = -1isize as HANDLE;
pub const TOKEN_QUERY: u32 = 8;
pub const TOKEN_ALL: u32 = 0x0001 | 0x0002 | 0x0008 | 0x0080; // ASSIGN_PRIMARY | DUPLICATE | QUERY | ADJUST_DEFAULT
pub const TOKEN_USER: i32 = 1;
pub const TOKEN_GROUPS: i32 = 2;
pub const SE_GROUP_ENABLED: u32 = 0x4;
pub const SE_GROUP_USE_FOR_DENY_ONLY: u32 = 0x10;

pub const READ_CONTROL: u32 = 0x0002_0000;
pub const WRITE_DAC: u32 = 0x0004_0000;
pub const FILE_READ_ATTRIBUTES: u32 = 0x80;
pub const FILE_LIST_DIRECTORY: u32 = 0x1;
pub const SHARE_ALL: u32 = 0x7;
pub const SHARE_READ_DELETE: u32 = 0x5;
pub const OPEN_EXISTING: u32 = 3;
/// BACKUP_SEMANTICS (to open folders) | OPEN_REPARSE_POINT (never through a link).
pub const OPEN_AS_IS: u32 = 0x0200_0000 | 0x0020_0000;
pub const ATTRIBUTE_DIRECTORY: u32 = 0x10;
pub const ATTRIBUTE_REPARSE_POINT: u32 = 0x400;
pub const DACL_SECURITY_INFORMATION: u32 = 0x4;
pub const PROTECTED_DACL_SECURITY_INFORMATION: u32 = 0x8000_0000;
pub const FILE_ID_BOTH_DIRECTORY_INFO: i32 = 10;
pub const FILE_ID_BOTH_DIRECTORY_RESTART_INFO: i32 = 11;
pub const ERROR_NO_MORE_FILES: u32 = 18;
pub const INFINITE: u32 = u32::MAX;
pub const CREATE_SUSPENDED: u32 = 0x4;
pub const JOB_EXTENDED_LIMITS: i32 = 9;
/// KILL_ON_JOB_CLOSE | SILENT_BREAKAWAY_OK: the Host ends with this program; what it starts is as upstream's.
pub const JOB_LIMITS: u32 = 0x2000 | 0x1000;

#[repr(C)]
pub struct SidAndAttributes {
    pub sid: PSID,
    pub attributes: u32,
}
#[repr(C)]
pub struct Luid {
    pub low: u32,
    pub high: i32,
}
#[repr(C)]
pub struct LuidAndAttributes {
    pub luid: Luid,
    pub attributes: u32,
}
#[repr(C)]
#[derive(Default)]
pub struct FileInformation {
    pub attributes: u32,
    pub times: [u32; 6],
    pub volume: u32,
    pub size: [u32; 2],
    pub links: u32,
    pub index: [u32; 2],
}
#[repr(C)]
pub struct StartupInfo {
    pub size: u32,
    pub reserved: *mut u16,
    pub desktop: *mut u16,
    pub title: *mut u16,
    pub numbers: [u32; 8],
    pub show: u16,
    pub reserved2_size: u16,
    pub reserved2: *mut u8,
    pub std: [HANDLE; 3],
}
#[repr(C)]
pub struct ProcessInformation {
    pub process: HANDLE,
    pub thread: HANDLE,
    pub pid: u32,
    pub tid: u32,
}
/// JOBOBJECT_EXTENDED_LIMIT_INFORMATION on x64; only the flags are set.
#[repr(C, align(8))]
pub struct JobLimits {
    pub times: [u64; 2],
    pub flags: u32,
    pub rest: [u32; 31],
}

pub const PROCESS_QUERY_LIMITED_INFORMATION: u32 = 0x1000;
pub const ERROR_INSUFFICIENT_BUFFER: u32 = 122;
pub const FILE_PERSISTENT_ACLS: u32 = 8;
pub const ACCESS_ALLOWED_CALLBACK: u8 = 9;

#[link(name = "kernel32")]
extern "system" {
    pub fn GetLastError() -> u32;
    pub fn GetCurrentProcess() -> HANDLE;
    pub fn CloseHandle(handle: HANDLE) -> BOOL;
    pub fn LocalFree(memory: *mut c_void) -> *mut c_void;
    pub fn GetCommandLineW() -> *const u16;
    pub fn GetStartupInfoW(info: *mut StartupInfo);
    pub fn SetHandleInformation(handle: HANDLE, mask: u32, flags: u32) -> BOOL;
    pub fn ResumeThread(thread: HANDLE) -> u32;
    pub fn TerminateProcess(process: HANDLE, code: u32) -> BOOL;
    pub fn WaitForSingleObject(handle: HANDLE, milliseconds: u32) -> u32;
    pub fn GetExitCodeProcess(process: HANDLE, code: *mut u32) -> BOOL;
    pub fn SetConsoleCtrlHandler(handler: *const c_void, add: BOOL) -> BOOL;
    pub fn CreateJobObjectW(attributes: *const c_void, name: *const u16) -> HANDLE;
    pub fn SetInformationJobObject(job: HANDLE, class: i32, info: *const c_void, size: u32) -> BOOL;
    pub fn AssignProcessToJobObject(job: HANDLE, process: HANDLE) -> BOOL;
    pub fn CreateFileW(name: *const u16, access: u32, share: u32, security: *const c_void, creation: u32, flags: u32, template: HANDLE) -> HANDLE;
    pub fn GetFileInformationByHandle(file: HANDLE, info: *mut FileInformation) -> BOOL;
    pub fn K32EnumProcesses(ids: *mut u32, size: u32, needed: *mut u32) -> BOOL;
    pub fn OpenProcess(access: u32, inherit: BOOL, id: u32) -> HANDLE;
    pub fn GetVolumeInformationByHandleW(file: HANDLE, name: *mut u16, name_size: u32, serial: *mut u32, longest: *mut u32, flags: *mut u32,
        system: *mut u16, system_size: u32) -> BOOL;
    pub fn GetFileInformationByHandleEx(file: HANDLE, class: i32, buffer: *mut c_void, size: u32) -> BOOL;
}
/// UNICODE_STRING, OBJECT_ATTRIBUTES and IO_STATUS_BLOCK, to open a name in an open folder.
#[repr(C)]
pub struct NtName {
    pub length: u16,
    pub room: u16,
    pub text: *const u16,
}
#[repr(C)]
pub struct NtObject {
    pub size: u32,
    pub folder: HANDLE,
    pub name: *const NtName,
    pub attributes: u32,
    pub security: *const c_void,
    pub quality: *const c_void,
}
pub const SYNCHRONIZE: u32 = 0x0010_0000;
/// FILE_OPEN_REPARSE_POINT | FILE_OPEN_FOR_BACKUP_INTENT | FILE_SYNCHRONOUS_IO_NONALERT.
pub const NT_OPEN_AS_IS: u32 = 0x0020_0000 | 0x4000 | 0x20;
pub const DELETE: u32 = 0x0001_0000;
pub const FILE_READ_DATA: u32 = 0x1;
pub const FILE_WRITE_DATA: u32 = 0x2;
pub const FILE_APPEND_DATA: u32 = 0x4;
pub const FILE_WRITE_ATTRIBUTES: u32 = 0x100;
pub const NT_OPEN: u32 = 1;
pub const NT_CREATE: u32 = 2;
pub const NT_OPEN_IF: u32 = 3;
pub const NT_DIRECTORY: u32 = 0x1;
pub const ACCESS_DENIED: u32 = 0xC000_0022;
pub const NAME_COLLISION: u32 = 0xC000_0035;
pub const NAME_NOT_FOUND: u32 = 0xC000_0034;
pub const DELETE_PENDING: u32 = 0xC000_0056;
/// FileDispositionInformationEx: DELETE | POSIX_SEMANTICS | IGNORE_READONLY_ATTRIBUTE.
pub const NT_REMOVE: (u32, u32) = (64, 0x1 | 0x2 | 0x10);
/// FileRenameInformationEx: POSIX_SEMANTICS | IGNORE_READONLY_ATTRIBUTE.
pub const NT_RENAME: (u32, u32) = (65, 0x2 | 0x40);
#[link(name = "ntdll")]
extern "system" {
    pub fn NtSetInformationFile(file: HANDLE, status: *mut [usize; 2], info: *const c_void, size: u32, class: u32) -> i32;
    pub fn NtCreateFile(file: *mut HANDLE, access: u32, object: *const NtObject, status: *mut [usize; 2], size: *const i64, attributes: u32,
        share: u32, disposition: u32, options: u32, extra: *const c_void, extra_size: u32) -> i32;
}
#[link(name = "advapi32")]
extern "system" {
    pub fn OpenProcessToken(process: HANDLE, access: u32, token: *mut HANDLE) -> BOOL;
    pub fn GetTokenInformation(token: HANDLE, class: i32, buffer: *mut c_void, size: u32, needed: *mut u32) -> BOOL;
    pub fn ConvertSidToStringSidW(sid: PSID, text: *mut *mut u16) -> BOOL;
    pub fn LookupPrivilegeValueW(system: *const u16, name: *const u16, luid: *mut Luid) -> BOOL;
    pub fn CreateRestrictedToken(token: HANDLE, flags: u32, disable_count: u32, disable: *const SidAndAttributes, delete_count: u32,
        delete: *const LuidAndAttributes, restrict_count: u32, restrict: *const SidAndAttributes, new: *mut HANDLE) -> BOOL;
    pub fn CreateProcessAsUserW(token: HANDLE, application: *const u16, command: *mut u16, process: *const c_void, thread: *const c_void,
        inherit: BOOL, flags: u32, environment: *const c_void, directory: *const u16, startup: *const StartupInfo, info: *mut ProcessInformation) -> BOOL;
    pub fn ConvertStringSecurityDescriptorToSecurityDescriptorW(text: *const u16, revision: u32, descriptor: *mut *mut c_void, size: *mut u32) -> BOOL;
    pub fn GetKernelObjectSecurity(handle: HANDLE, information: u32, descriptor: *mut c_void, size: u32, needed: *mut u32) -> BOOL;
    pub fn SetKernelObjectSecurity(handle: HANDLE, information: u32, descriptor: *const c_void) -> BOOL;
}

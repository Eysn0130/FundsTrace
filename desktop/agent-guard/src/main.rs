//! `agent-guard`: Windows keeps the Agent, and every process it starts, out of the app's data.
//!
//! How it works. The user's own sign-in token carries groups that nothing else on the computer depends on, such as
//! "This Organization". A folder is *stamped* so that it opens only to the user *while a named group is enabled in the
//! token* (a conditional access entry). The app's processes have those groups. A Host is started with a copy of the
//! token in which they are deny-only: Windows gives every process the Host starts the same token, and no process can
//! enable a deny-only group again. The check is on the file itself, so another shell, a script, a link, a short name
//! or a `\\?\` path changes nothing.
//!
//! What it cannot do. A process of the same user that was not started by the Host (Explorer, the task scheduler) has
//! the full token; see docs/agent-data-guard.md.
//!
//! ```text
//! agent-guard groups                          the enabled groups of this process, one SID a line
//! agent-guard stamp < plan                    one line a folder or file: policy TAB path (see `policy`)
//! agent-guard held <sid,sid>                 per process that lacks these groups on purpose: its enabled groups
//! agent-guard run <sid,sid> -- <command line>  the command with these groups deny-only; its exit code
//! ```
//! Failures print `agent-guard: …` and exit 125; the command is never started with the full token.
#[cfg(windows)]
mod win;

#[cfg(not(windows))]
fn main() {
    eprintln!("agent-guard: Windows only");
    std::process::exit(125);
}

#[cfg(windows)]
fn main() {
    let words: Vec<String> = std::env::args().skip(1).collect();
    let result = match words.first().map(String::as_str) {
        Some("groups") => imp::groups(),
        Some("stamp") => imp::stamp(),
        Some("held") if words.len() == 2 => imp::held(&words[1]),
        Some("run") if words.len() > 3 && words[2] == "--" => imp::run(&words[1]),
        _ => Err("usage: groups | stamp | held <sids> | run <sids> -- <command>".into()),
    };
    match result {
        Ok(code) => std::process::exit(code),
        Err(message) => {
            eprintln!("agent-guard: {message}");
            std::process::exit(125);
        }
    }
}

#[cfg(windows)]
mod imp {
    use super::win::*;
    use std::io::Read;
    use std::os::windows::ffi::OsStrExt;
    use std::path::Path;
    use std::ptr::{null, null_mut};

    type Outcome<T> = Result<T, String>;

    fn failed(what: &str) -> String {
        format!("{what} failed ({})", unsafe { GetLastError() })
    }
    fn wide(text: &str) -> Vec<u16> {
        text.encode_utf16().chain([0]).collect()
    }
    struct Handle(HANDLE);
    impl Drop for Handle {
        fn drop(&mut self) {
            unsafe { CloseHandle(self.0) };
        }
    }

    fn own_token() -> Outcome<Handle> {
        let mut token = null_mut();
        if unsafe { OpenProcessToken(GetCurrentProcess(), TOKEN_ALL, &mut token) } == 0 {
            return Err(failed("OpenProcessToken"));
        }
        Ok(Handle(token))
    }
    /// Eight-byte aligned, as the structures in it need.
    fn token_facts(token: &Handle, class: i32) -> Outcome<Vec<u64>> {
        let mut size = 0;
        unsafe { GetTokenInformation(token.0, class, null_mut(), 0, &mut size) };
        let mut buffer = vec![0u64; (size as usize).div_ceil(8).max(1)];
        if unsafe { GetTokenInformation(token.0, class, buffer.as_mut_ptr().cast(), (buffer.len() * 8) as u32, &mut size) } == 0 {
            return Err(failed("GetTokenInformation"));
        }
        Ok(buffer)
    }
    fn sid_text(sid: PSID) -> Outcome<String> {
        let mut text: *mut u16 = null_mut();
        if unsafe { ConvertSidToStringSidW(sid, &mut text) } == 0 {
            return Err(failed("ConvertSidToStringSid"));
        }
        let mut length = 0;
        unsafe {
            while *text.add(length) != 0 {
                length += 1;
            }
            let found = String::from_utf16_lossy(std::slice::from_raw_parts(text, length));
            LocalFree(text.cast());
            Ok(found)
        }
    }
    fn own_groups(facts: &[u64]) -> &[SidAndAttributes] {
        unsafe {
            let count = *facts.as_ptr().cast::<u32>() as usize;
            std::slice::from_raw_parts(facts.as_ptr().add(1).cast(), count)
        }
    }

    pub fn groups() -> Outcome<i32> {
        let facts = token_facts(&own_token()?, TOKEN_GROUPS)?;
        for group in own_groups(&facts) {
            if group.attributes & SE_GROUP_ENABLED != 0 && group.attributes & SE_GROUP_USE_FOR_DENY_ONLY == 0 {
                println!("{}", sid_text(group.sid)?);
            }
        }
        Ok(0)
    }

    /// The processes a Host started and that still run, whoever started the Host. Another user's cannot be asked.
    pub fn held(sids: &str) -> Outcome<i32> {
        let (mut ids, mut size) = (vec![0u32; 1024], 0u32);
        loop {
            if unsafe { K32EnumProcesses(ids.as_mut_ptr(), (ids.len() * 4) as u32, &mut size) } == 0 {
                return Err(failed("EnumProcesses"));
            }
            if (size as usize) < ids.len() * 4 {
                break;
            }
            ids.resize(ids.len() * 2, 0);
        }
        ids.truncate(size as usize / 4);
        for id in ids {
            let process = unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, id) };
            if process.is_null() {
                continue;
            }
            let (process, mut token) = (Handle(process), null_mut());
            if unsafe { OpenProcessToken(process.0, TOKEN_QUERY, &mut token) } == 0 {
                continue;
            }
            let Ok(facts) = token_facts(&Handle(token), TOKEN_GROUPS) else { continue };
            let (mut lacks, mut enabled) = (false, Vec::new());
            for group in own_groups(&facts) {
                let sid = sid_text(group.sid)?;
                if group.attributes & SE_GROUP_USE_FOR_DENY_ONLY != 0 {
                    lacks |= sids.split(',').any(|wanted| wanted == sid);
                } else if group.attributes & SE_GROUP_ENABLED != 0 {
                    enabled.push(sid);
                }
            }
            if lacks {
                println!("{}", enabled.join(","));
            }
        }
        Ok(0)
    }

    // --- run

    /// Rights over every file or process whatever its access list says. A Host never needs them.
    const PRIVILEGES: [&str; 12] = ["SeBackupPrivilege", "SeRestorePrivilege", "SeTakeOwnershipPrivilege", "SeDebugPrivilege",
        "SeTcbPrivilege", "SeSecurityPrivilege", "SeImpersonatePrivilege", "SeAssignPrimaryTokenPrivilege", "SeLoadDriverPrivilege",
        "SeManageVolumePrivilege", "SeRelabelPrivilege", "SeCreateTokenPrivilege"];

    fn kept_out_token(sids: &str) -> Outcome<Handle> {
        let token = own_token()?;
        let facts = token_facts(&token, TOKEN_GROUPS)?;
        let mut disable = Vec::new();
        for wanted in sids.split(',') {
            let mut found = false;
            for group in own_groups(&facts) {
                if sid_text(group.sid)?.eq_ignore_ascii_case(wanted) {
                    disable.push(SidAndAttributes { sid: group.sid, attributes: 0 });
                    found = true;
                }
            }
            if !found {
                return Err(format!("group {wanted} is not in this token"));
            }
        }
        let mut delete = Vec::new();
        for name in PRIVILEGES {
            let mut luid = Luid { low: 0, high: 0 };
            if unsafe { LookupPrivilegeValueW(null(), wide(name).as_ptr(), &mut luid) } != 0 {
                delete.push(LuidAndAttributes { luid, attributes: 0 });
            }
        }
        let mut new = null_mut();
        if unsafe {
            CreateRestrictedToken(token.0, 0, disable.len() as u32, disable.as_ptr(), delete.len() as u32, delete.as_ptr(), 0, null(), &mut new)
        } == 0
        {
            return Err(failed("CreateRestrictedToken"));
        }
        let new = Handle(new);
        // Read back: every named group must be deny-only now.
        let facts = token_facts(&new, TOKEN_GROUPS)?;
        for group in own_groups(&facts) {
            let sid = sid_text(group.sid)?;
            if sids.split(',').any(|wanted| wanted.eq_ignore_ascii_case(&sid))
                && (group.attributes & SE_GROUP_USE_FOR_DENY_ONLY == 0 || group.attributes & SE_GROUP_ENABLED != 0)
            {
                return Err(format!("group {sid} is still enabled"));
            }
        }
        Ok(new)
    }

    /// The text of the command as it was written, after `run <sids> -- `.
    fn command_line(sids: &str) -> Outcome<Vec<u16>> {
        let line = unsafe { GetCommandLineW() };
        let mut length = 0;
        unsafe {
            while *line.add(length) != 0 {
                length += 1;
            }
        }
        let line = unsafe { std::slice::from_raw_parts(line, length) };
        let mark: Vec<u16> = format!(" run {sids} -- ").encode_utf16().collect();
        let at = line.windows(mark.len()).position(|part| part == mark).ok_or("no command")?;
        Ok(line[at + mark.len()..].iter().copied().chain([0]).collect())
    }

    pub fn run(sids: &str) -> Outcome<i32> {
        let token = kept_out_token(sids)?;
        let mut command = command_line(sids)?;
        // The same start-up block: Node passes its pipes to a child in it.
        let mut startup: StartupInfo = unsafe { std::mem::zeroed() };
        unsafe { GetStartupInfoW(&mut startup) };
        startup.reserved = null_mut();
        for handle in startup.std {
            if !handle.is_null() && handle != INVALID_HANDLE_VALUE {
                unsafe { SetHandleInformation(handle, 1, 1) };
            }
        }
        let job = Handle(unsafe { CreateJobObjectW(null(), null()) });
        let mut limits: JobLimits = unsafe { std::mem::zeroed() };
        limits.flags = JOB_LIMITS;
        if job.0.is_null()
            || unsafe { SetInformationJobObject(job.0, JOB_EXTENDED_LIMITS, (&limits as *const JobLimits).cast(), size_of::<JobLimits>() as u32) } == 0
        {
            return Err(failed("SetInformationJobObject"));
        }
        // Ctrl+C is for the command, whose exit code this program returns.
        unsafe { SetConsoleCtrlHandler(null(), 1) };
        let mut info: ProcessInformation = unsafe { std::mem::zeroed() };
        if unsafe {
            CreateProcessAsUserW(token.0, null(), command.as_mut_ptr(), null(), null(), 1, CREATE_SUSPENDED, null(), null(), &startup, &mut info)
        } == 0
        {
            return Err(failed("CreateProcessAsUser"));
        }
        let (process, thread) = (Handle(info.process), Handle(info.thread));
        if unsafe { AssignProcessToJobObject(job.0, process.0) } == 0 || unsafe { ResumeThread(thread.0) } == u32::MAX {
            let message = failed("Starting the command");
            unsafe { TerminateProcess(process.0, 125) };
            return Err(message);
        }
        let mut code = 125;
        unsafe {
            WaitForSingleObject(process.0, INFINITE);
            GetExitCodeProcess(process.0, &mut code);
        }
        Ok(code as i32)
    }

    // --- stamp

    /// The access list of one policy, for the folder itself, the folders in it and the files in it.
    struct Stamp {
        root: Vec<u64>,
        folder: Vec<u64>,
        file: Vec<u64>,
        lone_file: Vec<u64>,
        /// The app's own files only: every one of them must take the stamp.
        linked: bool,
        /// Names in the folder itself that have a stamp of their own.
        skip: Vec<Vec<u16>>,
    }
    fn descriptor(text: &str) -> Outcome<Vec<u64>> {
        let (mut found, mut size) = (null_mut(), 0);
        if unsafe { ConvertStringSecurityDescriptorToSecurityDescriptorW(wide(text).as_ptr(), 1, &mut found, &mut size) } == 0 {
            return Err(failed("Reading the access list"));
        }
        let mut copy = vec![0u64; (size as usize).div_ceil(8)];
        unsafe {
            std::ptr::copy_nonoverlapping(found.cast::<u8>(), copy.as_mut_ptr().cast(), size as usize);
            LocalFree(found);
        }
        Ok(copy)
    }
    fn sid_list(sids: &str) -> Outcome<String> {
        if sids.is_empty() || !sids.split(',').all(|sid| sid.starts_with("S-1-") && sid[2..].bytes().all(|b| b.is_ascii_digit() || b == b'-')) {
            return Err("invalid group".into());
        }
        Ok(sids.split(',').map(|sid| format!("SID({sid})")).collect::<Vec<_>>().join(","))
    }
    /// `app=<sids>`: full access for the user while one of these groups is enabled (the app's own processes).
    /// `host=<sids>`: full access also while all of these are (the Host that owns the folder).
    /// `read`: the user may read and run, whatever the groups.
    /// `skip=<names>`: these, directly in the folder, are left alone.
    /// `open`: full access for the user, as in any folder of theirs. `links`: also stamp files that have several names.
    fn policy(text: &str, user: &str) -> Outcome<Stamp> {
        let (mut app, mut host, mut read, mut open, mut linked) = (None, None, false, false, false);
        let mut skip = Vec::new();
        for part in text.split(';') {
            match part.split_once('=') {
                Some(("app", sids)) => app = Some(sid_list(sids)?),
                Some(("host", sids)) => host = Some(sid_list(sids)?),
                None if part == "read" => read = true,
                Some(("skip", names)) => skip = names.split(',').map(|name| name.to_lowercase().encode_utf16().collect()).collect(),
                None if part == "open" => open = true,
                None if part == "links" => linked = true,
                _ => return Err(format!("unknown policy {part}")),
            }
        }
        let app = app.ok_or("a policy names the app's groups")?;
        let entries = |flags: &str, folder: bool| {
            let mut list = format!("(XA;{flags};FA;;;{user};(Member_of_Any {{{app}}}))");
            if let Some(host) = &host {
                list += &format!("(XA;{flags};FA;;;{user};(Member_of {{{host}}}))");
            }
            // An elevated app owns through Administrators; an elevated Host has that group too, so it is conditional.
            list += &format!("(XA;{flags};FA;;;BA;(Member_of_Any {{{app}}}))(A;{flags};FA;;;SY)");
            // The owner may always rewrite the list, unless an entry for OWNER RIGHTS says otherwise.
            list += &format!("(A;{flags};RC;;;OW)");
            if open {
                list += &format!("(A;{flags};FA;;;{user})");
            }
            if read {
                list += &format!("(A;{flags};0x1200a9;;;{user})");
            }
            // That a thing is there may be asked by its exact name, with its size and time. A program that was refused is
            // then told so, and not "no such file", which reads as if a deletion had worked.
            list += &format!("(A;{flags};0x100080;;;{user})");
            if folder {
                // A path through the folder resolves (attributes, traverse); its content is not listed.
                let own = flags.replace("OI", "");
                list += &format!("(A;{own};0x1000a0;;;{user})");
            }
            list
        };
        Ok(Stamp {
            root: descriptor(&format!("D:P{}", entries("OICI", true)))?,
            folder: descriptor(&format!("D:ARAI{}", entries("OICIID", true)))?,
            file: descriptor(&format!("D:ARAI{}", entries("ID", false)))?,
            lone_file: descriptor(&format!("D:P{}", entries("", false)))?,
            linked,
            skip,
        })
    }

    fn long(path: &Path) -> Vec<u16> {
        let text: Vec<u16> = path.as_os_str().encode_wide().collect();
        let prefix: Vec<u16> = r"\\?\".encode_utf16().collect();
        let plain = text.starts_with(&prefix) || text.starts_with(&prefix[..2]);
        (if plain { Vec::new() } else { prefix }).into_iter().chain(text).chain([0]).collect()
    }
    /// The object itself, never what a link at its place points to.
    fn open(path: &Path, access: u32) -> Outcome<Handle> {
        let file = unsafe { CreateFileW(long(path).as_ptr(), access, SHARE_ALL, null(), OPEN_EXISTING, OPEN_AS_IS, null_mut()) };
        if file == INVALID_HANDLE_VALUE {
            return Err(failed("Opening a protected file"));
        }
        Ok(Handle(file))
    }
    fn facts(file: &Handle) -> Outcome<FileInformation> {
        let mut info = FileInformation::default();
        if unsafe { GetFileInformationByHandle(file.0, &mut info) } == 0 {
            return Err(failed("GetFileInformationByHandle"));
        }
        Ok(info)
    }
    fn set(file: &Handle, descriptor: &[u64], protect: bool) -> Outcome<()> {
        let what = DACL_SECURITY_INFORMATION | if protect { PROTECTED_DACL_SECURITY_INFORMATION } else { 0 };
        if unsafe { SetKernelObjectSecurity(file.0, what, descriptor.as_ptr().cast()) } == 0 {
            return Err(failed("SetKernelObjectSecurity"));
        }
        Ok(())
    }
    fn names(folder: &Handle) -> Outcome<Vec<Vec<u16>>> {
        let (mut found, mut buffer) = (Vec::new(), vec![0u64; 8192]);
        let mut class = FILE_ID_BOTH_DIRECTORY_RESTART_INFO;
        loop {
            if unsafe { GetFileInformationByHandleEx(folder.0, class, buffer.as_mut_ptr().cast(), (buffer.len() * 8) as u32) } == 0 {
                return if unsafe { GetLastError() } == ERROR_NO_MORE_FILES { Ok(found) } else { Err(failed("Listing a protected folder")) };
            }
            class = FILE_ID_BOTH_DIRECTORY_INFO;
            let mut at: *const u8 = buffer.as_ptr().cast();
            loop {
                // FILE_ID_BOTH_DIR_INFO: NextEntryOffset at 0, FileNameLength at 60, FileName at 104.
                let (next, length) = unsafe { (at.cast::<u32>().read(), at.add(60).cast::<u32>().read() as usize / 2) };
                let name = unsafe { std::slice::from_raw_parts(at.add(104).cast::<u16>(), length) };
                if name != [46] && name != [46, 46] {
                    found.push(name.to_vec());
                }
                if next == 0 {
                    break;
                }
                at = unsafe { at.add(next as usize) };
            }
        }
    }

    /// The thing of this name in an open folder. No other path leads to it, so a folder on the way that is swapped for
    /// a link meanwhile cannot send the stamp elsewhere. None: gone, or held by a program that shares it with nobody.
    fn open_in(folder: &Handle, name: &[u16], access: u32, strict: bool) -> Outcome<Option<Handle>> {
        let bytes = (name.len() * 2) as u16;
        let name = NtName { length: bytes, room: bytes, text: name.as_ptr() };
        let object = NtObject { size: size_of::<NtObject>() as u32, folder: folder.0, name: &name, attributes: 0, security: null(), quality: null() };
        let (mut file, mut status) = (null_mut(), [0usize; 2]);
        let code = unsafe {
            NtCreateFile(&mut file, access | SYNCHRONIZE, &object, &mut status, null(), 0, SHARE_ALL, 1, NT_OPEN_AS_IS, null(), 0)
        } as u32;
        match code {
            0 => Ok(Some(Handle(file))),
            // OBJECT_NAME_NOT_FOUND, DELETE_PENDING
            0xC000_0034 | 0xC000_0056 => Ok(None),
            // SHARING_VIOLATION, ACCESS_DENIED: a case folder may hold what the Agent itself made hard to open. That one
            // thing stays as it is; the app's own files (`links`) must all take the stamp.
            0xC000_0043 | 0xC000_0022 if !strict => Ok(None),
            _ => Err(format!("Opening a protected file failed (0x{code:08X})")),
        }
    }

    /// Whether the thing already carries a stamp: only stamps have conditional entries here.
    fn ours(file: &Handle) -> Outcome<bool> {
        let (mut buffer, mut size) = (vec![0u64; 512], 0);
        if unsafe { GetKernelObjectSecurity(file.0, DACL_SECURITY_INFORMATION, buffer.as_mut_ptr().cast(), 4096, &mut size) } == 0 {
            return if unsafe { GetLastError() } == ERROR_INSUFFICIENT_BUFFER { Ok(false) } else { Err(failed("GetKernelObjectSecurity")) };
        }
        // SECURITY_DESCRIPTOR_RELATIVE: the list's offset at 16. ACL: the count at 4, entries from 8 (type 0, size 2).
        let bytes = unsafe { std::slice::from_raw_parts(buffer.as_ptr().cast::<u8>(), size as usize) };
        let word = |at: usize| bytes.get(at..at + 2).map_or(0, |two| u16::from_le_bytes([two[0], two[1]]) as usize);
        let list = word(16) | word(18) << 16;
        let mut at = list + 8;
        for _ in 0..if list == 0 { 0 } else { word(list + 4) } {
            if bytes.get(at) == Some(&ACCESS_ALLOWED_CALLBACK) {
                return Ok(true);
            }
            at += word(at + 2).max(4);
        }
        Ok(false)
    }
    /// FAT and exFAT keep no access lists; a stamp there would only look like one.
    fn keeps_lists(file: &Handle) -> Outcome<bool> {
        let mut flags = 0;
        if unsafe { GetVolumeInformationByHandleW(file.0, null_mut(), 0, null_mut(), null_mut(), &mut flags, null_mut(), 0) } == 0 {
            return Err(failed("GetVolumeInformationByHandle"));
        }
        Ok(flags & FILE_PERSISTENT_ACLS != 0)
    }

    /// The folder first, so what is made in it meanwhile inherits, then everything in it. A link is left as it is:
    /// its target is not part of the folder. A file with another name elsewhere is that place's, unless `links`.
    fn stamp_tree(root: &Path, stamp: &Stamp) -> Outcome<(u64, u64)> {
        let first = open(root, READ_CONTROL | WRITE_DAC | FILE_READ_ATTRIBUTES)?;
        let info = facts(&first)?;
        if info.attributes & ATTRIBUTE_REPARSE_POINT != 0 {
            return Err("a protected place is a link".into());
        }
        if !keeps_lists(&first)? {
            return Err("this disk keeps no access lists".into());
        }
        if info.attributes & ATTRIBUTE_DIRECTORY == 0 {
            set(&first, &stamp.lone_file, true)?;
            return Ok((1, 0));
        }
        drop(first);
        let first = open(root, READ_CONTROL | WRITE_DAC | FILE_READ_ATTRIBUTES | FILE_LIST_DIRECTORY)?;
        if facts(&first)?.attributes & ATTRIBUTE_REPARSE_POINT != 0 {
            return Err("a protected place is a link".into());
        }
        set(&first, &stamp.root, true)?;
        // Some network disks accept a list and drop its conditions.
        if !ours(&first)? {
            return Err("this disk keeps no access lists".into());
        }
        let mut inside: Vec<Vec<u16>> = names(&first)?;
        inside.retain(|name| !stamp.skip.contains(&String::from_utf16_lossy(name).to_lowercase().encode_utf16().collect::<Vec<u16>>()));
        // Folders still to do, each with the names left in it. Not a recursion: an Agent may nest folders very deep.
        let (mut count, mut open_folders) = ((1, 0), vec![(first, inside)]);
        while let Some((folder, left)) = open_folders.last_mut() {
            let Some(name) = left.pop() else {
                open_folders.pop();
                continue;
            };
            match stamp_one(folder, &name, stamp)? {
                None => count.1 += 1,
                Some(deeper) => {
                    count.0 += 1;
                    open_folders.extend(deeper);
                }
            }
        }
        Ok(count)
    }
    /// None: left as it is. A folder comes back open, with the names in it.
    #[allow(clippy::type_complexity)]
    fn stamp_one(folder: &Handle, name: &[u16], stamp: &Stamp) -> Outcome<Option<Option<(Handle, Vec<Vec<u16>>)>>> {
        let Some(item) = open_in(folder, name, READ_CONTROL | WRITE_DAC | FILE_READ_ATTRIBUTES, stamp.linked)? else { return Ok(None) };
        let info = facts(&item)?;
        let inside = info.attributes & ATTRIBUTE_DIRECTORY != 0;
        if info.attributes & ATTRIBUTE_REPARSE_POINT != 0 || !inside && info.links > 1 && !stamp.linked && !ours(&item)? {
            return Ok(None);
        }
        set(&item, if inside { &stamp.folder } else { &stamp.file }, false)?;
        if !inside {
            return Ok(Some(None));
        }
        // The same folder, opened again to list it; still the folder, not a link put in its place.
        let Some(again) = open_in(folder, name, FILE_READ_ATTRIBUTES | FILE_LIST_DIRECTORY, stamp.linked)? else { return Ok(Some(None)) };
        if facts(&again)?.attributes & ATTRIBUTE_REPARSE_POINT != 0 {
            return Ok(Some(None));
        }
        let found = names(&again)?;
        Ok(Some(Some((again, found))))
    }

    pub fn stamp() -> Outcome<i32> {
        let user = {
            let facts = token_facts(&own_token()?, TOKEN_USER)?;
            sid_text(unsafe { (*facts.as_ptr().cast::<SidAndAttributes>()).sid })?
        };
        let mut plan = String::new();
        std::io::stdin().read_to_string(&mut plan).map_err(|error| error.to_string())?;
        for line in plan.lines().filter(|line| !line.is_empty()) {
            let (wanted, path) = line.split_once('\t').ok_or("a plan line is: policy, tab, path")?;
            let (done, skipped) = stamp_tree(Path::new(path), &policy(wanted, &user)?)?;
            println!("{done}\t{skipped}");
        }
        Ok(0)
    }
}

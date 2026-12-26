# Keeping the Agent out of the app's data

The Agent panel runs upstream's Harness with upstream's permissions: with 完全权限 its commands may write wherever the user may. This page is about the one limit FundsTrace adds. In every permission mode, Windows itself refuses the Agent, its commands and whatever they start when they reach for the app's own data.

| Place | The Agent of a case |
| --- | --- |
| Its own case folder (`userData\agent-workbench\cases-v2\<case>`) | reads and writes, as upstream allows |
| The user's other places: Documents, Desktop, other disks, network drives, the temporary folder | as upstream allows |
| Databases, originals, knowledge libraries (`userData\data-v2`), settings, other cases' folders | no reading, listing, writing, renaming, deleting |
| The data service's temporary files and opened copies of originals (`userData\t`) | the same |
| The shared speech files | reads only |

By its exact name a protected file is still seen to exist, with its size and time. Without that, a script that was refused reads "no such file" and the model reports a deletion that never happened.

The current case is still read through the tools the app provides, which ask the data service. Permission modes are unchanged. What the Agent asks about before it goes online or changes files is a separate rule: [Asking before anything leaves a case](agent-asks-first.md).

## How

`agent-guard.exe` (`desktop/agent-guard`, Rust, no crates) does two things; `desktop/harness/workbench/data-guard.mjs` decides which folder is whose.

- **It stamps the folders.** Every sign-in to Windows carries the group "This Organization" (or "Other Organization"). A stamped file opens to the user only while that group is enabled in the program asking. The owner's usual right to rewrite the list is taken away too.
- **It starts the Hosts without the group.** The Host gets a copy of the user's token in which the group is deny-only and rights such as backup and debugging are gone. What it starts in the ordinary ways gets the same token, and Windows has no call to enable a deny-only group again.

Windows checks this on the file itself. Another shell, a script, a background process, a link or junction, a short name, other letter case, `\\?\` paths, `icacls` and `takeown` all meet the same refusal.

Cases are kept apart in the same way with a few more groups that depend on how the user signed in. Each open case's Host lacks a different half of them, and its folder asks for exactly the others. An ordinary sign-in allows six cases open at once, some allow three; one more is refused rather than sharing. A closed case's folder opens to no Host. A program that a closed case left running keeps that case's slot from being used again until it ends.

The 浏览器/终端 Host lacks all of these groups. The settings Host is not confined: it runs no Agent and no command, and it lists the archived conversations of all cases.

The app stamps its data at every start, before any Host. That covers older data folders, files moved in from elsewhere, and a start that was cut short. A failure never closes the data to the app or the user; it only means that the Agent panel stays off and says 案件数据未能设置访问保护. That is also what happens on a disk without access lists (FAT32, exFAT, some network drives) and when `agent-guard.exe` is missing.

A case folder can hold things of another account, such as files a program wrote as administrator, whose access list the user may not change. The Agent, being the same user, could still open them. The app copies such a file into a new one, which takes the case folder's access and then the old one's place in one step. For such a folder it makes a new one, moves the content over piece by piece and gives it the old name; the content is then protected in the same way. Content, names and a file's date of change stay; the owner and the date of creation change. A replacement that is cut off loses nothing: what has moved stands under `.fundstrace-moving-` and the folder's name, and the next start goes on from there.

A folder whose content the user may only read cannot be replaced: Windows gives nobody but an administrator a way to protect such content, and an Agent could read it. The app sets it apart: it moves the folder, unchanged, out of the workspace into a new one directly in its case, `<case>\K3J9X2QM.!7T\0`. The name is random (52 bits) and made so that Windows adds no short name that could be guessed. No Agent of another case can list that case's folder, so none learns the name, and without it there is no path to the content. No Agent starts for the case itself while anything is set apart. Its panel names the thing where it now is and says to move it out of the case folder, which the user can do without an administrator. That path is shown only there and never written to a log. The other cases and the app start as usual, also after a restart.

If a thing cannot be moved either, is held by another program, or lies outside the cases, no Agent starts at all, and the panel names it. A file that this user cannot open at all is left as it is: the Agent cannot open it either.

Private temporary folders of the data service take the access of the folder they are made in (`inherit_folder_access` in `desktop_backend.py`), since newer Pythons would otherwise give them a list that lets the Agent in.

Explorer and other programs of the user keep full access: opening, copying, moving and deleting work, a copy carries no stamp, and an administrator can open the folder on another computer. Uninstalling is unchanged. Should a sign-in ever lack both groups, an administrator restores ordinary access with `takeown /f <folder> /r` and `icacls <folder> /reset /t`.

Imported originals are also marked read-only (`app/originals.py`), and their registered SHA-256 is checked whenever they are read. A change made in any way is reported as a changed original and not used.

## What the model and the user are told

`desktop/harness/workbench/file-results.mjs` looks at the files a call names, and at the places the user's request names, before and after each call. The result the model reads then ends with lines of the program's own:

- the app's own data was named: access is not allowed, the command did not change it, and "no such file" in the output is not a fact. Originals stay as they are, also with administrator rights, and a copy can be edited instead. The Harness's file tools are refused with the same words before they run;
- a file was to be deleted or moved and still stands where it was, or a file outside the case folder was made, changed or removed;
- the request names a place to write to, nothing there has changed, and a file went into the case folder instead.

If the answer still reports the opposite, the same fact stands under the answer after 程序核对. An answer that already says so gets no such line.

Only what is certain is said. A place counts as not written to when a file of this question went into the case folder and nothing in the named place has changed since the question began. Where the wording leaves open what is meant, there is no line. So some false answers stay without one: a path that a script puts together from pieces, or a claim in unusual words.

## What it cannot stop

Everything on the computer that runs as the same user, but was not started by the Host, has the user's whole sign-in. A program determined to get out can ask Windows to act for it that way:

- a scheduled task, or a command handed to Explorer;
- this computer's own network share (`\\localhost\C$`). The Host's tools refuse a call that names it (`share-guard.mjs`); a command can still use it;
- the user's other running programs, the app's own among them: code written for it can start a process as the child of one, use its sign-in or read its memory;
- the app's program files and the unpacked Harness (`LocalAppData\FundsTrace\r`), which the user may write: a change there runs with the whole sign-in at a later start;
- a program the user allows to run as administrator.

A thing set apart keeps its list, so two more ways lead to it: opening files by their number on the disk, which needs a program that tries numbers, and watching a whole folder tree for changes at the moment the thing is set apart or moved.

An ordinary request to rename, overwrite or read a file meets the refusal; these ways take a deliberate detour. Closing them needs a second Windows account or a service, and so an installer with administrator rights, or a data folder that its own user cannot open in Explorer either. Neither is part of 0.2.1.

Also open: files that the Agent of one case leaves in the user's temporary folder, a copy the user saves elsewhere, and the app folder's own name once the app has ended (a renamed folder makes the next start look empty; nothing is lost, the old name brings it back). macOS and development runs have no guard.

## Checks

- `desktop/agent-guard/tests/attack.mjs` tries every way above, as an administrator and as a standard user, and checks that the app and the user can still work.
- `desktop/harness/tests/guarded-host.mjs` starts the real Harness behind the guard.
- `.github/workflows/agent-guard.yml` runs both on Windows, and the background review inside a stamped folder.
- `desktop/harness/tests/file-results.mjs` lets a model report success after a refusal, in the real Harness.
- `desktop/tests/agent-file-results.test.cjs`, `desktop/tests/data-guard.test.cjs`, `desktop/tests/profile-sync.test.cjs`, `tests/test_originals.py`.

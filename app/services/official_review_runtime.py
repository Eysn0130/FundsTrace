"""The reviewed Harness files a background review may load.

The product ships one Harness version. A background review reads a subset of
that same reviewed installation: the packages its profile loads, byte for byte
as the installation's own inventory lists them. `stage` copies that subset out
of an installation and `verify` accepts a directory only when it holds exactly
that subset: no other file, no link, no package nested below a review package.

The package list is what a review run was observed to load, plus the packages
whose manifests lead the Harness from its command-line package to those (its
plug-in loader follows that chain). To derive it again for another Harness
version, trace the files Node loads during the contract tests against a whole
installation, map them to package roots, add the manifest chain from
`@deepseek-ai/dsh`, and let the contract tests confirm the subset alone suffices.

Knowledge base questions start the Harness from the same subset with a proxy
environment that blocks egress. The Harness then also loads `undici`, which no
review does. Run tests/test_knowledge_agent.py against the installation as well.
"""
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path, PurePosixPath
import platform
import shutil
import stat
import sys

from .desktop_model_trial import ProviderError


VERSION = "0.2.3-alpha.4"
UPSTREAM = "da0d9842537f4ce472691d53ad9467eaa5a0b0a8"
CLI = "node_modules/@deepseek-ai/dsh/lib/bin.js"
INVENTORY = "manifest.json"
PROFILE = "fundstrace-review"
# Inventory and Node digests of the reviewed installation, as in
# desktop/harness/runtime/reviewed.json. A test keeps the two files equal.
RECEIPTS = {
    "darwin-arm64": ("0ace20e18ba75ec1e8e652dd0d73353f04aba4a541b6d41eac82d0c2bd78cc63",
                     "ba7073582822078d8c90bca3facacc46690bc5366fab4b815aeef9148cd6e854"),
    "win32-x64": ("e09caae970d12c337f10757421b8cb4b8946652867b05b1fd4bcacae9b4d0b9e",
                  "86fc4785327db5f5c7558dc6156c543b433c313e813a222e088086222ab4afa6"),
}
PROFILE_FILES = {
    "package.json": "547727d08919678c2b42adec0e3d7a591d0243797a90b6085a636e9ca252c10a",
    "cordis.patch.yml": "5b8c35bcf982b24f80ce01749eb996fe2865ee8f5fb7d4cf5fd9eb23a2662426",
}
# FundsTrace's own files beside the profile folder. They run inside the Windows
# review container, outside the Harness packages: the way out to the gate and the
# path answer the container token is refused.
SUPPORT_FILES = {
    "relay.mjs": "76cb6505043f6ef899fe7c5f77f45b3d22e2e9cf35b18d3afef81e777696bbe6",
    "realpath.mjs": "3dbbae2fb8f60ccdd18a0bc16b608fde7c2a8206d6c3d0d6f606f7c39d4dd0cb",
}
# Every package a review run loads, and the packages whose manifests lead the
# Harness from its command-line package to those. `undici` is for knowledge base questions.
PACKAGES = (
    "@deepseek-ai/cordis", "@deepseek-ai/cordis-plugin-group", "@deepseek-ai/cordis-plugin-loader",
    "@deepseek-ai/cordis-plugin-timer", "@deepseek-ai/cosmokit", "@deepseek-ai/dsh", "@deepseek-ai/dsh-agent",
    "@deepseek-ai/dsh-agent-default-model", "@deepseek-ai/dsh-agent-instructions", "@deepseek-ai/dsh-agent-loop",
    "@deepseek-ai/dsh-agent-tool-presentation", "@deepseek-ai/dsh-app-boot", "@deepseek-ai/dsh-atomic-write",
    "@deepseek-ai/dsh-attachment", "@deepseek-ai/dsh-base", "@deepseek-ai/dsh-brand", "@deepseek-ai/dsh-cmdline",
    "@deepseek-ai/dsh-command-compact", "@deepseek-ai/dsh-compaction-basic",
    "@deepseek-ai/dsh-compaction-image-offload", "@deepseek-ai/dsh-credentials", "@deepseek-ai/dsh-error",
    "@deepseek-ai/dsh-goal", "@deepseek-ai/dsh-headless", "@deepseek-ai/dsh-home-paths",
    "@deepseek-ai/dsh-http-proxy", "@deepseek-ai/dsh-jobs-local", "@deepseek-ai/dsh-launch-environment",
    "@deepseek-ai/dsh-llm", "@deepseek-ai/dsh-llm-pi-ai", "@deepseek-ai/dsh-mcp-client",
    "@deepseek-ai/dsh-native-command", "@deepseek-ai/dsh-official-bundles", "@deepseek-ai/dsh-output-retention",
    "@deepseek-ai/dsh-schedule", "@deepseek-ai/dsh-scope", "@deepseek-ai/dsh-session",
    "@deepseek-ai/dsh-session-data", "@deepseek-ai/dsh-session-data-persisted",
    "@deepseek-ai/dsh-session-format-catalog", "@deepseek-ai/dsh-session-persistence",
    "@deepseek-ai/dsh-session-persistence-jsonl", "@deepseek-ai/dsh-session-projection",
    "@deepseek-ai/dsh-session-query", "@deepseek-ai/dsh-session-store", "@deepseek-ai/dsh-session-title",
    "@deepseek-ai/dsh-subprocess", "@deepseek-ai/dsh-system-prompt", "@deepseek-ai/dsh-timeline",
    "@deepseek-ai/dsh-timeout", "@deepseek-ai/dsh-tool-registry-native", "@deepseek-ai/dsh-tools",
    "@deepseek-ai/dsh-typert-protocol", "@deepseek-ai/dsh-user-approval", "@deepseek-ai/dsh-util-crypto",
    "@deepseek-ai/dsh-util-values", "@deepseek-ai/schemastery", "@earendil-works/pi-ai",
    "@earendil-works/pi-telemetry", "@modelcontextprotocol/client", "@modelcontextprotocol/core", "commander",
    "cross-spawn", "eventsource", "eventsource-parser", "isexe", "node-addon-native-custom-loader",
    "node-addon-require-builtin", "openai", "partial-json", "path-key", "pkce-challenge", "resolve.exports", "semver",
    "shebang-command", "shebang-regex", "undici", "which", "zod",
)
NATIVE_PACKAGES = {
    "darwin-arm64": ("node-addon-require-builtin-darwin-arm64",),
    "win32-x64": ("node-addon-require-builtin-win32-x64-msvc",),
}


def target():
    machine = {"arm64": "arm64", "aarch64": "arm64", "AMD64": "x64", "x86_64": "x64"}.get(platform.machine())
    return f"{sys.platform}-{machine}"


def _digest(path):
    with path.open("rb") as material:
        return file_digest(material, "sha256").hexdigest()


def _review_files(inventory, name):
    """The inventory's files of the review packages. A package nested below one of them is refused."""
    roots = [f"node_modules/{package}" for package in (*PACKAGES, *NATIVE_PACKAGES[name])]
    files = {}
    for root in roots:
        if root not in inventory["packages"]:
            raise ProviderError("official review installation invalid")
        prefix = root + "/"
        for path, digest in inventory["files"].items():
            if path.startswith(prefix):
                if ("/" + path[len(prefix):]).find("/node_modules/") >= 0:
                    raise ProviderError("official review installation invalid")
                files[path] = digest
    return files


def _is_link(entry):
    """Symbolic links, and on Windows junctions and every other reparse point."""
    return stat.S_ISLNK(entry.st_mode) or bool(
        getattr(entry, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _inventory(root, name):
    receipt = RECEIPTS.get(name)
    path = root / INVENTORY
    try:
        raw = path.read_bytes()
    except OSError:
        raise ProviderError("official review installation invalid") from None
    if receipt is None or sha256(raw).hexdigest() != receipt[0]:
        raise ProviderError("unsupported official review release")
    inventory = json.loads(raw)
    if inventory.get("target") != name or inventory.get("upstream") != UPSTREAM or inventory.get("cli") != CLI:
        raise ProviderError("unsupported official review release")
    return inventory


def verify(root, node, profile):
    """Return the entry point once `root` is exactly the review subset and Node and the profile match.

    Every file the inventory lists for the review packages must be there with its
    digest, and nothing else may be: a file outside that list, a link anywhere in
    the tree or a directory that holds none of the listed files is refused. Inside
    the Windows review container a path stands for itself, so a link would mislead it.
    """
    name = target()
    root, node, profile = (Path(item).absolute() for item in (root, node, profile))
    inventory = _inventory(root, name)
    expected = _review_files(inventory, name)
    try:
        if _is_link(os.lstat(root)) or _is_link(os.lstat(node)) or _digest(node) != RECEIPTS[name][1]:
            raise ProviderError("official review installation invalid")
        seen = 0
        for base, folders, files in os.walk(root):
            relative = Path(base).relative_to(root).as_posix()
            for entry in (*folders, *files):
                if _is_link(os.lstat(os.path.join(base, entry))):
                    raise ProviderError("official review installation invalid")
            for file in files:
                path = file if relative == "." else f"{relative}/{file}"
                if path == INVENTORY:
                    continue
                digest = expected.get(path)
                if digest is None or not stat.S_ISREG(os.lstat(Path(base) / file).st_mode) \
                        or _digest(Path(base) / file) != digest:
                    raise ProviderError("official review installation invalid")
                seen += 1
            if not files and not folders:
                raise ProviderError("official review installation invalid")
        if seen != len(expected):
            raise ProviderError("official review installation invalid")
        verify_profile(profile)
    except OSError:
        raise ProviderError("official review installation invalid") from None
    return root.joinpath(*PurePosixPath(CLI).parts)


def verify_profile(profile):
    """The registered profile files carry their digests. Only these are copied into a review.

    On Windows the two support files beside the profile folder are checked as well."""
    profile = Path(profile)
    checks = [(profile, PROFILE_FILES)]
    if target().startswith("win32"):
        checks.append((profile.parent, SUPPORT_FILES))
    try:
        for folder, files in checks:
            for file, digest in files.items():
                if _is_link(os.lstat(folder / file)) or _digest(folder / file) != digest:
                    raise ProviderError("official review installation invalid")
    except OSError:
        raise ProviderError("official review installation invalid") from None


def stage(installation, output, name):
    """Copy the review subset of a reviewed installation into a new directory.

    The build runs this for the target it packages. The subset keeps the
    installation's inventory, so `verify` checks both with the same receipt.
    """
    installation, output = Path(installation).absolute(), Path(output).absolute()
    inventory = _inventory(installation, name)
    files = _review_files(inventory, name)
    output.mkdir(parents=True)
    shutil.copyfile(installation / INVENTORY, output / INVENTORY)
    for path, digest in files.items():
        source = installation.joinpath(*PurePosixPath(path).parts)
        copied = output.joinpath(*PurePosixPath(path).parts)
        if _is_link(os.lstat(source)):
            raise ProviderError("official review installation invalid")
        copied.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, copied)
        if _digest(copied) != digest:
            raise ProviderError("official review installation invalid")
    return len(files)


# The packaged review tree: one tar with `files/` (the subset above, its inventory included),
# `profile/` and the support files at its root. The backend unpacks it below the user's
# FundsTrace folder into `v-<archive_id>` and checks it in full before it is used.
ARCHIVE_FOLDER_PREFIX = "v-"
MAX_PATH = 259


def archive_id(name):
    """Eight hex digits naming the review tree of this release, derived from the receipts alone.

    Every file of the tree is pinned by them: the subset by the inventory digest, the
    profile and the support files by their own digests. A new release gives a new folder.
    """
    manifest = {"inventory": RECEIPTS[name][0], "packages": sorted((*PACKAGES, *NATIVE_PACKAGES[name])),
                "profile": PROFILE_FILES, "support": SUPPORT_FILES}
    return sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:8]


def deepest_entry(archive):
    """The longest member name of the archive, in characters (a separator counts one either way)."""
    import tarfile
    try:
        with tarfile.open(archive, "r:") as tar:
            return max(len(member.name) for member in tar.getmembers())
    except (tarfile.TarError, ValueError):
        # An empty or damaged archive, or none at all.
        raise ProviderError("official review installation invalid") from None


def unpack(archive, folder, cancelled=lambda: False):
    """Unpack the review archive into the new folder `folder`. Regular files and folders only.

    `folder` may carry the Windows long-path prefix; it is used for these file operations
    only. Returns False when `cancelled()` turned true between two members.
    """
    import tarfile
    if not hasattr(tarfile, "data_filter"):
        raise ProviderError("official review installation invalid")
    os.makedirs(folder)
    try:
        with tarfile.open(archive, "r:") as tar:
            for member in tar:
                if cancelled():
                    return False
                if not (member.isfile() or member.isdir()):
                    raise ProviderError("official review installation invalid")
                # The data filter also refuses a member that would land outside the folder.
                tar.extract(member, folder, filter="data")
    except tarfile.TarError:
        raise ProviderError("official review installation invalid") from None
    return True


if __name__ == "__main__":
    installation, output, name = sys.argv[1:]
    print(stage(installation, output, name))

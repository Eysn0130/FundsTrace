"""The reviewed Harness files a background review may load.

The product ships one Harness version. A background review reads a subset of
that same reviewed installation: the packages its profile loads, byte for byte
as the installation's own inventory lists them, and nothing else.
"""
from hashlib import file_digest, sha256
import json
from pathlib import Path, PurePosixPath
import platform
import shutil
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
    "win32-x64": ("2d4cbc329caf10f6850271ba73f1e93b1a7e2e6af42bcba08d1df8a116957330",
                  "86fc4785327db5f5c7558dc6156c543b433c313e813a222e088086222ab4afa6"),
}
PROFILE_FILES = {
    "package.json": "547727d08919678c2b42adec0e3d7a591d0243797a90b6085a636e9ca252c10a",
    "cordis.patch.yml": "dfd0b6379546a26f90a26e899fbd62411d3b4e466ea84ff5c2baed404b87824f",
}
# FundsTrace's own files beside the profile. They run inside the Windows review
# container, outside the Harness packages: the way out to the gate and the path answer.
SUPPORT_FILES = {
    "relay.mjs": "f0219c19d90a1b62ccf11bc86e4add61e3408f1dd427342280e512d5beb5593a",
    "realpath.mjs": "3dbbae2fb8f60ccdd18a0bc16b608fde7c2a8206d6c3d0d6f606f7c39d4dd0cb",
}
# Every package a review run loads, and the packages whose manifests lead the
# Harness from its command-line package to those.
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
    "shebang-command", "shebang-regex", "which", "zod",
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
    """The inventory's files of the review packages, without packages nested below them."""
    roots = [f"node_modules/{package}" for package in (*PACKAGES, *NATIVE_PACKAGES[name])]
    files = {}
    for root in roots:
        if root not in inventory["packages"]:
            raise ProviderError("official review installation invalid")
        prefix = root + "/"
        for path, digest in inventory["files"].items():
            if path.startswith(prefix) and "/node_modules/" not in path[len(prefix):]:
                files[path] = digest
    return files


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
    """Return the entry point once the review files, Node and the profile match their receipts.

    On Windows the two support files beside the profile folder are checked as well.
    `root` is either the whole reviewed installation or the review subset made by `stage`;
    only the review packages' files are read. Links are refused: inside the Windows
    review container a path stands for itself.
    """
    name = target()
    root, node, profile = (Path(item).absolute() for item in (root, node, profile))
    inventory = _inventory(root, name)
    try:
        if node.is_symlink() or _digest(node) != RECEIPTS[name][1]:
            raise ProviderError("official review installation invalid")
        for path, digest in _review_files(inventory, name).items():
            file = root.joinpath(*PurePosixPath(path).parts)
            if file.is_symlink() or _digest(file) != digest:
                raise ProviderError("official review installation invalid")
        for folder, files in ((profile, PROFILE_FILES), (profile.parent, SUPPORT_FILES if name.startswith("win32") else {})):
            for file, digest in files.items():
                if (folder / file).is_symlink() or _digest(folder / file) != digest:
                    raise ProviderError("official review installation invalid")
    except OSError:
        raise ProviderError("official review installation invalid") from None
    return root.joinpath(*PurePosixPath(CLI).parts)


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
        if source.is_symlink():
            raise ProviderError("official review installation invalid")
        copied.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, copied)
        if _digest(copied) != digest:
            raise ProviderError("official review installation invalid")
    return len(files)


if __name__ == "__main__":
    installation, output, name = sys.argv[1:]
    print(stage(installation, output, name))

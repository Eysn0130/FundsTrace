"""Open an independent, checked Tolaria for a disposable, one-way Markdown vault."""
from pathlib import Path
import shutil
import subprocess
import sys
import secrets

sys.path.insert(0, str(Path(__file__).resolve().parent))
from runtime import ROOT, verify, clean_env, check_target, read, write
from sources import LOCK

APP = ROOT / "desktop-reference" / "tolaria.exe"


def open_snapshot(vault):
    check_target()
    verify(APP, LOCK["tolaria"]["applicationSha256"])
    if vault.resolve() != vault or vault.parent.name != "exports" or vault.parents[2] != ROOT:
        raise ValueError("Expected an exported experiment")
    work = ROOT / "desktop-reference" / "vaults" / ("Wiki-" + secrets.token_hex(4))
    work.mkdir(parents=True)
    manifest = read(vault / "manifest.json")
    files = manifest["pages"]
    definitions = manifest.get("types", {})
    if files.keys() & definitions.keys():
        raise ValueError("Type and content names overlap")
    for name, checksum in {**files, **definitions}.items():
        if name != Path(name).name or Path(name).suffix != ".md":
            raise ValueError("Only the checked Markdown pages may be opened")
        source = vault / name
        if source.resolve() != source:
            raise ValueError("Unexpected link")
        verify(source, checksum)
        dest = work / name
        shutil.copyfile(source, dest)
        verify(dest, checksum)
    home = ROOT / "desktop-reference" / "isolated" / work.name
    env = clean_env(home)
    namespace = "com.tolaria.app.dev"
    config = home / "config" / namespace
    config.mkdir(parents=True)
    write(config / "settings.json", {
        "telemetry_consent": False, "crash_reporting_enabled": False,
        "analytics_enabled": False, "automatic_update_checks_enabled": False,
        "ai_features_enabled": False, "git_enabled": False, "autogit_enabled": False,
        "theme_mode": "light", "ui_language": "zh-CN", "sidebar_type_pluralization_enabled": False,
    })
    env.update(TOLARIA_APP_CONFIG_NAMESPACE=namespace, XDG_CONFIG_HOME=str(config.parent),
               WEBVIEW2_USER_DATA_FOLDER=str(home / "WebView2"), DO_NOT_TRACK="1",
               HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1")
    subprocess.Popen([str(APP), "--tolaria-vault-instance", str(work)], env=env, cwd=APP.parent,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return len(files)


if __name__ == "__main__":
    import re
    if len(sys.argv) != 2 or not re.fullmatch("wiki-v[0-9]+-[a-f0-9]{8}", sys.argv[1]):
        raise ValueError("Choose an existing test export")
    print("Checked Markdown files:", open_snapshot(ROOT / "test2" / "exports" / sys.argv[1]))

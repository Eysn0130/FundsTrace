"""Read a finished build's in-app update reports with the rules the release applies, while the build can still say so."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.candidate_recheck import verify_update_user  # noqa: E402


def main(root):
    root = Path(root)
    candidate = json.loads((root / "windows-candidate.json").read_text(encoding="utf-8-sig"))
    icons = json.loads((root / "native-icon-resources.json").read_text(encoding="utf-8-sig"))
    installer, = [item for item in candidate["files"] if item["path"].endswith("-windows-x64-unsigned.exe")]
    folder = root / "update-user"
    bound = json.loads((folder / "compatibility.json").read_text(encoding="utf-8-sig"))["lifecycle"]
    identity = {key: value for key, value in bound.items() if key != "accountRole"}
    verify_update_user(folder, candidate["upgradeBaseline"], installer["sha256"], installer["bytes"],
                       identity=identity, application_icon=icons["application"])
    print("The in-app update evidence is complete.")


if __name__ == "__main__":
    main(sys.argv[1])

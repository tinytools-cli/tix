"""Every command and option of the CLI is mentioned in docs/COMMANDS.md (where that file is shipped)."""
import sys
from helpers import ROOT, load, make_sandbox

doc = ROOT / "docs" / "COMMANDS.md"
if not doc.exists():
    print("skipped: no docs/COMMANDS.md in this copy")
    sys.exit()
text = doc.read_text()
cli = load(make_sandbox(), "cli")
missing = []


def walk(command, path):
    if f"tix {path}".strip() not in text:
        missing.append(f"tix {path}")
    for sub in getattr(command, "commands", {}).values():
        walk(sub, f"{path} {sub.name}".strip())
    missing.extend(f"tix {path} {o}" for p in command.params for o in p.opts if o.startswith("--") and o not in text)


walk(cli.cli, "")
assert not missing, "not in docs/COMMANDS.md: " + ", ".join(missing)
print("ok: docs/COMMANDS.md mentions every command and option")

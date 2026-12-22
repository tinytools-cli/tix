"""TI-128: the update check tries the network at most once a day, also when offline, and can be off."""
import os
from helpers import load, make_sandbox

sb = make_sandbox()
cli = load(sb, "cli")
os.environ.pop("TIX_NO_UPDATE_CHECK", None)
calls = []


def offline(*a, **k):
    calls.append(a)
    raise OSError("offline")


cli.pkg_version = lambda name: "0.1.0"
cli.urllib.request.urlopen = offline
assert cli.UPDATE_CACHE.is_relative_to(sb)
for _ in range(3):
    assert cli._check_for_update() is None
assert len(calls) == 1, f"{len(calls)} network attempts for 3 commands while offline"

cli.UPDATE_CACHE.unlink()
os.environ["TIX_NO_UPDATE_CHECK"] = "1"
assert cli._check_for_update() is None and len(calls) == 1 and not cli.UPDATE_CACHE.exists()
print("ok: one update-check attempt a day, none when switched off")

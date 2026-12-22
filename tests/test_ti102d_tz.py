import sqlite3
from helpers import load, make_sandbox, run, seed

sb = make_sandbox()
k = seed(sb)
run(sb, "note", "add", k, "tz note", "--author", "bob", "--created-at", "2026-07-01T12:00:00")  # stored as UTC
db = sqlite3.connect(sb / "tix.db")
assert db.execute("select created_at from notes where text='tz note'").fetchone()[0] == "2026-07-01T12:00:00+00:00"  # storage stays UTC

def notes(env=None):
    return run(sb, "note", "list", k, env=env)[1]

default = {"America/New_York": "[2026-07-01T08:00:00-04:00]", "UTC": "[2026-07-01T12:00:00+00:00]"}[load(sb, "cli").DEFAULT_DISPLAY_TZ]
assert default in notes()
assert "[2026-07-01T14:00:00+02:00]" in notes({"TIX_TZ": "Europe/Madrid"})       # TIX_TZ
assert "[2026-07-01T12:00:00+00:00]" in notes({"TIX_TZ": "UTC"})                 # raw
assert "[2026-07-01T14:00:00+02:00]" in notes({"TZ": "Europe/Madrid"})           # TZ honoured
assert "[2026-07-01T14:00:00+02:00]" in notes({"TIX_TZ": "Europe/Madrid", "TZ": "Asia/Tokyo"})  # TIX_TZ wins
assert default in notes({"TIX_TZ": "Not/AZone"})           # bad name -> default
# show / activity convert too; stored value unchanged
assert default in run(sb, "activity", "--project", "TT")[1]
shown = run(sb, "show", k, env={"TIX_TZ": "UTC"})[1]
assert "created_at: " in shown and "+00:00" in shown
ts = [l for l in run(sb, "show", k, env={"TIX_TZ": "America/New_York"})[1].splitlines() if l.startswith("created_at:")][0]
assert ts.endswith(("-04:00", "-05:00")), ts
print("ti102d ok")

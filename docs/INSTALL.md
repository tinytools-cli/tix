# Installing tix

Requires Python 3.10+ and [pipx](https://pipx.pypa.io/). Pin a release tag so installs are repeatable:

```
pipx install git+https://github.com/tinytools-cli/tix@v0.10.0
tix init
tix doctor
```

- `tix init` creates the database (`~/.tix/tix.db`, or the path in `$TIX_DB_PATH`) and registers a
  first project (`General`, key `GEN`, unless you pass `--project NAME --key KEY`). It is safe to
  run again: a second run changes nothing and says so.
- `tix doctor` prints one `OK` / `FAIL` line per check (database opens, schema present, version,
  `tix` on `PATH`) and exits 1 if any check fails. It never writes to the database.
- `tix --version` prints the installed version.

Next, see [AGENT_SETUP.md](AGENT_SETUP.md) to wire up the people or agents who will use it.

## Optional: the web dashboard as a service

`tix-web` serves a dashboard on `127.0.0.1:8791` (override with `TIX_WEB_PORT`). To keep it running
as a systemd user service, copy [`examples/tix-web.service`](../examples/tix-web.service) to
`~/.config/systemd/user/tix-web.service`, replace the UPPERCASE placeholders (the `tix-web`
command path, the database file, the port), then:

```
systemctl --user daemon-reload
systemctl --user enable --now tix-web.service
```

Run `loginctl enable-linger $USER` if it should keep running after you log out.

### Opening it under another name

The dashboard has no login, so it answers only to `localhost`, `127.0.0.1` and `[::1]`, and refuses changes
sent by other sites' pages. An SSH tunnel to `localhost` works as it is. If you put it behind a reverse proxy,
a VPN name or your own domain, list the names in `TIX_WEB_HOSTS` where the server starts, then restart it:

```
TIX_WEB_HOSTS=tix.example.com,box.example.net:8791 tix-web
```

Write the name as it stands in the browser's address bar, with the port if one shows there. For the systemd
service, add a line `Environment=TIX_WEB_HOSTS=...`. A name that isn't listed gets a 403 that says so.
Anyone who can reach that address can read and change every ticket: keep it on a private network, or put a
login in front.

## Upgrading

```
pipx install --force git+https://github.com/tinytools-cli/tix@vX.Y.Z
tix doctor
```

If the new version has to change the database, it first copies it to `tix.db.pre-migration-<date>-<id>` in
the same folder. If that copy can't be made (disk full, no permission), tix stops and changes nothing.

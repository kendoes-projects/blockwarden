# Contributing

Thanks for helping. Bug reports, fixes, new server types and new themes are all welcome.

## Run it locally

You need Python 3.11+. No Docker or Minecraft server is required: `tools/dev.sh` runs the web app
against sample files with a stand-in helper.

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -r portal/requirements.txt -r portal/requirements-dev.txt
mkdir -p dev-data/data && echo "enable-rcon=true" > dev-data/data/server.properties
(cd portal && CONFIG_DIR=../dev-data/config python -m app.cli adduser dev)
bash tools/dev.sh
```

Open http://127.0.0.1:8899. `dev.sh` runs the hub (`app.hub`) with a stand-in helper, so the
sample server shows as running and "creating" a server only goes as far as the downloads (which
need internet). The server reloads when you save a Python file; refresh the page after
changing CSS or JavaScript. Put a few mod jars in `dev-data/data/mods/` and some log lines in
`dev-data/data/logs/latest.log` to see more of the panel. `dev-data/` is ignored by git.

## Checks

```sh
ruff check .
pytest
for f in portal/static/js/*.js; do node --check "$f"; done
shellcheck -S warning install/*/*.sh tools/*.sh
```

CI runs the same on every pull request. To check the layout in every theme and screen size:

```sh
pip install playwright && playwright install chromium
python tools/screenshots.py http://127.0.0.1:8899 dev <password> /tmp/shots
```

It saves a screenshot per page, theme and size and lists any page that scrolls sideways or throws
a script error.

## Layout of the code

```
portal/app/            the web app (FastAPI)
  hub.py               the front process: sign-in, the server list, passing requests on
  workers.py           runs one copy of the panel (main.py) per server
  provision/           creating servers: versions, Java, installers, modpacks, uploads
  main.py              one server's panel
  routes/              one module per area of the panel
  servertype.py        everything that differs between Forge, Fabric, Paper and the rest
  config.py            every setting, read from the environment
portal/static/         the front end: plain HTML, CSS and JavaScript, no build step
  css/base.css         layout and components; css/themes/ holds the three themes
  css/deco.css         the full decorations, driven by --d-* values each theme sets
  img/deco/            the hand-drawn pixel art the decorations use
  js/core.js           shared helpers, routing and theme switching
helper/helper.py       the helper (standard library only, on purpose)
install/               Docker Compose, Unraid, Linux (systemd) and Windows installs
docs/                  user documentation
```

## Guidelines

- **Keep the helper small.** It is the only part with real power. New features belong in the web
  app; a change to the helper needs a clear reason and a test.
- **Support every server type.** If a feature behaves differently on Paper and Forge, put the
  difference in `servertype.py` and test both.
- **Write for players, not engineers.** Messages in the panel should say what happened and what to
  do, in plain words.
- **Themes are tokens.** A theme file sets colours, textures and a few decorations. If a theme needs
  a layout change, the layout is probably wrong for everyone.
- Add a test for each bug you fix where you can.

## Adding a theme

Copy `portal/static/css/themes/end.css`, change the `[data-look="end"]` selector and the values, link
it in `index.html`, add it to `LOOKS` and `LOOK_NAMES` in `js/core.js`, and add a card for it under
Settings → Theme in `index.html` (with a `.look-swatch` style in `base.css`). For full decorations,
add a `:root[data-deco="full"][data-look="…"]` block to `css/deco.css` that sets the `--d-*` values.

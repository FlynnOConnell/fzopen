"""Config loading for fzopen.

Config lives at $XDG_CONFIG_HOME/fzopen/config.toml (default ~/.config/fzopen).
On first run a commented default file is written there. Edit it to add search
dirs and openers.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_CONFIG = """\
# fzopen configuration — https://github.com/FlynnOConnell/fzopen
#
# Search: which files show up in the picker.
root = "."                 # base dir for relative paths; --dir overrides it
dirs = []                  # subdirs of root to search; empty = all of root
extensions = ["md"]        # file extensions to include; empty [] = every file
exclude = [".git", ".obsidian", ".venv", "node_modules", "__pycache__"]
hidden = false             # include dotfiles and dotdirs
include_dirs = false       # also list folders (shown with a trailing /) so you
                           # can open a whole folder in your editor, not just files

# Browse mode: instead of one flat list of every file, start at the top level
# and walk folders one level at a time. ctrl-l steps into the highlighted
# folder, ctrl-h steps back up, ctrl-f loads the whole tree for a global fuzzy
# find (ctrl-j/ctrl-k still move the cursor). Enter and the opener keys open
# whatever is highlighted, file or folder. It also remembers the folder you last
# opened from (per search root) and reopens there next time.
browse = false

# Preview pane shown in fzf. Set to "" to disable. {} is the highlighted path.
# Folders (with include_dirs) show their listing; files show their first lines.
preview = "if [ -d {} ]; then ls -la -- {}; else head -n 400 -- {}; fi"

# Press this key in the picker to pop a menu of every opener below, so you can
# switch apps without memorizing each key. Set to "" to disable the menu.
# (tab is reserved for completing the query to the highlighted item.)
menu_key = "ctrl-t"

# In the picker, this key creates a NEW note named by whatever you've typed and
# opens it. Tab still completes an existing folder first, e.g. type "not", Tab
# -> "notes/", then "idea" and press this key to make notes/idea.md (the default
# extension is added when you don't type one). Set "" to disable.
new_note_key = "ctrl-n"

# Openers: one per program. The first with key "enter" is the default action.
#   key       fzf keypress that triggers it (enter, ctrl-o, alt-c, ...)
#   name      shown in the fzf header
#   cmd       command to run; placeholders below are substituted, then the
#             command is run WITHOUT a shell (no quoting needed)
#   terminal  true = replace this terminal with the program (editors, TUIs)
#             false/omitted = launch detached in the background (GUI apps)
#
# Placeholders: {file} path as listed · {abs} absolute path
#               {url} url-encoded absolute path · {dir} containing dir
#               {name} basename

[[openers]]
key = "enter"
name = "nvim"
cmd = "nvim {file}"
terminal = true

[[openers]]
key = "ctrl-o"
name = "vscode"
cmd = "code {abs}"

# Example GUI-launch opener. A GUI app like Obsidian just opens the app (the
# obsidian:// URL scheme only works for files inside an already-registered
# vault). Uncomment and pick a free key to use it.
# [[openers]]
# key = "ctrl-b"
# name = "obsidian"
# cmd = "obsidian"   # or, for a flatpak install: flatpak run md.obsidian.Obsidian

# Scratch note: one note at the root you jot into and keep appending to. Open it
# with `fzopen --scratch` — bind that to a global shortcut, e.g. AwesomeWM:
#   awful.key({ modkey, "Shift" }, "n", function() awful.spawn('kitty fzopen --scratch') end)
# The default cmd drops you on a fresh last line, ready to type. file = ""
# disables it. Placeholders are the same as openers.
[scratch]
file = "scratch.md"                 # relative to root
cmd = 'nvim -c "normal Go" {abs}'   # append at a new last line, in insert mode
terminal = true
"""


@dataclass
class Opener:
    key: str
    name: str
    cmd: str
    terminal: bool = False


@dataclass
class Scratch:
    file: str
    cmd: str = 'nvim -c "normal Go" {abs}'
    terminal: bool = True


@dataclass
class Config:
    root: str = "."
    dirs: list[str] = field(default_factory=list)
    extensions: list[str] = field(default_factory=lambda: ["md"])
    exclude: list[str] = field(
        default_factory=lambda: [".git", ".obsidian", ".venv", "node_modules", "__pycache__"]
    )
    hidden: bool = False
    include_dirs: bool = False
    browse: bool = False
    preview: str = "if [ -d {} ]; then ls -la -- {}; else head -n 400 -- {}; fi"
    menu_key: str = "ctrl-t"
    new_note_key: str = "ctrl-n"
    openers: list[Opener] = field(default_factory=list)
    scratch: Scratch | None = None


def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return Path(base) / "fzopen" / "config.toml"


def ensure_config(path: Path) -> None:
    """Write the default config on first run."""
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(DEFAULT_CONFIG)


def load_config(path: Path | None = None) -> Config:
    path = path or config_path()
    ensure_config(path)
    with path.open("rb") as fh:
        raw = tomllib.load(fh)

    openers = [
        Opener(
            key=o["key"],
            name=o.get("name", o["key"]),
            cmd=o["cmd"],
            terminal=bool(o.get("terminal", False)),
        )
        for o in raw.get("openers", [])
    ]

    raw_scratch = raw.get("scratch")
    scratch = None
    if isinstance(raw_scratch, dict) and raw_scratch.get("file"):
        scratch = Scratch(
            file=raw_scratch["file"],
            cmd=raw_scratch.get("cmd", Scratch("").cmd),
            terminal=bool(raw_scratch.get("terminal", True)),
        )

    cfg = Config(
        root=raw.get("root", "."),
        dirs=list(raw.get("dirs", [])),
        extensions=[e.lstrip(".") for e in raw.get("extensions", ["md"])],
        exclude=list(raw.get("exclude", Config().exclude)),
        hidden=bool(raw.get("hidden", False)),
        include_dirs=bool(raw.get("include_dirs", False)),
        browse=bool(raw.get("browse", False)),
        preview=raw.get("preview", "if [ -d {} ]; then ls -la -- {}; else head -n 400 -- {}; fi"),
        menu_key=raw.get("menu_key", "ctrl-t"),
        new_note_key=raw.get("new_note_key", "ctrl-n"),
        openers=openers,
        scratch=scratch,
    )
    return cfg

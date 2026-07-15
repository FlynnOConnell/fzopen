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

# Preview pane shown in fzf. Set to "" to disable. {} is the highlighted path.
preview = "head -n 400 -- {}"

# Press this key in the picker to pop a menu of every opener below, so you can
# switch apps without memorizing each key. Set to "" to disable the menu.
menu_key = "tab"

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
name = "obsidian"
cmd = "xdg-open obsidian://open?path={url}"

[[openers]]
key = "ctrl-e"
name = "vscode"
cmd = "code {abs}"
"""


@dataclass
class Opener:
    key: str
    name: str
    cmd: str
    terminal: bool = False


@dataclass
class Config:
    root: str = "."
    dirs: list[str] = field(default_factory=list)
    extensions: list[str] = field(default_factory=lambda: ["md"])
    exclude: list[str] = field(
        default_factory=lambda: [".git", ".obsidian", ".venv", "node_modules", "__pycache__"]
    )
    hidden: bool = False
    preview: str = "head -n 400 -- {}"
    menu_key: str = "tab"
    openers: list[Opener] = field(default_factory=list)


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

    cfg = Config(
        root=raw.get("root", "."),
        dirs=list(raw.get("dirs", [])),
        extensions=[e.lstrip(".") for e in raw.get("extensions", ["md"])],
        exclude=list(raw.get("exclude", Config().exclude)),
        hidden=bool(raw.get("hidden", False)),
        preview=raw.get("preview", "head -n 400 -- {}"),
        menu_key=raw.get("menu_key", "tab"),
        openers=openers,
    )
    return cfg

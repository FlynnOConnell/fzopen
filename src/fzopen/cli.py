"""fzopen command line: walk files, pick one with fzf, open it."""

from __future__ import annotations

import argparse
import os
import shlex
import shutil
import subprocess
import sys
import urllib.parse
from pathlib import Path

from fzopen import __version__
from fzopen.config import Config, Opener, config_path, load_config


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def resolve_search(cfg: Config, cli_dirs: list[str] | None) -> tuple[Path, list[Path]]:
    """Return (base, search_paths). base is what display paths are relative to."""
    if cli_dirs:
        paths = [Path(d).expanduser().resolve() for d in cli_dirs]
        base = paths[0] if len(paths) == 1 else Path.cwd()
        return base, paths

    base = Path(cfg.root).expanduser().resolve()
    if cfg.dirs:
        paths = [(base / d).resolve() for d in cfg.dirs]
    else:
        paths = [base]
    return base, paths


def walk_files(base: Path, search_paths: list[Path], cfg: Config) -> list[str]:
    """Collect matching files as display paths (relative to base when possible)."""
    exts = {e.lower() for e in cfg.extensions}
    exclude = set(cfg.exclude)
    out: list[str] = []
    seen: set[Path] = set()

    for root in search_paths:
        if not root.exists():
            eprint(f"fzopen: search path does not exist: {root}")
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            # prune excluded and (unless hidden) dot directories in place
            dirnames[:] = [
                d
                for d in dirnames
                if d not in exclude and (cfg.hidden or not d.startswith("."))
            ]
            for fn in filenames:
                if not cfg.hidden and fn.startswith("."):
                    continue
                if exts and fn.rsplit(".", 1)[-1].lower() not in exts:
                    continue
                p = Path(dirpath) / fn
                if p in seen:
                    continue
                seen.add(p)
                try:
                    display = str(p.relative_to(base))
                except ValueError:
                    display = str(p)
                out.append(display)

    out.sort(key=str.lower)
    return out


def run_fzf(items: list[str], cfg: Config, base: Path) -> tuple[str, str] | None:
    """Show fzf; return (key, selection) or None if cancelled."""
    keys = [o.key for o in cfg.openers if o.key != "enter"]
    header_parts = [f"{o.key}: {o.name}" for o in cfg.openers]
    if cfg.menu_key:
        keys.append(cfg.menu_key)
        header_parts.append(f"{cfg.menu_key}: apps")
    header = "   ".join(header_parts)

    cmd = [
        "fzf",
        "--prompt", "open> ",
        "--height", "100%",
        "--layout", "reverse",
        "--border",
        "--header", header,
    ]
    if keys:
        cmd += ["--expect", ",".join(keys)]
    if cfg.preview:
        cmd += ["--preview", cfg.preview, "--preview-window", "right,60%,wrap"]

    proc = subprocess.run(
        cmd,
        input="\n".join(items),
        text=True,
        stdout=subprocess.PIPE,
        cwd=base,  # so preview {} and relative paths resolve
    )
    # 0 = selected, 1 = no match, 130 = interrupted (Esc/Ctrl-C)
    if proc.returncode not in (0,):
        return None

    lines = proc.stdout.splitlines()
    if not lines:
        return None
    if keys:
        key = lines[0] or "enter"  # empty first line means Enter was pressed
        selection = lines[1] if len(lines) > 1 else ""
    else:
        key, selection = "enter", lines[0]
    if not selection:
        return None
    return key, selection


def pick_opener(cfg: Config, base: Path) -> Opener | None:
    """Second-stage menu: choose which app to open the file in."""
    labels = [o.name for o in cfg.openers]
    proc = subprocess.run(
        [
            "fzf",
            "--prompt", "open in> ",
            "--height", "100%",
            "--layout", "reverse",
            "--border",
            "--header", "choose an app",
        ],
        input="\n".join(labels),
        text=True,
        stdout=subprocess.PIPE,
        cwd=base,
    )
    if proc.returncode != 0:
        return None
    choice = proc.stdout.strip()
    if not choice:
        return None
    return next((o for o in cfg.openers if o.name == choice), None)


def build_args(opener: Opener, base: Path, display: str) -> list[str]:
    """Substitute placeholders and split into an argv list (no shell)."""
    abs_path = (base / display).resolve()
    fields = {
        "file": display,
        "abs": str(abs_path),
        "url": urllib.parse.quote(str(abs_path), safe="/"),
        "dir": str(abs_path.parent),
        "name": abs_path.name,
    }
    argv: list[str] = []
    for token in shlex.split(opener.cmd):
        argv.append(token.format(**fields))
    return argv


def dispatch(opener: Opener, argv: list[str]) -> int:
    if not shutil.which(argv[0]):
        eprint(f"fzopen: opener '{opener.name}' not found: {argv[0]}")
        return 127
    if opener.terminal:
        # Replace this process so the program takes over the terminal.
        os.execvp(argv[0], argv)
    # GUI app: detach and return so the terminal can close.
    subprocess.Popen(
        argv, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="fzopen",
        description="Fuzzy-find files with fzf and open the selection in a program you pick.",
    )
    p.add_argument("-d", "--dir", action="append", metavar="DIR",
                   help="search this directory (repeatable); overrides config root/dirs")
    p.add_argument("-e", "--ext", action="append", metavar="EXT",
                   help="only this extension (repeatable); overrides config")
    p.add_argument("-c", "--config", metavar="PATH", help="use this config file")
    p.add_argument("--edit-config", action="store_true", help="open the config in $EDITOR and exit")
    p.add_argument("--print-config", action="store_true", help="print the config path and exit")
    p.add_argument("-V", "--version", action="version", version=f"fzopen {__version__}")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    cfg_path = Path(args.config).expanduser() if args.config else config_path()

    if args.print_config:
        from fzopen.config import ensure_config
        ensure_config(cfg_path)
        print(cfg_path)
        return 0
    if args.edit_config:
        from fzopen.config import ensure_config
        ensure_config(cfg_path)
        editor = os.environ.get("EDITOR", "vi")
        os.execvp(editor, [editor, str(cfg_path)])

    if not shutil.which("fzf"):
        eprint("fzopen: fzf is not installed or not on PATH.")
        return 127

    cfg = load_config(cfg_path)
    if args.ext:
        cfg.extensions = [e.lstrip(".") for e in args.ext]
    if not cfg.openers:
        eprint(f"fzopen: no openers configured. Edit {cfg_path}")
        return 2

    base, search_paths = resolve_search(cfg, args.dir)
    items = walk_files(base, search_paths, cfg)
    if not items:
        eprint(f"fzopen: no matching files under {', '.join(map(str, search_paths))}")
        return 1

    picked = run_fzf(items, cfg, base)
    if picked is None:
        return 0
    key, selection = picked

    if cfg.menu_key and key == cfg.menu_key:
        opener = pick_opener(cfg, base)
        if opener is None:
            return 0  # menu cancelled
    else:
        opener = next((o for o in cfg.openers if o.key == key), None)
        if opener is None:
            eprint(f"fzopen: no opener bound to key '{key}'")
            return 2

    argv_out = build_args(opener, base, selection)
    return dispatch(opener, argv_out)

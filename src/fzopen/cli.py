"""fzopen command line: walk files, pick one with fzf, open it."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
from pathlib import Path, PurePosixPath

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
    """Collect matching files (and, if enabled, folders) as display paths.

    Paths are relative to base when possible. Folders are marked with a
    trailing "/" so they read as folders and sort just above their contents.
    """
    exts = {e.lower() for e in cfg.extensions}
    exclude = set(cfg.exclude)
    out: list[str] = []
    seen: set[Path] = set()

    def add(p: Path, is_dir: bool) -> None:
        if p in seen:
            return
        seen.add(p)
        try:
            display = str(p.relative_to(base))
        except ValueError:
            display = str(p)
        out.append(display + "/" if is_dir else display)

    for root in search_paths:
        if not root.exists():
            eprint(f"fzopen: search path does not exist: {root}")
            continue
        if cfg.include_dirs and root != base:
            add(root, is_dir=True)  # the search root itself is openable
        for dirpath, dirnames, filenames in os.walk(root):
            # prune excluded and (unless hidden) dot directories in place
            dirnames[:] = [
                d
                for d in dirnames
                if d not in exclude and (cfg.hidden or not d.startswith("."))
            ]
            if cfg.include_dirs:
                for d in dirnames:
                    add(Path(dirpath) / d, is_dir=True)
            for fn in filenames:
                if not cfg.hidden and fn.startswith("."):
                    continue
                if exts and fn.rsplit(".", 1)[-1].lower() not in exts:
                    continue
                add(Path(dirpath) / fn, is_dir=False)

    out.sort(key=str.lower)
    return out


def list_dir(base: Path, reldir: str, cfg: Config) -> list[str]:
    """List one directory level (base/reldir): folders first, then files.

    Entries are display paths relative to base; folders carry a trailing "/".
    Honors the same hidden/exclude/extension filters as the flat walk.
    """
    d = base if not reldir else base / reldir
    try:
        entries = sorted(os.scandir(d), key=lambda e: e.name.lower())
    except OSError:
        return []
    exts = {e.lower() for e in cfg.extensions}
    exclude = set(cfg.exclude)
    dirs: list[str] = []
    files: list[str] = []
    for e in entries:
        name = e.name
        if not cfg.hidden and name.startswith("."):
            continue
        rel = f"{reldir}/{name}" if reldir else name
        try:
            is_dir = e.is_dir()
        except OSError:
            continue
        if is_dir:
            if name not in exclude:
                dirs.append(rel + "/")
        elif exts and name.rsplit(".", 1)[-1].lower() not in exts:
            continue
        else:
            files.append(rel)
    return dirs + files


def _parent_rel(rel: str) -> str:
    """Parent of a display path, staying within base ("" means base)."""
    if not rel:
        return ""
    parent = PurePosixPath(rel).parent
    return "" if str(parent) == "." else str(parent)


def _rm(path: Path) -> None:
    """Delete a file, ignoring if it is already gone."""
    try:
        path.unlink()
    except OSError:
        pass


def nav_target(mode: str, entry: str) -> str:
    """Resolve the directory to list next given the highlighted entry.

    "in"  drill into a folder (or stay put when a file is highlighted);
    "up"  list the parent of the level the entry belongs to.
    Entry paths never contain "..", so the result stays within base.
    """
    e = entry.rstrip("/")
    if mode == "in":
        return e if entry.endswith("/") else _parent_rel(e)
    if mode == "up":
        return _parent_rel(_parent_rel(e))
    return ""


def state_path() -> Path:
    """Where browse mode remembers the last folder per search root."""
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return Path(base) / "fzopen" / "lastdir.json"


def load_last_dir(base: Path) -> str:
    """Remembered browse subdir (relative to base), or "" if none or stale."""
    try:
        data = json.loads(state_path().read_text())
    except (OSError, ValueError):
        return ""
    reldir = data.get(str(base), "") if isinstance(data, dict) else ""
    return reldir if reldir and (base / reldir).is_dir() else ""


def save_last_dir(base: Path, reldir: str) -> None:
    """Record the folder browsed to under base; best-effort, never fatal."""
    p = state_path()
    try:
        data = json.loads(p.read_text())
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    data[str(base)] = reldir
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data))
    except OSError:
        pass


def expect_keys(cfg: Config) -> list[str]:
    """Keys fzf should report back (openers + apps menu)."""
    keys = [o.key for o in cfg.openers if o.key != "enter"]
    if cfg.menu_key:
        keys.append(cfg.menu_key)
    return keys


def hint_parts(cfg: Config) -> list[str]:
    """Minimal header hints: how to open/create (no nav keys)."""
    parts = [f"{o.key}: {o.name}" for o in cfg.openers]
    if cfg.new_note_key:
        parts.append(f"{cfg.new_note_key}: new")
    return parts


def newnote_bind(cfg: Config) -> list[str]:
    """fzf bind: create a note named by the current query ({q}) and open it.

    `become` replaces fzf so the editor inherits the terminal. It overrides
    fzf's default ctrl-n:down. FZOPEN_BASE/FZOPEN_CFG in the env tell the child
    where the notes root is.
    """
    if not cfg.new_note_key:
        return []
    cmd = f"{shlex.quote(sys.executable)} -m fzopen --new-note"
    return ["--bind", f"{cfg.new_note_key}:become({cmd} {{q}})"]


def run_browser(
    cfg: Config, base: Path, cfg_path: Path, ext_override: list[str] | None
) -> tuple[str, str] | None:
    """Drill-down browser: one folder level at a time, ctrl-l/ctrl-h to navigate."""
    start = load_last_dir(base)  # resume where we left off, if still valid
    items = list_dir(base, start, cfg)
    if not items and start:
        items = list_dir(base, "", cfg)  # remembered folder is now empty/gone
    if not items:
        eprint(f"fzopen: nothing to browse under {base}")
        return None

    keys = expect_keys(cfg)
    header = "   ".join(hint_parts(cfg))  # minimal: opener hints only

    # fzf reloads the list by calling back into this module. "in"/"up" show one
    # level; "find" loads the whole tree; "toggle" flips find on/off via a marker.
    self_cmd = f"{shlex.quote(sys.executable)} -m fzopen --browse-ls"
    reload_in = f"reload({self_cmd} in --entry {{}})+clear-query+first"
    reload_up = f"reload({self_cmd} up --entry {{}})+clear-query+first"

    cmd = [
        "fzf",
        "--prompt", "open> ",
        "--height", "100%",
        "--layout", "reverse",
        "--border",
        "--header", header,
        "--bind", f"ctrl-l:{reload_in}",
        "--bind", f"ctrl-h:{reload_up}",
        # ctrl-f asks the helper (which owns the marker) what to reload.
        "--bind", "ctrl-f:transform:$FZOPEN_SELF toggle --entry {}",
        "--bind", "tab:replace-query",  # complete the query to the highlighted item
    ]
    cmd += newnote_bind(cfg)
    if keys:
        cmd += ["--expect", ",".join(keys)]
    if cfg.preview:
        cmd += ["--preview", cfg.preview, "--preview-window", "right,60%,wrap"]

    env = os.environ.copy()
    env["FZOPEN_BASE"] = str(base)
    env["FZOPEN_CFG"] = str(cfg_path)
    env["FZOPEN_SELF"] = self_cmd
    if ext_override:
        env["FZOPEN_EXTS"] = ",".join(ext_override)

    markdir = tempfile.mkdtemp(prefix="fzopen-")
    env["FZOPEN_MARK"] = str(Path(markdir) / "find")  # absent = level, present = find
    try:
        proc = subprocess.run(
            cmd,
            input="\n".join(items),
            text=True,
            stdout=subprocess.PIPE,
            cwd=base,  # so preview {} and relative paths resolve
            env=env,
        )
    finally:
        shutil.rmtree(markdir, ignore_errors=True)
    if proc.returncode not in (0,):
        return None
    lines = proc.stdout.splitlines()
    if not lines:
        return None
    if keys:
        key = lines[0] or "enter"
        selection = lines[1] if len(lines) > 1 else ""
    else:
        key, selection = "enter", lines[0]
    if not selection:
        return None
    return key, selection


def run_fzf(
    items: list[str], cfg: Config, base: Path, cfg_path: Path
) -> tuple[str, str] | None:
    """Show fzf; return (key, selection) or None if cancelled."""
    keys = expect_keys(cfg)
    header = "   ".join(hint_parts(cfg))  # minimal: opener hints only

    cmd = [
        "fzf",
        "--prompt", "open> ",
        "--height", "100%",
        "--layout", "reverse",
        "--border",
        "--header", header,
        "--bind", "tab:replace-query",  # complete the query to the highlighted item
    ]
    cmd += newnote_bind(cfg)
    if keys:
        cmd += ["--expect", ",".join(keys)]
    if cfg.preview:
        cmd += ["--preview", cfg.preview, "--preview-window", "right,60%,wrap"]

    env = os.environ.copy()
    env["FZOPEN_BASE"] = str(base)
    env["FZOPEN_CFG"] = str(cfg_path)

    proc = subprocess.run(
        cmd,
        input="\n".join(items),
        text=True,
        stdout=subprocess.PIPE,
        cwd=base,  # so preview {} and relative paths resolve
        env=env,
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


def dispatch(opener: Opener, argv: list[str], base: Path) -> int:
    if not shutil.which(argv[0]):
        eprint(f"fzopen: opener '{opener.name}' not found: {argv[0]}")
        return 127
    if opener.terminal:
        # Run from the search root so relative {file} paths resolve, then
        # replace this process so the program takes over the terminal.
        os.chdir(base)
        os.execvp(argv[0], argv)
    # GUI app: detach (from the search root) and return so the terminal can close.
    subprocess.Popen(
        argv,
        cwd=base,
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return 0


def open_scratch(cfg: Config, base: Path) -> int:
    """Open (creating if needed) the scratch note at the notes root."""
    sc = cfg.scratch
    if sc is None:
        eprint("fzopen: no scratch note configured; add a [scratch] section.")
        return 2
    path = base / sc.file
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(exist_ok=True)
    except OSError as exc:
        eprint(f"fzopen: cannot create scratch note {path}: {exc}")
        return 1
    opener = Opener(key="scratch", name="scratch", cmd=sc.cmd, terminal=sc.terminal)
    return dispatch(opener, build_args(opener, base, sc.file), base)


def new_note(cfg: Config, base: Path, name: str) -> int:
    """Create a note at the typed name (relative to root) and open it."""
    rel = name.strip().lstrip("/")
    if not rel or rel.endswith("/"):
        eprint("fzopen: new note needs a name, e.g. notes/idea")
        return 2
    if "." not in PurePosixPath(rel).name and cfg.extensions:
        rel = f"{rel}.{cfg.extensions[0]}"  # default extension when none typed
    path = base / rel
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(exist_ok=True)
    except OSError as exc:
        eprint(f"fzopen: cannot create {path}: {exc}")
        return 1
    opener = next((o for o in cfg.openers if o.key == "enter"), None)
    if opener is None:
        eprint("fzopen: no default (enter) opener to open the new note")
        return 2
    return dispatch(opener, build_args(opener, base, rel), base)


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
    p.add_argument("--scratch", action="store_true",
                   help="open (creating if needed) the scratch note at the notes root and exit")
    p.add_argument("--new-note", metavar="NAME",
                   help="create a note NAME (relative to the notes root) and open it, then exit")
    p.add_argument("--edit-config", action="store_true", help="open the config in $EDITOR and exit")
    p.add_argument("--print-config", action="store_true", help="print the config path and exit")
    p.add_argument("-V", "--version", action="version", version=f"fzopen {__version__}")
    # Hidden: used by the browser's fzf reload to print one directory level.
    p.add_argument("--browse-ls", metavar="MODE", help=argparse.SUPPRESS)
    p.add_argument("--entry", default="", help=argparse.SUPPRESS)
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    cfg_path = Path(args.config).expanduser() if args.config else config_path()

    if args.browse_ls:
        # Reload callback from the browser's fzf. "toggle" flips find mode and
        # prints an fzf action; the others print one list of items.
        mark_env = os.environ.get("FZOPEN_MARK")
        mark = Path(mark_env) if mark_env else None

        if args.browse_ls == "toggle":
            self_cmd = os.environ.get("FZOPEN_SELF", "")
            if mark and mark.exists():  # in find mode -> drop back to a level
                _rm(mark)
                here = _parent_rel(args.entry.rstrip("/")) or "."
                print(f"reload({self_cmd} at --entry {shlex.quote(here)})"
                      "+clear-query+first")
            else:  # enter find mode -> whole tree
                if mark:
                    try:
                        mark.touch()
                    except OSError:
                        pass
                print(f"reload({self_cmd} find)+first")
            return 0

        base = Path(os.environ.get("FZOPEN_BASE", ".")).expanduser()
        cfg_env = os.environ.get("FZOPEN_CFG")
        cfg = load_config(Path(cfg_env) if cfg_env else cfg_path)
        exts_env = os.environ.get("FZOPEN_EXTS")
        if exts_env:
            cfg.extensions = [e for e in exts_env.split(",") if e]
        if args.browse_ls == "find":
            cfg.include_dirs = True  # let a query match nested folders too
            lines = walk_files(base, [base], cfg)
        elif args.browse_ls == "at":
            lines = list_dir(base, "" if args.entry in ("", ".") else args.entry, cfg)
        else:  # in / up: navigating levels means we're no longer in find mode
            if mark:
                _rm(mark)
            lines = list_dir(base, nav_target(args.browse_ls, args.entry), cfg)
        for line in lines:
            print(line)
        return 0

    if args.scratch or args.new_note is not None:
        # These can be invoked directly or from the picker (via become); when
        # from the picker, FZOPEN_BASE/FZOPEN_CFG carry the resolved context.
        env_cfg = os.environ.get("FZOPEN_CFG")
        cfg = load_config(Path(env_cfg) if env_cfg else cfg_path)
        env_base = os.environ.get("FZOPEN_BASE")
        if env_base:
            base = Path(env_base)
        else:
            if args.ext:
                cfg.extensions = [e.lstrip(".") for e in args.ext]
            base, _ = resolve_search(cfg, args.dir)
        if args.scratch:
            return open_scratch(cfg, base)
        return new_note(cfg, base, args.new_note)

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

    if cfg.browse:
        picked = run_browser(cfg, base, cfg_path, args.ext)
    else:
        items = walk_files(base, search_paths, cfg)
        if not items:
            eprint(f"fzopen: no matching files under {', '.join(map(str, search_paths))}")
            return 1
        picked = run_fzf(items, cfg, base, cfg_path)

    if picked is None:
        return 0
    key, selection = picked

    if cfg.browse:
        # Remember the folder we opened from so next launch starts there.
        save_last_dir(base, _parent_rel(selection.rstrip("/")))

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
    return dispatch(opener, argv_out, base)

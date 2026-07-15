# fzopen

Fuzzy-find files with [fzf](https://github.com/junegunn/fzf) and open the
selection in a program you pick by keypress. General-purpose: point it at any
directory, filter by extension, and bind as many "open in X" actions as you
like — all from one small TOML config.

## Install

```sh
uv tool install .            # from a clone
uv tool install git+https://github.com/FlynnOConnell/fzopen   # from GitHub
```

Requires `fzf` on your PATH. Everything else is standard-library Python.

## Use

```sh
fzopen                       # search using your config
fzopen --dir ~/notes         # search a specific directory
fzopen --dir ~/code --ext py --ext rs
fzopen --edit-config         # open the config in $EDITOR
fzopen --print-config        # show the config path
```

Inside the picker: type to filter, `enter` opens with your default program,
and each configured key (e.g. `ctrl-o`, `ctrl-e`) opens the same file in a
different program. The header lists the bindings.

### Switching apps

Don't want to memorize a key per app? Press **`tab`** (the `menu_key`) on a
file to pop a second menu listing every configured opener — pick one and it
opens. Direct keys still work; the menu is just a catch-all. Set
`menu_key = ""` to disable it.

## Config

Lives at `~/.config/fzopen/config.toml` (created on first run).

```toml
root = "."                 # base dir; --dir overrides
dirs = []                  # subdirs of root to search; empty = all of root
extensions = ["md"]        # empty [] = every file
exclude = [".git", ".venv", "node_modules"]
hidden = false
preview = "head -n 400 -- {}"
menu_key = "tab"           # key to pop the app menu; "" disables it

[[openers]]
key = "enter"              # the default action
name = "nvim"
cmd = "nvim {file}"
terminal = true            # replace the terminal with the program

[[openers]]
key = "ctrl-o"
name = "obsidian"
cmd = "xdg-open obsidian://open?path={url}"

[[openers]]
key = "ctrl-e"
name = "vscode"
cmd = "code {abs}"
```

### Openers

Add a program by adding an `[[openers]]` block:

- **`key`** — the fzf keypress (`enter`, `ctrl-o`, `alt-c`, `f2`, …).
- **`name`** — label shown in the header.
- **`cmd`** — the command. Placeholders are substituted, then the command runs
  **without a shell** (so paths with spaces need no quoting):

  | placeholder | value                          |
  |-------------|--------------------------------|
  | `{file}`    | path as listed in the picker   |
  | `{abs}`     | absolute path                  |
  | `{url}`     | url-encoded absolute path      |
  | `{dir}`     | containing directory           |
  | `{name}`    | basename                       |

- **`terminal`** — `true` replaces the terminal with the program (editors,
  TUIs like nvim); omit/`false` launches a GUI app detached and returns.

## awesomewm keybinding

```lua
awful.key({ modkey }, "grave", function()
    awful.spawn.with_shell("$HOME/.local/kitty.app/bin/kitty --class fzopen -e fzopen --dir $HOME/repos/arctic-lake")
end, { description = "note fuzzy finder", group = "launcher" }),
```

Float the window with a rule on `class = "fzopen"`.

## License

MIT

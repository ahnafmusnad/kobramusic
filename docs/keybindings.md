# Key bindings

Defaults are Vim-flavoured. Everything is rebindable in
`~/.config/kobramusic/keymap.toml`; press `?` in the app for the live list.

## Playback

| Keys | Action |
| --- | --- |
| `Space`, `p` | Play / pause |
| `Enter` | Play selection |
| `Ctrl+S` | Stop |
| `n`, `>` | Next track |
| `b`, `<` | Previous track (restarts if past 3 s) |
| `→`, `l` | Seek forward 5 s |
| `←`, `h` | Seek backward 5 s |
| `Shift+→`, `L` | Seek forward 30 s |
| `Shift+←`, `H` | Seek backward 30 s |
| `0` | Jump to start |
| `+`, `=` / `-` | Volume up / down |
| `m` | Mute |
| `r` | Cycle repeat (off → all → one) |
| `s` | Toggle shuffle |
| `]` / `[` | Speed up / down |
| `\` | Reset speed |
| `Ctrl+B` | Bookmark current position |
| `Ctrl+E` | Stop after current track |

## Navigation

| Keys | Action |
| --- | --- |
| `Tab` / `Shift+Tab` | Next / previous panel |
| `1` … `6` | Home, Library, Playlists, Queue, Downloads, Statistics |
| `,` | Settings |
| `Esc` | Back to Home |
| `↑`/`k`, `↓`/`j` | Move cursor |
| `Home`/`gg`, `End`/`G` | Top / bottom |
| `PgUp`/`Ctrl+U`, `PgDn`/`Ctrl+D` | Page up / down |

## Selection actions

| Keys | Action |
| --- | --- |
| `a` / `A` | Enqueue last / next |
| `Delete`, `x` | Remove from queue |
| `Ctrl+↑`/`K`, `Ctrl+↓`/`J` | Move up / down in queue |
| `f` | Toggle favourite |
| `*` | Rate (0–5 stars) |
| `e` | Edit metadata |
| `d` | Download |
| `i` | Track information |
| `Ctrl+A` | Add to playlist |

## Queue management

| Keys | Action |
| --- | --- |
| `Ctrl+Shift+X` | Clear queue |
| `Ctrl+R` | Randomise queue order |
| `u` / `Ctrl+Y` | Undo / redo |
| `Ctrl+W` | Save queue as a playlist |

## Search & palette

| Keys | Action |
| --- | --- |
| `/`, `Ctrl+F` | Search everything |
| `Ctrl+L` | Search library only |
| `Ctrl+G` | Search YouTube only |
| `Ctrl+P`, `:` | Command palette |

## Panels & application

| Keys | Action |
| --- | --- |
| `F1`–`F4` | Sidebar, queue panel, lyrics panel, visualiser |
| `F5` | Cycle visualiser style |
| `F6` | Theme selector |
| `F9` | Rescan library |
| `o` | Sort menu |
| `Ctrl+Shift+R` | Reload configuration |
| `?`, `F12` | Help |
| `q`, `Ctrl+Q` | Quit |

---

## Rebinding

```toml
# ~/.config/kobramusic/keymap.toml
[keybindings]
play_pause      = ["space", "k"]
next_track      = ["n", "ctrl+right"]
previous_track  = ["b", "ctrl+left"]
quit            = ["ctrl+q"]           # free up plain "q"
toggle_favorite = ["l"]
```

Each entry maps an **action id** to a list of Textual key names
(`ctrl+`, `shift+`, `alt+` modifiers; `space`, `enter`, `escape`, `tab`,
`pageup`, `delete`, `f1`… for special keys). Unknown action ids are ignored, so
a typo never prevents startup. Duplicate keys are reported as conflicts in the
warnings list and the last definition wins.

The complete list of action ids is in `kobramusic/config/keymap.py`, or run
`kobramusic config show` after opening the command palette once.

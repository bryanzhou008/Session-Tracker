# Session-Tracker

Keep track of every tmux session **and** every coding-agent session on a Linux server, and bring
them all back after a reboot.

* **Snapshot** (hourly from cron): every tmux pane's session/window/layout/cwd, which agent runs in
  it, and *which agent session* that is — so `restore` resumes the right conversation in each pane.
* **Session index**: every session the agents have stored on disk, live in tmux or not, searchable
  and resumable. The index remembers sessions after the agent deletes their files.
* **Restore**: rebuilds tmux sessions, windows and pane layouts, then resumes each agent in place.

Supported agents: **Claude Code**, **OpenAI Codex**, **Google Antigravity** (`agy`), **opencode**,
**Grok** (official Grok Build and the community grok-cli), **Meta Muse Code**, plus any CLI you
describe in `config.json`.

Stdlib-only Python ≥ 3.8; needs Linux (`/proc`) and tmux.

Full documentation: [docs/index.html](docs/index.html) (open it in a browser). Part 1 is for people;
part 2 is the maintainer's manual for coding agents: file formats, the adapter interface, the
snapshot and restore algorithms, tests, recipes and known gaps. Coding agents: read part 2 before
changing code.

## Set up on a server

```bash
git clone git@github.com:bryanzhou008/Session-Tracker.git ~/Session-Tracker
cd ~/Session-Tracker && ./install.sh
session-tracker info        # which agents/data dirs were found on this machine
```

`install.sh` is idempotent. It creates the state dir, adds one crontab line (hourly at :17; change
with `--schedule "17 4 * * *"`, skip with `--no-cron`), links `session-tracker` into `~/.local/bin`,
and takes a first snapshot. It replaces the cron line of the older `tmux-restore` scripts and moves
their files (snapshot.json, history/, scrollback/, cron.log) into the state dir.

## After a reboot

```bash
session-tracker restore --dry-run     # see exactly what would be created / skipped
session-tracker restore               # do it  (old habit `./restore.sh` does the same)
session-tracker restore --from 2026-12-05 --only paper thesis   # an older snapshot, some sessions
```

## Commands

| command | what it does |
|---|---|
| `status` | what is running right now: each pane → agent → session id (+ how the id was found), agents outside tmux; writes nothing |
| `snapshot [--force]` | record the above to `snapshot.json` + `history/`, save scrollback, update the session index |
| `restore [-n] [--from DATE\|FILE] [--only S..] [--skip S..] [--layout-only]` | rebuild tmux + resume agents |
| `sessions [-a AGENT..] [--cwd [DIR]] [-g TEXT] [--all] [-l N] [--json]` | list stored sessions, newest first; `[tmux s:w.p]` marks ones open in a pane |
| `resume ID-PREFIX [-w]` | print the `cd … && <agent> resume …` command, or open it in a new tmux window |
| `history` | saved snapshots |
| `info` | paths, config, detected agents |

## How each agent's session is found

| agent | running process → session id | sessions on disk | resume |
|---|---|---|---|
| Claude Code | `~/.claude/sessions/<pid>.json` (written by claude) | `~/.claude/projects/*/<id>.jsonl` | `claude [flags] --resume <id>` |
| Codex | see below | `~/.codex/sessions/**/rollout-*-<id>.jsonl`, names in `session_index.jsonl` | `codex resume [flags] <id>` |
| Antigravity | open fd/flock on `~/.gemini/antigravity-cli/presence/<id>.lock` | `conversations/<id>.db` + `conversation_summaries.db` | `agy --conversation <id>` |
| opencode | `-s <id>` in argv, else newest session in its dir updated since it started (guess) | `~/.local/share/opencode/opencode.db` | `opencode -s <id>` |
| Grok Build (xAI) | `~/.grok/active_sessions.json` (pid → session) | `~/.grok/sessions/<cwd>/<id>/summary.json` | `grok --resume <id>` |
| grok-cli (community) | `-s <id>` in argv, else newest session in its cwd (guess) | `~/.grok/grok.db` | `grok -s <id>` |
| Muse Code (Meta) | files open in its session dir, or `MUSE_SESSION_ID` of its MCP children | `~/.local/share/muse/sessions/Y/M/D/<id>/session.jsonl` | `muse resume <id>` |

**Codex** routes threads through a per-user app-server daemon, so the TUI process no longer holds
its rollout open and nothing on disk maps a TUI pid to its thread. The tracker combines: a rollout
open in the TUI's own tree (older codex) → `codex resume <id>` in argv, confirmed by the thread name
codex prints in its status line → the (possibly truncated) status-line name + cwd among threads the
daemon holds open → finally, the one unclaimed open thread with the pane's cwd. A pane sitting on the
`codex resume` picker is recorded as `picker`, not as a lost id. `status` shows which rule matched.

Custom homes are followed per process: `CLAUDE_CONFIG_DIR`, `CODEX_HOME` (and `~/.codex-*` dirs are
indexed), `XDG_DATA_HOME`, `GROK_HOME`.

**Verification status.** Claude, Codex, Antigravity and opencode were built and tested against real
installs. Grok and Muse were not installed where this was written: Grok follows both projects'
source; Muse is closed source, so its resume command follows Meta's docs but its on-disk layout comes
from third-party tools and is parsed leniently. Run `session-tracker status` / `sessions -a muse` on a
machine that has them and adjust `agents.muse` in config if needed.

## Restore safety

* Never types into a pane it did not create. A window that already exists is reported and left
  alone, so running restore twice, or into a session you are attached to, is harmless.
* Keys go to the new pane's unique id (`%N`); multi-pane windows get their saved layout and size.
* Saved flags are replayed (`--model`, `--add-dir`, …) but old prompts, `--continue`, old
  `--resume` values and print/batch flags are dropped.
* A pane with no known session id opens the agent's picker (`claude --resume`, `codex resume`),
  never `--continue`, which could attach a second pane to a session already open elsewhere. For
  agents without a picker the command is typed but not run.
* The cron snapshot refuses to overwrite `snapshot.json` with a layout less than half its size
  (e.g. the one session you opened after a reboot); `snapshot --force` overrides.

## State (machine-local, never committed)

```
state/<host>/                 # or $SESSION_TRACKER_STATE / config "state_dir"
  snapshot.json               # latest snapshot (format v2; v1 snapshots from tmux-restore still restore)
  history/snapshot.DATE.json  # last snapshot of each day, 30 kept
  sessions.json               # session index: first_seen/last_seen, "gone" once files disappear
  scrollback/<s>_<w>_<p>.txt  # last 300 lines per pane, for reference
  cron.log, crontab.bak.*
```

The hostname level keeps servers apart when the repo lives on a shared NFS home. Scrollback can
contain anything that was on screen; the state dir is created `0700`.

## Configuration

Optional `config.json` in the repo (git-ignored) or `~/.config/session-tracker/config.json`; see
[config.example.json](config.example.json). Use it to add homes (`agents.codex.extra_homes`), disable
an adapter (`agents.<name>.enabled: false`), or describe a new CLI under `custom_agents` (exe
names, resume template, how to find ids) without writing code. A built-in adapter is one file in
`sessiontracker/agents/`.

## Caveats

* **Claude Code deletes transcripts** not modified for `cleanupPeriodDays` (default **30**). Old
  sessions then cannot be resumed; the index keeps their metadata (`sessions --all` shows them as
  gone). To keep transcripts longer, set e.g. `"cleanupPeriodDays": 3650` in `~/.claude/settings.json`.
* The snapshot is only as fresh as the last cron run (hourly by default).
* Restore resumes conversations, not processes: a running tool call or a long job inside an agent is
  not brought back.

## Tests

```bash
python3 -m unittest discover -s tests      # matching, argv filtering, codex screen parsing, index
tests/sandbox_restore.sh                   # end-to-end restore on a private tmux server with stub agents
```

The sandbox test starts pane shells with `--norc --noprofile` and a PATH holding only stub agents,
and refuses to run unless every agent name resolves to a stub inside a pane.

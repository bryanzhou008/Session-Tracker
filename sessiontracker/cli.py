"""session-tracker: snapshot tmux + coding-agent sessions, list them, and restore them."""
from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import sys
import time

from . import agents as agents_mod
from . import config, inventory, restore, snapshot, tmux


def _paths(cfg):
    st = config.state_dir(cfg)
    return st, os.path.join(st, "snapshot.json"), os.path.join(st, "history"), os.path.join(st, "sessions.json")


def _log(msg, cron):
    print(f"{time.strftime('%F %T')} {msg}" if cron else msg)


def cmd_snapshot(args, cfg, A):
    st, snap_path, hist, idx_path = _paths(cfg)
    live = tmux.list_panes()
    old = 0
    if os.path.exists(snap_path):
        try:
            old = len(snapshot.load(snap_path).get("panes", []))
        except (OSError, ValueError):
            old = 0
    if not live:
        _log("skip: no tmux server / no panes; snapshot.json left untouched", args.cron)
    elif cfg.get("partial_guard", True) and not args.force and len(live) * 2 < old:
        _log(f"skip: only {len(live)} live panes vs {old} in snapshot.json (looks like a partial layout, "
             "e.g. right after a reboot); run `snapshot --force` to overwrite", args.cron)
    else:
        snap = snapshot.take(cfg, A, state=st)
        snapshot.save(snap, snap_path)
        os.makedirs(hist, exist_ok=True)
        shutil.copy2(snap_path, os.path.join(hist, f"snapshot.{time.strftime('%F')}.json"))
        files = sorted(glob.glob(os.path.join(hist, "snapshot.*.json")))
        for f in files[:-cfg.get("keep_history", 30)] if len(files) > cfg.get("keep_history", 30) else []:
            os.remove(f)
        ag = [p for p in snap["panes"] if p.get("agent")]
        noid = [p for p in ag if not p.get("session_id")]
        _log(f"ok: {len(snap['panes'])} panes (was {old}), {len(ag)} agents, {len(noid)} without a session id"
             + (f" ({', '.join(sorted(set(p.get('state', '?') for p in noid)))})" if noid else "")
             + (f", {len(snap['outside_tmux'])} agents outside tmux" if snap["outside_tmux"] else ""), args.cron)
        if not args.cron:
            for p in snap["panes"]:
                print("  " + snapshot.summary_line(p))
    if not args.no_index:
        found = inventory.scan(A, cfg)
        idx = inventory.update_index(idx_path, found)
        errs = [s for s in found if s.get("error")]
        live_n = sum(1 for s in idx["sessions"].values() if not s.get("gone"))
        _log(f"index: {live_n} sessions on disk across {len({s['agent'] for s in found})} agents"
             + (f"; adapter errors: {[e['agent'] + ': ' + e['error'] for e in errs]}" if errs else ""), args.cron)
    return 0


def cmd_status(args, cfg, A):
    snap = snapshot.take(cfg, A)
    if args.json:
        json.dump(snap, sys.stdout, indent=1)
        return 0
    for p in snap["panes"]:
        line = snapshot.summary_line(p)
        if p.get("session_title"):
            line += f"  «{p['session_title']}»"
        print(line)
    if snap["outside_tmux"]:
        print("\nagents outside tmux:")
        for o in snap["outside_tmux"]:
            print(f"  pid {o['pid']:<8} {o['agent']} {o.get('session_id') or '<' + o.get('state', 'no id') + '>'} "
                  f"{o.get('cwd')} tty={o.get('tty')}")
    noid = [p for p in snap["panes"] if p.get("agent") and not p.get("session_id")]
    if noid:
        print(f"\n{len(noid)} agent pane(s) without a session id: "
              + ", ".join(f"{p['session']}:{p['window']}.{p['pane']} ({p.get('state', '?')})" for p in noid))
    return 0


def _resolve_snapshot(arg, cfg):
    st, snap_path, hist, _ = _paths(cfg)
    if not arg:
        legacy = os.path.join(config.REPO, "snapshot.json")  # tmux-restore layout, before install.sh migrates it
        if not os.path.exists(snap_path) and os.path.exists(legacy):
            print(f"note: using legacy {legacy} (run ./install.sh to migrate it)")
            return legacy
        return snap_path
    if os.path.exists(arg):
        return arg
    p = os.path.join(hist, f"snapshot.{arg}.json")
    if os.path.exists(p):
        return p
    sys.exit(f"no snapshot '{arg}' (not a file, and no {p})")


def cmd_restore(args, cfg, A):
    path = _resolve_snapshot(args.snapshot, cfg)
    if not os.path.exists(path):
        sys.exit(f"no snapshot at {path}; run `session-tracker snapshot` first")
    snap = snapshot.load(path)
    print(f"restoring from {path} (taken {snap.get('taken')}, host {snap.get('host', '?')})"
          + ("  [dry run]" if args.dry_run else ""))
    if snap.get("host") and snap["host"] != config.host():
        print(f"note: snapshot is from host {snap['host']}, this is {config.host()}")
    stats = restore.restore(snap, A, dry=args.dry_run, only=args.only, skip=args.skip,
                            layout_only=args.layout_only, stagger=cfg.get("stagger_seconds", 1.5))
    print(f"\n{'would create' if args.dry_run else 'created'} {stats['windows']} windows / {stats['panes']} panes, "
          f"launched {stats['agents']} agents ({stats['unresolved']} without a session id); "
          f"{stats['skipped_windows']} existing windows left alone.")
    if not args.dry_run:
        print("`tmux ls` to check; attach with: tmux attach -t <name>")
    return 0


def _load_index(cfg, A, refresh):
    _, _, _, idx_path = _paths(cfg)
    if refresh or not os.path.exists(idx_path):
        return inventory.update_index(idx_path, inventory.scan(A, cfg))
    with open(idx_path) as f:
        return json.load(f)


def cmd_sessions(args, cfg, A):
    idx = _load_index(cfg, A, not args.cached)
    rows = list(idx["sessions"].values())
    if not args.all:
        rows = [r for r in rows if r.get("kind", "interactive") == "interactive" and not r.get("gone")]
    if args.agent:
        rows = [r for r in rows if r["agent"] in args.agent]
    if args.cwd:
        here = os.path.abspath(args.cwd)
        rows = [r for r in rows if (r.get("cwd") or "").startswith(here)]
    if args.grep:
        g = args.grep.lower()
        rows = [r for r in rows if g in json.dumps(r).lower()]
    rows.sort(key=lambda r: r.get("updated") or "", reverse=True)
    rows = rows[: args.limit] if args.limit else rows
    if args.json:
        json.dump(rows, sys.stdout, indent=1)
        return 0
    live = {p.get("session_id"): f"{p['session']}:{p['window']}.{p['pane']}"
            for p in _snap_or_empty(cfg).get("panes", []) if p.get("session_id")}
    for r in rows:
        tag = f" [tmux {live[r['id']]}]" if r["id"] in live else ""
        gone = " (gone)" if r.get("gone") else ""
        kind = "" if r.get("kind", "interactive") == "interactive" else f" <{r['kind']}>"
        print(f"{(r.get('updated') or '')[:16]:<16}  {r['agent']:<11} {r['id']:<36}  "
              f"{(r.get('title') or '-')[:50]:<50}  {r.get('cwd') or '-'}{tag}{kind}{gone}")
    print(f"\n{len(rows)} session(s). Resume one with: session-tracker resume <id-prefix>", file=sys.stderr)
    return 0


def _snap_or_empty(cfg):
    p = _paths(cfg)[1]
    try:
        return snapshot.load(p)
    except (OSError, ValueError):
        return {}


def cmd_resume(args, cfg, A):
    idx = _load_index(cfg, A, refresh=False)
    hits = [r for r in idx["sessions"].values() if r["id"].startswith(args.id) or f"{r['agent']}:{r['id']}" == args.id]
    if not hits:
        idx = _load_index(cfg, A, refresh=True)
        hits = [r for r in idx["sessions"].values() if r["id"].startswith(args.id)]
    if len(hits) > 1:  # a short prefix can also hit exec/subagent threads; prefer the one live interactive
        inter = [h for h in hits if h.get("kind", "interactive") == "interactive" and not h.get("gone")]
        hits = inter if len(inter) == 1 else hits
    if len(hits) != 1:
        sys.exit(f"{len(hits)} sessions match '{args.id}'" + ("".join(f"\n  {h['agent']}:{h['id']}" for h in hits[:20])))
    r = hits[0]
    a = agents_mod.by_name(A, r["agent"])
    cmd = a.resume_for(r) if a else None
    if not cmd:
        sys.exit(f"don't know how to resume {r['agent']} sessions")
    import shlex
    cwd = r.get("cwd") if r.get("cwd") and os.path.isdir(r["cwd"]) else os.path.expanduser("~")
    full = f"cd {shlex.quote(cwd)} && {cmd}"
    if args.window:
        name = args.name or (r.get("title") or r["agent"])[:20]
        t = tmux.run("new-window", "-n", name, "-c", cwd, "-P", "-F", "#{pane_id}")
        if t.returncode != 0:
            sys.exit(t.stderr.strip())
        tmux.run("send-keys", "-t", t.stdout.strip(), "-l", full)
        tmux.run("send-keys", "-t", t.stdout.strip(), "Enter")
        print(f"opened in new tmux window '{name}': {full}")
    else:
        print(full)
    return 0


def cmd_history(args, cfg, A):
    st, snap_path, hist, _ = _paths(cfg)
    print(f"state dir: {st}")
    for f in sorted(glob.glob(os.path.join(hist, "snapshot.*.json"))) + [snap_path]:
        try:
            s = snapshot.load(f)
        except (OSError, ValueError):
            continue
        ag = [p for p in s["panes"] if p.get("agent")]
        print(f"  {os.path.relpath(f, st):<36} taken {s.get('taken')}  {len(s['panes'])} panes, {len(ag)} agents, "
              f"{sum(1 for p in ag if not p.get('session_id'))} without id")
    return 0


def cmd_info(args, cfg, A):
    import shutil as sh
    st = config.state_dir(cfg)
    print(f"repo:    {config.REPO}\nhost:    {config.host()}\nstate:   {st}\nconfig:  {cfg.get('_path') or '(none; defaults)'}")
    print(f"tmux:    {sh.which('tmux') or 'NOT FOUND'}" + ("" if tmux.available() else "  (no server running)"))
    print("agents:")
    for a in A:
        exe = next((sh.which(n) for n in a.exe_names if sh.which(n)), None)
        where = []
        for attr in ("homes", "home", "data_dir", "db_path"):
            fn = getattr(a, attr, None)
            if callable(fn):
                v = fn()
                where += v if isinstance(v, list) else [v]
                break
        where = [w for w in where if w and os.path.exists(w)]
        print(f"  {a.name:<12} binary: {exe or '-':<45} data: {', '.join(where) or '-'}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="session-tracker", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("snapshot", help="record tmux layout + agent sessions, update the session index")
    p.add_argument("--force", action="store_true", help="overwrite even if the live layout looks partial")
    p.add_argument("--cron", action="store_true", help="one timestamped summary line (for cron logs)")
    p.add_argument("--no-index", action="store_true", help="skip the on-disk session index update")
    p.set_defaults(fn=cmd_snapshot)

    p = sub.add_parser("status", help="show what is running now (writes nothing)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser("restore", help="recreate tmux sessions and resume agents from a snapshot")
    p.add_argument("-n", "--dry-run", action="store_true", help="print the tmux commands only")
    p.add_argument("--from", dest="snapshot", metavar="DATE|FILE", help="history date (YYYY-MM-DD) or file")
    p.add_argument("--only", nargs="+", metavar="SESSION", help="restore only these tmux sessions")
    p.add_argument("--skip", nargs="+", metavar="SESSION", help="do not restore these tmux sessions")
    p.add_argument("--layout-only", action="store_true", help="create windows/panes but start no agents")
    p.set_defaults(fn=cmd_restore)

    p = sub.add_parser("sessions", help="list agent sessions stored on this machine (newest first)")
    p.add_argument("-a", "--agent", nargs="+", help="filter by agent (claude codex antigravity opencode grok muse ...)")
    p.add_argument("--cwd", nargs="?", const=".", help="only sessions under this directory (default: here)")
    p.add_argument("-g", "--grep", help="substring match on any field (title, cwd, id)")
    p.add_argument("--all", action="store_true", help="include exec/subagent sessions and ones whose files are gone")
    p.add_argument("-l", "--limit", type=int, default=40, help="max rows (0 = all; default 40)")
    p.add_argument("--cached", action="store_true", help="use the last index instead of rescanning")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_sessions)

    p = sub.add_parser("resume", help="print (or open in a tmux window) the command that resumes a session")
    p.add_argument("id", help="session id or unique prefix (or agent:id)")
    p.add_argument("-w", "--window", action="store_true", help="open it in a new window of the current tmux session")
    p.add_argument("--name", help="window name (with --window)")
    p.set_defaults(fn=cmd_resume)

    p = sub.add_parser("history", help="list saved snapshots")
    p.set_defaults(fn=cmd_history)

    p = sub.add_parser("info", help="show paths, config, and which agents are installed here")
    p.set_defaults(fn=cmd_info)

    args = ap.parse_args(argv)
    cfg = config.load()
    A = agents_mod.load(cfg)
    return args.fn(args, cfg, A)


if __name__ == "__main__":
    sys.exit(main())

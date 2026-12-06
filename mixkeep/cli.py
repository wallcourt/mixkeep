"""Command-line interface.

    mixkeep                     open the web UI in your browser
    mixkeep <link> [-o DIR]     convert a playlist, or update one converted before
    mixkeep --all [-o DIR]      update every playlist in DIR
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
from pathlib import Path

from . import __version__, converter

DEFAULT_OUTPUT = os.environ.get("MIXKEEP_OUTPUT") or str(Path.home() / "Music" / "Mixkeep")

_SYMBOL = {"done": "✓", "failed": "✗"}


def _sync_one(url: str, args, out_root: Path) -> converter.Job:
    job = converter.Job(
        url=url, out_root=out_root, bitrate=args.bitrate, workers=args.jobs,
        delete_removed=args.delete_removed,
    )
    print_lock = threading.Lock()

    def on_update(job: converter.Job, st: converter.TrackStatus | None) -> None:
        with print_lock:
            if st is None:
                if job.state == "running":
                    _print_header(job)
                return
            if st.state not in _SYMBOL:
                return  # unchanged tracks stay quiet so a sync shows only what changed
            c = job.counts()
            n = c["done"] + c["skipped"] + c["failed"]
            if st.state == "failed":
                detail = f"  ({st.message})"
            elif st.confidence == "low":
                detail = f"  ⚠ check: {'; '.join(st.reasons)}"
            else:
                detail = ""
            tag = " [new]" if st.new else ""
            print(f"  [{n}/{c['total']}] {_SYMBOL[st.state]} {st.label}{tag}{detail}")

    converter.run(job, on_update)
    if job.state == "error":
        print(f"Error: {job.error}", file=sys.stderr)
    else:
        _print_footer(job)
    return job


def _print_header(job: converter.Job) -> None:
    s = job.sync
    print(f"{job.name} — {len(job.tracks)} tracks → {job.folder}")
    for note in job.notes:
        print(f"  note: {note}")
    if not s.first_run and (s.added or s.removed or s.restored or s.renumbered):
        parts = [f"{len(s.added)} new"]
        if s.removed:
            where = "deleted" if s.removed_action == "deleted" else f"moved to '{converter.REMOVED_DIR}'"
            parts.append(f"{len(s.removed)} removed ({where})")
        if s.restored:
            parts.append(f"{len(s.restored)} restored")
        if s.renumbered:
            parts.append(f"{s.renumbered} renumbered")
        print("  changes since last sync: " + ", ".join(parts))
        for label in s.removed:
            print(f"  − {label}")


def _print_footer(job: converter.Job) -> None:
    c = job.counts()
    if job.sync.first_run:
        print(f"  Finished: {c['done']} downloaded, {c['skipped']} already present, {c['failed']} failed.")
    elif c["done"] == 0 and c["failed"] == 0 and not job.sync.removed:
        print("  Already up to date.")
    else:
        print(f"  Finished: {c['done']} downloaded, {c['failed']} failed.")
    flagged = c["review"] - c["failed"]
    if c["review"]:
        print(f"  {flagged} uncertain match(es) and {c['failed']} failure(s) can be reviewed and "
              "fixed in the web UI (python app.py); fixes are remembered for this playlist.")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="mixkeep",
        description="Turn Spotify, Apple Music or YouTube playlists, albums or songs into "
                    "tagged MP3 files. Running a playlist again updates it: only new songs are "
                    "downloaded. With no link, opens the web UI.",
    )
    p.add_argument("--version", action="version", version=f"mixkeep {__version__}")
    p.add_argument("url", nargs="?", help="Spotify, Apple Music or YouTube playlist, album or song link")
    p.add_argument("--all", action="store_true",
                   help="update every playlist previously converted into the output folder")
    p.add_argument("-o", "--output", default=DEFAULT_OUTPUT,
                   help=f"output folder (default: {DEFAULT_OUTPUT}; or set MIXKEEP_OUTPUT)")
    p.add_argument("-b", "--bitrate", default="192", choices=["128", "192", "256", "320"])
    p.add_argument("-j", "--jobs", type=int, default=3, help="parallel downloads (default: 3)")
    p.add_argument("--delete-removed", action="store_true",
                   help="permanently delete songs removed from the playlist "
                        f"(default: move them to a '{converter.REMOVED_DIR}' subfolder)")
    p.add_argument("--no-update", action="store_true",
                   help="don't check for a newer yt-dlp (also: MIXKEEP_NO_UPDATE=1)")
    ui = p.add_argument_group("web UI (when no link is given)")
    ui.add_argument("--port", type=int, default=5050, help="port to try first (default: 5050)")
    ui.add_argument("--no-browser", action="store_true", help="don't open a browser tab")
    args = p.parse_args(argv)
    out_root = Path(args.output).expanduser()
    if args.url and args.all:
        p.error("give a playlist link or --all, not both")
    if not args.url and not args.all:
        from . import web  # imported here so the CLI doesn't need Flask loaded
        web.serve(out_root, port=args.port, open_browser=not args.no_browser)
        return 0

    if args.url:
        job = _sync_one(args.url, args, out_root)
        return 1 if job.state == "error" else (2 if job.counts()["failed"] else 0)

    items = converter.library(out_root)
    if not items:
        print(f"No playlists found in {out_root.resolve()}. Convert one first.")
        return 1
    worst = 0
    for i, item in enumerate(items):
        if i:
            print()
        job = _sync_one(item["url"], args, out_root)
        worst = max(worst, 1 if job.state == "error" else (2 if job.counts()["failed"] else 0))
    return worst


if __name__ == "__main__":
    sys.exit(main())

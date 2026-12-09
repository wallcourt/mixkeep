"""Command-line interface.

    mixkeep                     open the web UI in your browser
    mixkeep <link> [-o DIR]     convert a playlist, or update one converted before
    mixkeep --all [-o DIR]      update every playlist in DIR
    mixkeep --songs FILE --name NAME
                                convert pasted Spotify song links (playlists over 100 songs)
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
from pathlib import Path

from . import __version__, converter, tracklist

DEFAULT_OUTPUT = os.environ.get("MIXKEEP_OUTPUT") or str(Path.home() / "Music" / "Mixkeep")

_SYMBOL = {"done": "✓", "failed": "✗"}


def _sync_one(url: str, args, out_root: Path, pasted: str | None = None) -> converter.Job:
    job = converter.Job(
        url=url, out_root=out_root, bitrate=args.bitrate, versions=args.versions, workers=args.jobs,
        delete_removed=args.delete_removed, pasted=pasted,
    )
    shown_progress, shown_header, shown_wait = [False], [False], [""]
    print_lock = threading.Lock()

    def on_update(job: converter.Job, st: converter.TrackStatus | None) -> None:
        with print_lock:
            if st is None:
                if job.state == "starting" and job.progress and sys.stdout.isatty():
                    print(f"\r{job.progress}", end="", flush=True)
                    shown_progress[0] = True
                elif job.state != "starting" and shown_progress[0]:
                    print()
                    shown_progress[0] = False
                if job.state == "running" and not shown_header[0]:
                    _print_header(job)
                    shown_header[0] = True
                elif job.state == "running" and job.progress != shown_wait[0]:
                    # YouTube asked to slow down; say so once a minute, not every second.
                    if job.progress and not job.progress.endswith(" s"):
                        print(f"  … {job.progress}")
                    shown_wait[0] = job.progress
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
    if job.truncated:
        print("  Save the copied songs to a file (or pipe them in) and run:\n"
              f"    mixkeep --songs songs.txt --name \"{job.name}\"")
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
    p.add_argument("--songs", metavar="FILE",
                   help="text file of Spotify song links, for playlists over Spotify's 100-song "
                        "link limit ('-' reads them from stdin, e.g. pbpaste | mixkeep --songs -). "
                        "Copy them in the Spotify desktop app: select all songs, then copy")
    p.add_argument("--name", help="playlist name for --songs (default: the file's name). "
                                  "Use the same name again to update it")
    p.add_argument("-o", "--output", default=DEFAULT_OUTPUT,
                   help=f"output folder (default: {DEFAULT_OUTPUT}; or set MIXKEEP_OUTPUT)")
    p.add_argument("-b", "--bitrate", default="192", choices=["128", "192", "256", "320"])
    p.add_argument("--versions", default="match", choices=["match", "explicit", "clean"],
                   help="which version of songs with swearing to download: the same as the "
                        "original (default), explicit when available, or clean when available")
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
    if sum(map(bool, (args.url, args.all, args.songs))) > 1:
        p.error("give one of: a playlist link, --songs FILE, or --all")
    if args.name and not args.songs:
        p.error("--name goes with --songs")
    if args.songs:
        if args.songs == "-":
            if not args.name:
                p.error("--name is required when reading songs from stdin")
            text = sys.stdin.read()
        else:
            try:
                text = Path(args.songs).expanduser().read_text(encoding="utf-8", errors="replace")
            except OSError as e:
                p.error(f"can't read {args.songs}: {e.strerror or e}")
        name = args.name or Path(args.songs).stem
        try:
            url = tracklist.make_url(name)
        except tracklist.SourceError as e:
            p.error(str(e))
        job = _sync_one(url, args, out_root, pasted=text)
        return 1 if job.state == "error" else (2 if job.counts()["failed"] else 0)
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

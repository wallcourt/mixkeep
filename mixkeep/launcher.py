"""Entry point for the `mixkeep` command: update yt-dlp first, then run the CLI.

This module deliberately imports nothing that loads yt-dlp, so an update can take
effect in the same run.
"""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    quick = {"-h", "--help", "--version"}
    if "--no-update" not in args and not quick.intersection(args):
        from . import updater
        updater.maybe_update()
    from .cli import main as cli_main
    return cli_main(args)


if __name__ == "__main__":
    sys.exit(main())

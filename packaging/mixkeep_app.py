"""Entry script for the packaged desktop app (see mixkeep.spec)."""

import sys

from mixkeep.desktop import main

if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""tilesim - draw a main-menu tile on the host the way the stock HMI pad widget draws it: the command line of
sdk/nbte/tilesim (usage and the widget table are there)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "vendor"))

from nbte import tilesim                                                    # noqa: E402

if __name__ == "__main__":
    tilesim.main(sys.argv[1:])

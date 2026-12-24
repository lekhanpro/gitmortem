import os
import sys

# "python -m" puts the current directory first on sys.path. That directory is usually the
# repository being analyzed, whose git.py or markdown.py must not run as one of our dependencies.
if sys.path and sys.path[0] in ("", os.getcwd()):
    del sys.path[0]

from gitmortem.cli import run  # noqa: E402

if __name__ == "__main__":
    run()

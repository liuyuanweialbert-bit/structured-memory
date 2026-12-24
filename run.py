import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from memory.cli import main

if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())

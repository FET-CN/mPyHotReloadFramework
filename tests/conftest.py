import sys
from pathlib import Path

# Make `import mpyhr` resolve to host/mpyhr/ for tests.
sys.path.insert(0, str(Path(__file__).parent.parent / "host"))

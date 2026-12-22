"""Put ref/ and fixtures/ first on sys.path, as the book's flat imports expect
(`from model import ...`). ref/trace.py shadows the standard library's `trace`
module inside this process; nothing here uses the standard one."""
import pathlib, sys

COMPANION = pathlib.Path(__file__).resolve().parents[1]
BOOK = COMPANION.parent
for p in (COMPANION / "fixtures", COMPANION / "ref"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
sys.modules.pop("trace", None)

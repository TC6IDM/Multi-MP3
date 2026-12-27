import os
import re
import shutil
import socket
import sys
from pathlib import Path

import dotenv
import pytest

# Tests import the app the way it runs: from the project root.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# The developer's own settings stay out of it: web_app reads .env when it is imported,
# and with a login in there every web test was answered "401" (#181). Before any import.
dotenv.load_dotenv = lambda *a, **kw: False
_OURS = re.compile(r"(WEB|NOTIFY|ACOUSTID|LEVEL|AUDIO|SPOTDL|SPOTIFY|YOUTUBE|SOUNDCLOUD)_|CLIENT(ID|SECRET)$"
                   r"|(ALLOWED_HOSTS|OUTPUT_DIR|LINKS_FILE)$")
for _name in [n for n in os.environ if _OURS.match(n)]:
    del os.environ[_name]
os.environ["UPDATE_CHECK"] = "0"    # asks GitHub; tests/test_new_version.py has its own
os.environ["LYRICS"] = "0"          # a lookup online for every song a test finishes; tests/test_lyrics.py has its own


def pytest_collection_modifyitems(items):
    missing = shutil.which("ffmpeg") is None and not os.environ.get("REQUIRE_FFMPEG")
    for item in items:
        if item.get_closest_marker("ffmpeg"):
            item.add_marker(pytest.mark.slow)
            if missing:
                item.add_marker(pytest.mark.skip(reason="ffmpeg not installed"))


@pytest.fixture(autouse=True)
def fresh_job_manager():
    """JobManager is a process-wide singleton; give every test its own."""
    from src.job_manager import JobManager
    JobManager._instance = None
    yield
    JobManager._instance = None


@pytest.fixture(autouse=True)
def every_track_is_saved_at_once(monkeypatch):
    """Tests look at the record right after a song; tests/test_state.py has the wait."""
    from src import state
    monkeypatch.setattr(state, "SAVE_EVERY", 0)


@pytest.fixture(autouse=True)
def there_is_internet(monkeypatch):
    """As far as the app knows; tests/test_reach.py takes it away."""
    from src import reach
    monkeypatch.setattr(reach, "is_online", lambda: True)


@pytest.fixture(autouse=True)
def tried_online(monkeypatch):
    """No test reaches the network: it fails, and says where it was going.

    Also at the end, because the app catches most errors, and a thread's are nobody's.
    What curl_cffi and other programs open can't be seen from here.
    """
    tried: list[str] = []

    def only_here(real, host_of):
        def wrapped(*args, **kwargs):
            host = host_of(args)
            if host in (None, "", "localhost", "127.0.0.1", "::1"):
                return real(*args, **kwargs)
            tried.append(str(host))
            pytest.fail(f"this test tried to reach {host}")
        return wrapped

    def peer(args):
        return args[1][0] if isinstance(args[1], tuple) else None      # a Unix socket's is a path

    for name in ("connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, name, only_here(getattr(socket.socket, name), peer))
    monkeypatch.setattr(socket, "getaddrinfo", only_here(socket.getaddrinfo, lambda args: args[0]))
    yield tried
    assert not tried, f"this test tried to reach {', '.join(tried)}"

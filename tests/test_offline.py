"""The suite's own promise: no network, and nobody's .env."""

import os
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent


def test_a_test_that_goes_online_fails(tried_online):
    with pytest.raises(pytest.fail.Exception, match="example.com"):
        urllib.request.urlopen("http://example.com/", timeout=1)
    with pytest.raises(pytest.fail.Exception, match="192.0.2.1"):
        socket.create_connection(("192.0.2.1", 80), timeout=1)
    assert tried_online == ["example.com", "192.0.2.1"]
    tried_online.clear()


def test_this_computer_can_still_be_reached():
    with socket.create_server(("127.0.0.1", 0)) as server:
        socket.create_connection(server.getsockname(), timeout=5).close()


@pytest.mark.slow
def test_a_login_in_the_environment_doesnt_reach_the_tests():
    env = {**os.environ, "WEB_USERNAME": "me", "WEB_PASSWORD": "secret", "AUDIO_QUALITY": "best", "LEVEL_VOLUME": "0"}
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_web.py",
                           "-k", "test_songs_in_playlists_still_are"], cwd=ROOT, env=env, capture_output=True,
                          text=True)
    assert done.returncode == 0, done.stdout

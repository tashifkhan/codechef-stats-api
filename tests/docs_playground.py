"""Run the playground script in Node.js. Byte-identical in every stats API repository."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

needs_node = pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")


def play(page: str, scenario: str, storage: str = "works", host: dict | None = None) -> dict:
    """Load a rendered playground page and return what one scenario in the .js file saw."""
    body = page.split("<body>", 1)[1]
    html, script = re.fullmatch(r"(.*)<script>(.*)</script></body></html>", body, re.S).groups()
    data = {"html": html, "script": script, "scenario": scenario, "storage": storage, "host": host}
    done = subprocess.run(
        ["node", str(Path(__file__).with_suffix(".js"))],
        input=json.dumps(data),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)

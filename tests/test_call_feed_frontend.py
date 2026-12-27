"""Run the actual packaged call-feed card against a synthetic DOM and HA client."""

from pathlib import Path
import shutil
import subprocess

import pytest


def test_call_feed_frontend():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable")
    root = Path(__file__).resolve().parents[1]
    subprocess.run([node, str(root / "tests/call_feed_frontend.cjs"), str(root / "custom_components/ufanet_intercom/frontend/ufanet-archive-card.js")], check=True, timeout=15)

"""Exercise the actual packaged billing card using Node."""

from pathlib import Path
import shutil
import subprocess

import pytest


def test_contract_details_frontend():
    if (node := shutil.which("node")) is None:
        pytest.skip("Node.js is needed to exercise the custom card")
    card = Path(__file__).resolve().parents[1] / "custom_components" / "ufanet_intercom" / "frontend" / "ufanet-billing-card.js"
    subprocess.run([node, str(Path(__file__).with_name("contract_details_frontend.cjs")), str(card)], check=True, timeout=10)

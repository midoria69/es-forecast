"""Lance les tests Node des fonctions pures du site (sans réseau). Ignoré si Node est absent."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(shutil.which("node") is None, reason="Node absent")
def test_site_lib_node_suite():
    r = subprocess.run(["node", str(ROOT / "tests/js/test_lib.js")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "tests réussis" in r.stdout


def test_published_json_files_carry_schema_version(tmp_path):
    from esf import pipeline
    pipeline.run(source="synthetic", out_dir=str(tmp_path / "d"), log_path=str(tmp_path / "log.csv"),
                 days=400, verbose=False) if "verbose" in pipeline.run.__code__.co_varnames else \
        pipeline.run(source="synthetic", out_dir=str(tmp_path / "d"), log_path=str(tmp_path / "log.csv"), days=400)
    for n in ("latest", "performance", "history", "market"):
        assert json.loads((tmp_path / "d" / f"{n}.json").read_text())["schema_version"] == 2

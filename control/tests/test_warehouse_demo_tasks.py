import shlex
import tomllib
from pathlib import Path


def test_warehouse_demo_mps_uses_same_launcher_with_fall_device_override():
    manifest = Path(__file__).resolve().parents[1] / "pixi.toml"
    with manifest.open("rb") as source:
        tasks = tomllib.load(source)["tasks"]

    default_command = shlex.split(tasks["warehouse-demo"]["cmd"])
    mps_command = shlex.split(tasks["warehouse-demo-mps"]["cmd"])

    assert default_command == ["bash", "scripts/run_warehouse_demo.sh"]
    assert mps_command == ["WAREHOUSE_FALL_DEVICE=mps", *default_command]

"""tools/prepublish_check.py: passes on this tree, catches each planted finding (negative controls)."""
from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("prepublish_check", ROOT / "tools" / "prepublish_check.py")
    assert spec and spec.loader
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


pc = _load()


@pytest.fixture(scope="module")
def tree(tmp_path_factory: pytest.TempPathFactory) -> Path:
    base = tmp_path_factory.mktemp("tree") / "t"
    shutil.copytree(ROOT, base, ignore=shutil.ignore_patterns(*pc.SKIP_DIRS))
    return base


def test_tree_is_clean(tree: Path) -> None:
    assert pc.check(tree, all_files=True) == []


@pytest.mark.parametrize("name", list(pc._plants()))
def test_plant_is_caught(tree: Path, tmp_path: Path, name: str) -> None:
    rel, content = pc._plants()[name]
    case = tmp_path / "case"
    shutil.copytree(tree, case)
    (case / rel).parent.mkdir(parents=True, exist_ok=True)
    (case / rel).write_bytes(content)
    assert pc.check(case, all_files=True)


def test_allowed_synthetic_points_and_environ_pass(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("lat, lon = -0.5, -25.0\nimport os\nos.environ\n", encoding="utf-8")
    assert pc.check(tmp_path, all_files=True) == []


@pytest.mark.parametrize("name", list(pc._history_plants()))
def test_history_plant_is_caught(tmp_path: Path, name: str) -> None:
    import subprocess
    env, msg, removed = pc._history_plants()[name]
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "a.txt").write_text("clean\n", encoding="utf-8")
    pc._commit(tmp_path, "clean start", {})
    assert pc.check_history(tmp_path) == []
    if removed:
        (tmp_path / "notes.md").write_bytes(pc._plants()["decimal pair"][1])
        pc._commit(tmp_path, "add", {})
        (tmp_path / "notes.md").unlink()
        pc._commit(tmp_path, "remove", {})
    else:
        pc._commit(tmp_path, msg, env)
    assert pc.check_history(tmp_path)


def test_docs_images_are_clean_pngs() -> None:
    imgs = sorted((ROOT / "docs" / "img").glob("*.png"))
    assert imgs
    for p in imgs:
        assert pc._png_problem(p.read_bytes()) is None, p

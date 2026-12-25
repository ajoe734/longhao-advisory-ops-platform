from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
CHECK_SCRIPT = REPO_ROOT / "scripts" / "check_public_repository.py"


def _init_temp_repo(tmp_path: Path, name: str = "repo") -> tuple[Path, Path]:
    repo = tmp_path / name
    scripts_dir = repo / "scripts"
    scripts_dir.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    script_copy = scripts_dir / "check_public_repository.py"
    shutil.copy2(CHECK_SCRIPT, script_copy)
    subprocess.run(
        ["git", "-C", str(repo), "add", "scripts/check_public_repository.py"],
        check=True,
    )
    return repo, script_copy


def _run_check(script_copy: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", str(script_copy)],
        capture_output=True,
        text=True,
        check=False,
    )


def test_tracked_relative_symlink_to_outside_directory_fails_without_leaking_target(
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside_node_modules"
    outside.mkdir()
    (outside / "pkg.txt").write_text("external-package-body\n", encoding="utf-8")

    repo, script_copy = _init_temp_repo(tmp_path)
    admin_dir = repo / "apps" / "admin"
    admin_dir.mkdir(parents=True)
    link = admin_dir / "node_modules"
    link.symlink_to(Path("../../../outside_node_modules"))
    subprocess.run(["git", "-C", str(repo), "add", "apps/admin/node_modules"], check=True)

    result = _run_check(script_copy)
    combined = result.stdout + result.stderr

    assert result.returncode != 0
    assert "apps/admin/node_modules: symlink resolves outside repository root" in result.stderr
    assert str(outside) not in combined
    assert "outside_node_modules" not in combined
    assert "external-package-body" not in combined


def test_relative_symlink_to_prefix_colliding_sibling_directory_fails(
    tmp_path: Path,
) -> None:
    sibling = tmp_path / "repo_outside"
    sibling.mkdir()
    (sibling / "marker.txt").write_text("sibling-secret-content\n", encoding="utf-8")

    repo, script_copy = _init_temp_repo(tmp_path)
    link = repo / "sibling_link"
    link.symlink_to(Path("../repo_outside"))
    subprocess.run(["git", "-C", str(repo), "add", "sibling_link"], check=True)

    result = _run_check(script_copy)
    combined = result.stdout + result.stderr

    assert result.returncode != 0
    assert "sibling_link: symlink resolves outside repository root" in result.stderr
    assert str(sibling) not in combined
    assert "repo_outside" not in combined
    assert "sibling-secret-content" not in combined


def test_relative_symlink_to_outside_file_does_not_read_or_leak_content(
    tmp_path: Path,
) -> None:
    sentinel = "UNIQUE_OUTSIDE_SENTINEL_9f3c2a1b"
    fake_header = "-----BEGIN " + "PRIVATE KEY-----"
    outside_file = tmp_path / "outside_secret_file.txt"
    outside_file.write_text(f"{fake_header}\n{sentinel}\n", encoding="utf-8")

    changed_mode = False
    if os.geteuid() != 0:
        outside_file.chmod(0o000)
        changed_mode = True
    try:
        repo, script_copy = _init_temp_repo(tmp_path)
        link = repo / "linked_file.txt"
        link.symlink_to(Path("../outside_secret_file.txt"))
        subprocess.run(["git", "-C", str(repo), "add", "linked_file.txt"], check=True)

        result = _run_check(script_copy)
        combined = result.stdout + result.stderr

        assert result.returncode != 0
        assert "linked_file.txt: symlink resolves outside repository root" in result.stderr
        assert "private_key" not in combined
        assert sentinel not in combined
        assert str(outside_file) not in combined
        assert "outside_secret_file.txt" not in combined
        assert "Traceback" not in combined
    finally:
        if changed_mode:
            outside_file.chmod(0o644)


def test_absolute_symlinks_to_outside_and_inside_targets_fail_without_leaking_paths(
    tmp_path: Path,
) -> None:
    outside = tmp_path / "abs_outside_dir"
    outside.mkdir()
    (outside / "index.js").write_text("module.exports = {};\n", encoding="utf-8")

    repo, script_copy = _init_temp_repo(tmp_path)
    readme = repo / "README.md"
    readme.write_text("repo readme\n", encoding="utf-8")
    admin_dir = repo / "apps" / "admin"
    admin_dir.mkdir(parents=True)

    ext_link = admin_dir / "node_modules"
    ext_link.symlink_to(outside.resolve())
    in_link = repo / "abs_inside"
    in_link.symlink_to(readme.resolve())
    subprocess.run(
        ["git", "-C", str(repo), "add", "README.md", "apps/admin/node_modules", "abs_inside"],
        check=True,
    )

    result = _run_check(script_copy)
    combined = result.stdout + result.stderr

    assert result.returncode != 0
    assert "apps/admin/node_modules: symlink target must not be an absolute path" in result.stderr
    assert "abs_inside: symlink target must not be an absolute path" in result.stderr
    assert str(outside) not in combined
    assert "abs_outside_dir" not in combined
    assert str(readme) not in combined


def test_broken_symlinks_and_symlink_loop_fail_cleanly(tmp_path: Path) -> None:
    repo, script_copy = _init_temp_repo(tmp_path)

    (repo / "broken_inside").symlink_to(Path("does_not_exist.txt"))
    (repo / "broken_outside").symlink_to(Path("../missing_outside_target"))
    (repo / "loop_a").symlink_to(Path("loop_b"))
    (repo / "loop_b").symlink_to(Path("loop_a"))
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "add",
            "broken_inside",
            "broken_outside",
            "loop_a",
            "loop_b",
        ],
        check=True,
    )

    result = _run_check(script_copy)
    combined = result.stdout + result.stderr

    assert result.returncode != 0
    assert "broken_inside: broken or unresolvable symlink" in result.stderr
    assert "broken_outside: broken or unresolvable symlink" in result.stderr
    assert "loop_a: broken or unresolvable symlink" in result.stderr
    assert "loop_b: broken or unresolvable symlink" in result.stderr
    assert "missing_outside_target" not in combined
    assert "does_not_exist.txt" not in combined
    assert "Traceback" not in combined


def test_valid_relative_symlinks_inside_repository_pass(tmp_path: Path) -> None:
    repo, script_copy = _init_temp_repo(tmp_path)
    (repo / "README.md").write_text("synthetic readme\n", encoding="utf-8")
    assets = repo / "assets"
    assets.mkdir()
    (assets / "note.txt").write_text("synthetic asset\n", encoding="utf-8")

    docs = repo / "docs"
    docs.mkdir()
    (docs / "readme_link.md").symlink_to(Path("../README.md"))
    (docs / "assets_link").symlink_to(Path("../assets"))
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "add",
            "README.md",
            "assets/note.txt",
            "docs/readme_link.md",
            "docs/assets_link",
        ],
        check=True,
    )

    result = _run_check(script_copy)

    assert result.returncode == 0
    assert result.stderr == ""
    assert "PASS targeted public-repository checks:" in result.stdout


def test_gitignore_node_modules_real_dir_passes_and_symlinks_fail(
    tmp_path: Path,
) -> None:
    outside = tmp_path / "ext_modules"
    outside.mkdir()
    (outside / "pkg.js").write_text("export default 1;\n", encoding="utf-8")

    repo, script_copy = _init_temp_repo(tmp_path)
    (repo / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    admin_dir = repo / "apps" / "admin"
    real_nm = admin_dir / "node_modules" / "pkg"
    real_nm.mkdir(parents=True)
    (real_nm / "index.js").write_text("export default 0;\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", ".gitignore"], check=True)

    real_result = _run_check(script_copy)
    assert real_result.returncode == 0
    assert "PASS targeted public-repository checks:" in real_result.stdout

    shutil.rmtree(admin_dir / "node_modules")
    link = admin_dir / "node_modules"
    link.symlink_to(Path("../../../ext_modules"))

    untracked_result = _run_check(script_copy)
    assert untracked_result.returncode != 0
    assert "apps/admin/node_modules: symlink resolves outside repository root" in untracked_result.stderr
    assert "ext_modules" not in untracked_result.stdout + untracked_result.stderr

    subprocess.run(["git", "-C", str(repo), "add", "apps/admin/node_modules"], check=True)
    tracked_result = _run_check(script_copy)
    assert tracked_result.returncode != 0
    assert "apps/admin/node_modules: symlink resolves outside repository root" in tracked_result.stderr
    assert "ext_modules" not in tracked_result.stdout + tracked_result.stderr


@pytest.mark.parametrize(
    "filename",
    [
        "sample.pdf",
        "SAMPLE.PDF",
        "sample.docx",
        "sample.xlsx",
        "sample.p12",
        "sample.pfx",
        "sample.pem",
        "sample.key",
    ],
)
def test_sensitive_extensions_regression(tmp_path: Path, filename: str) -> None:
    repo, script_copy = _init_temp_repo(tmp_path)
    target = repo / filename
    target.write_bytes(b"synthetic binary placeholder")
    subprocess.run(["git", "-C", str(repo), "add", filename], check=True)

    result = _run_check(script_copy)

    assert result.returncode != 0
    assert f"{filename}: unreviewed sensitive/binary artifact type" in result.stderr


@pytest.mark.parametrize("rel_path", [".env", "config/.env"])
def test_env_file_regression(tmp_path: Path, rel_path: str) -> None:
    repo, script_copy = _init_temp_repo(tmp_path)
    target = repo / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("SYNTHETIC_VAR=1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-f", rel_path], check=True)

    result = _run_check(script_copy)

    assert result.returncode != 0
    assert f"{rel_path}: runtime environment file" in result.stderr


@pytest.mark.parametrize(
    ("pattern_name", "sample"),
    [
        ("private_key", "-----BEGIN " + "PRIVATE KEY-----"),
        ("private_key", "-----BEGIN " + "RSA PRIVATE KEY-----"),
        ("private_key", "-----BEGIN " + "EC PRIVATE KEY-----"),
        ("private_key", "-----BEGIN " + "OPENSSH PRIVATE KEY-----"),
        ("github_token", "gh" + "p_" + "A" * 36),
        ("openai_key", "sk-" + "b" * 40),
        ("openai_key", "sk-" + "proj-" + "c" * 40),
    ],
)
def test_secret_patterns_regression(
    tmp_path: Path, pattern_name: str, sample: str
) -> None:
    repo, script_copy = _init_temp_repo(tmp_path)
    rel_path = "fixture.txt"
    (repo / rel_path).write_text(f"synthetic {sample}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", rel_path], check=True)

    result = _run_check(script_copy)

    assert result.returncode != 0
    assert f"{rel_path}: potential {pattern_name}" in result.stderr


def test_tracked_regular_file_deleted_from_working_tree_keeps_original_behavior(
    tmp_path: Path,
) -> None:
    repo, script_copy = _init_temp_repo(tmp_path)
    removed = repo / "tracked_removed.txt"
    removed.write_text("synthetic tracked content\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "tracked_removed.txt"], check=True)
    removed.unlink()

    result = _run_check(script_copy)

    assert result.returncode == 0
    assert result.stderr == ""
    assert "PASS targeted public-repository checks:" in result.stdout

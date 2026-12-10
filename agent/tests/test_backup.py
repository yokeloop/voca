import hashlib
import os
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{6}Z$")
ROWS = 50
EMPTY = hashlib.sha256(b"").hexdigest()
SERVICES = ("livekit", "audio", "tts", "llm", "decision", "web", "agent")


@pytest.fixture
def voca_root(tmp_path: Path) -> Path:
    root = tmp_path / "voca"
    (root / "scripts").mkdir(parents=True)
    for name in ("env.sh", "backup.sh", "systemd.sh", "run.sh"):
        shutil.copy2(REPO / "scripts" / name, root / "scripts" / name)
    shutil.copytree(REPO / "scripts" / "systemd", root / "scripts" / "systemd")
    return root


def run(
    script: Path, home: Path, backup_dir: Path | str | None, *args: str
) -> subprocess.CompletedProcess[str]:
    env = {"PATH": os.environ["PATH"], "HOME": str(home)}
    if backup_dir is not None:
        env["VOCA_BACKUP_DIR"] = str(backup_dir)
    return subprocess.run(
        [str(script), *args],
        check=False,
        cwd=home.parent,
        env=env,
        capture_output=True,
        text=True,
    )


def wal_db(path: Path, rows: int) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.execute("CREATE TABLE t(x)")
    conn.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(rows)])
    conn.commit()
    return conn


def make_source(home: Path) -> Path:
    src = home / ".voca"
    (src / "instructions").mkdir(parents=True)
    (src / "config.toml").write_text("[agent]\nname = 'voca'\n")
    (src / "config.toml.bak-x").write_text("old\n")
    (src / "memory.md").write_text("# memory\n")
    (src / "memory.state.json").write_text('{"turns": 3}\n')
    for name in ("SOUL.md", "user.md", "agent.md"):
        (src / "instructions" / name).write_text(f"{name}\n")
    (src / "instructions" / "agent.md.bak-x").write_text("old\n")
    for name in ("skills/a", "skills/agent/b"):
        (src / "instructions" / name).mkdir(parents=True)
        (src / "instructions" / name / "SKILL.md").write_text(f"{name}\n")
    (src / "sessions-backup-x.sqlite3").write_bytes(b"stale")
    wal_db(src / "tasks.sqlite3", 3).close()
    return src


def fingerprint(home: Path) -> dict[str, str]:
    src = home / ".voca"
    return {
        str(path.relative_to(src)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in src.rglob("*")
        if path.is_file() and not path.name.endswith("-shm")
    }


def assert_unchanged(before: dict[str, str], after: dict[str, str]) -> None:
    added_empty_wal = {
        name
        for name, digest in after.items()
        if name.endswith("-wal") and name not in before and digest == EMPTY
    }
    assert {k: v for k, v in after.items() if k not in added_empty_wal} == before


def closed_wal_db(src: Path) -> Path:
    db = src / "sessions.sqlite3"
    conn = wal_db(db, ROWS)
    conn.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
    conn.close()
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")
    assert (src / "sessions.sqlite3-wal").stat().st_size > 0
    return db


def copies(backup_dir: Path) -> list[Path]:
    return sorted(p for p in backup_dir.iterdir() if STAMP.match(p.name))


def check_db(path: Path) -> int:
    conn = sqlite3.connect(path)
    try:
        assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        count: int = conn.execute("SELECT count(*) FROM t").fetchone()[0]
        return count
    finally:
        conn.close()


def test_refuses_without_backup_dir(voca_root: Path, tmp_path: Path) -> None:
    home = tmp_path / "home"
    make_source(home)
    script = voca_root / "scripts" / "backup.sh"

    result = run(script, home, None)

    assert result.returncode != 0
    assert "VOCA_BACKUP_DIR" in result.stderr
    assert not [p for p in tmp_path.rglob("*") if STAMP.match(p.name)]

    relative = run(script, home, "backup")

    assert relative.returncode != 0


def test_backup_closed_wal(voca_root: Path, tmp_path: Path) -> None:
    home = tmp_path / "home"
    src = make_source(home)
    closed_wal_db(src)
    backup_dir = tmp_path / "backup"
    before = fingerprint(home)

    result = run(voca_root / "scripts" / "backup.sh", home, backup_dir)

    assert result.returncode == 0, result.stderr
    [copy] = copies(backup_dir)
    assert copy.stat().st_mode & 0o777 == 0o700
    assert check_db(copy / "sessions.sqlite3") == ROWS
    assert check_db(copy / "tasks.sqlite3") == 3
    for name in (
        "config.toml",
        "memory.md",
        "memory.state.json",
        "instructions/SOUL.md",
        "instructions/user.md",
        "instructions/agent.md",
        "instructions/skills/a/SKILL.md",
        "instructions/skills/agent/b/SKILL.md",
    ):
        assert (copy / name).read_bytes() == (src / name).read_bytes()
    for name in (
        "config.toml.bak-x",
        "instructions/agent.md.bak-x",
        "sessions-backup-x.sqlite3",
    ):
        assert not (copy / name).exists()
    assert not [p for p in backup_dir.iterdir() if p.name.endswith(".partial")]
    assert_unchanged(before, fingerprint(home))


def test_rw_connection_changes_closed_wal(tmp_path: Path) -> None:
    home = tmp_path / "home"
    src = make_source(home)
    db = closed_wal_db(src)
    before = fingerprint(home)

    subprocess.run(
        ["sqlite3", str(db), "SELECT count(*) FROM t"],
        check=True,
        capture_output=True,
    )

    after = fingerprint(home)
    assert after != before
    assert after["sessions.sqlite3"] != before["sessions.sqlite3"]
    assert "sessions.sqlite3-wal" not in after


def test_backup_open_writer(voca_root: Path, tmp_path: Path) -> None:
    home = tmp_path / "home"
    src = make_source(home)
    writer = wal_db(src / "sessions.sqlite3", ROWS)
    try:
        before = fingerprint(home)
        backup_dir = tmp_path / "backup"

        result = run(voca_root / "scripts" / "backup.sh", home, backup_dir)

        assert result.returncode == 0, result.stderr
        assert_unchanged(before, fingerprint(home))
        [copy] = copies(backup_dir)
        assert check_db(copy / "sessions.sqlite3") == ROWS
    finally:
        writer.close()


def test_keeps_14(voca_root: Path, tmp_path: Path) -> None:
    home = tmp_path / "home"
    make_source(home)
    backup_dir = tmp_path / "backup"
    for day in range(1, 15):
        (backup_dir / f"2020-01-{day:02d}T000000Z").mkdir(parents=True)
    (backup_dir / "keep-me").mkdir()

    result = run(voca_root / "scripts" / "backup.sh", home, backup_dir)

    assert result.returncode == 0, result.stderr
    kept = [p.name for p in copies(backup_dir)]
    assert len(kept) == 14
    assert "2020-01-01T000000Z" not in kept
    assert "2020-01-02T000000Z" in kept
    assert not kept[-1].startswith("2020-")
    assert (backup_dir / "keep-me").is_dir()


def test_systemd_install_backup_units(voca_root: Path, tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    script = voca_root / "scripts" / "systemd.sh"
    stand = {f"voca-{svc}.service" for svc in SERVICES} | {"voca.target"}

    units = tmp_path / "units"
    result = run(script, home, tmp_path / "backup", "install", str(units))

    assert result.returncode == 0, result.stderr
    assert {p.name for p in units.iterdir()} == stand | {
        "voca-backup.service",
        "voca-backup.timer",
    }
    service = (units / "voca-backup.service").read_text()
    assert f"ExecStart={voca_root}/scripts/backup.sh" in service
    assert "@" not in service
    timer = (units / "voca-backup.timer").read_text()
    assert "OnCalendar=daily" in timer
    assert "Persistent=true" in timer

    plain = tmp_path / "units-plain"
    result = run(script, home, None, "install", str(plain))

    assert result.returncode == 0, result.stderr
    assert {p.name for p in plain.iterdir()} == stand

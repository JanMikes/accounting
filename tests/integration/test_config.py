from __future__ import annotations

from pathlib import Path

from accounting.infrastructure.config import DEFAULT_DATA_DIR, load_settings


def write_config(path: Path, data_dir: str, port: int = 9000) -> Path:
    path.write_text(f'data_dir = "{data_dir}"\n\n[web]\nport = {port}\n', encoding="utf-8")
    return path


def test_default_when_nothing_configured() -> None:
    s = load_settings(env={}, config_candidates=[])
    assert s.data_root == DEFAULT_DATA_DIR.expanduser().resolve()
    assert s.data_root_source == "default"
    assert s.web_host == "127.0.0.1"


def test_config_file_beats_default(tmp_path: Path) -> None:
    cfg = write_config(tmp_path / "config.toml", str(tmp_path / "from-config"))
    s = load_settings(env={}, config_candidates=[tmp_path / "missing.toml", cfg])
    assert s.data_root == (tmp_path / "from-config").resolve()
    assert s.config_file == cfg
    assert s.web_port == 9000


def test_env_beats_config_file(tmp_path: Path) -> None:
    cfg = write_config(tmp_path / "config.toml", str(tmp_path / "from-config"))
    s = load_settings(
        env={"ACCOUNTING_DATA_DIR": str(tmp_path / "from-env")}, config_candidates=[cfg]
    )
    assert s.data_root == (tmp_path / "from-env").resolve()
    assert s.data_root_source == "env ACCOUNTING_DATA_DIR"


def test_cli_override_beats_everything(tmp_path: Path) -> None:
    cfg = write_config(tmp_path / "config.toml", str(tmp_path / "from-config"))
    s = load_settings(
        data_dir_override=tmp_path / "from-cli",
        env={"ACCOUNTING_DATA_DIR": str(tmp_path / "from-env")},
        config_candidates=[cfg],
    )
    assert s.data_root == (tmp_path / "from-cli").resolve()


def test_tilde_is_expanded(tmp_path: Path) -> None:
    cfg = write_config(tmp_path / "config.toml", "~/somewhere")
    s = load_settings(env={}, config_candidates=[cfg])
    assert s.data_root == (Path.home() / "somewhere").resolve()


def test_explicit_config_env_is_first_candidate(tmp_path: Path) -> None:
    cfg = write_config(tmp_path / "custom.toml", str(tmp_path / "custom"))
    s = load_settings(env={"ACCOUNTING_CONFIG": str(cfg)})
    assert s.data_root == (tmp_path / "custom").resolve()


def test_tests_never_see_the_real_data_dir() -> None:
    """Guard for the autouse isolation fixture in conftest.py."""
    s = load_settings()
    assert "data-dir-from-env" in str(s.data_root)


def test_web_hostname_from_config(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    cfg.write_text('[web]\nhostname = "Accounting.Local"\nport = 8765\n', encoding="utf-8")
    s = load_settings(env={}, config_candidates=[cfg])
    assert s.web_hostname == "accounting.local"
    assert s.web_url == "http://accounting.local:8765/"
    assert load_settings(env={}, config_candidates=[]).web_hostname is None

from pathlib import Path


def test_repo_scaffold_exists() -> None:
    root = Path(__file__).resolve().parents[2]
    assert (root / "INDEX.md").is_file()
    assert (root / "MISSIONS.md").is_file()
    assert (root / "SPEC.md").is_file()
    assert (root / "config" / "llm_router.yaml.example").is_file()
    assert (root / "config" / "mcp_sidecars.json.example").is_file()
    assert (root / ".farm-os" / "CLAUDE.md").is_file()
    assert (root / ".farm-os" / "MEMORY.md").is_file()
    assert (root / "frontend" / "capacitor.config.ts").is_file()
    assert (root / "gis" / "basemaps").is_dir()
    assert (root / "gis" / "models").is_dir()

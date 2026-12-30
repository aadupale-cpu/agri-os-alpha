"""agentskills.io SKILL.md metadata-first loader & dated vault memory recency gate (SPEC.md Sec 5)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})-")


class SkillValidationError(ValueError):
    """Raised when a SKILL.md file violates agentskills.io frontmatter or token limits."""


@dataclass(frozen=True)
class SkillMetadata:
    name: str
    description: str
    path: Path
    approx_meta_tokens: int


@dataclass(frozen=True)
class LoadedSkill:
    metadata: SkillMetadata
    body: str
    approx_body_tokens: int


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _split_frontmatter(raw: str) -> tuple[dict[str, Any], str]:
    if not raw.startswith("---"):
        raise SkillValidationError("SKILL.md must begin with YAML frontmatter '---'")
    parts = raw.split("---", 2)
    if len(parts) < 3:
        raise SkillValidationError("SKILL.md missing closing '---' frontmatter delimiter")
    meta = yaml.safe_load(parts[1]) or {}
    if not isinstance(meta, dict):
        raise SkillValidationError("SKILL.md frontmatter must be a YAML mapping")
    return meta, parts[2].strip()


class SkillLoader:
    """Progressive-disclosure skill loader: metadata-only at startup, lazy body load on activation."""

    def __init__(self, farm_os_dir: Path | str) -> None:
        self.farm_os_dir = Path(farm_os_dir)
        self.skills_dir = self.farm_os_dir / "skills"
        self.memory_dir = self.farm_os_dir / "memory"
        self._index: dict[str, SkillMetadata] = {}
        self._body_cache: dict[str, LoadedSkill] = {}

    def load_index(self) -> dict[str, SkillMetadata]:
        """Parse and validate YAML frontmatter only (~100 tokens/skill) without retaining bodies."""
        self._index.clear()
        if not self.skills_dir.is_dir():
            return {}
        for skill_file in sorted(self.skills_dir.glob("*/SKILL.md")):
            dir_name = skill_file.parent.name
            raw = skill_file.read_text(encoding="utf-8")
            meta, _ = _split_frontmatter(raw)
            name = meta.get("name")
            description = meta.get("description")
            if not isinstance(name, str) or not (1 <= len(name) <= 64) or not SKILL_NAME_RE.match(name):
                raise SkillValidationError(
                    f"{skill_file}: invalid skill name '{name}' (must match ^[a-z0-9]+(-[a-z0-9]+)*$, 1-64 chars)"
                )
            if name != dir_name:
                raise SkillValidationError(
                    f"{skill_file}: frontmatter name '{name}' does not match directory '{dir_name}'"
                )
            if not isinstance(description, str) or not (1 <= len(description.strip()) <= 1024):
                raise SkillValidationError(
                    f"{skill_file}: description must be 1-1024 characters"
                )
            approx_tokens = _estimate_tokens(f"{name}: {description}")
            self._index[name] = SkillMetadata(
                name=name,
                description=description.strip(),
                path=skill_file,
                approx_meta_tokens=approx_tokens,
            )
        return dict(self._index)

    def get_index(self) -> dict[str, SkillMetadata]:
        if not self._index:
            self.load_index()
        return dict(self._index)

    def activate_skill(self, skill_name: str) -> LoadedSkill:
        """Lazy-load full SKILL.md body (<5,000 tokens) on activation."""
        if not self._index:
            self.load_index()
        if skill_name not in self._index:
            raise KeyError(f"Unknown skill '{skill_name}'")
        if skill_name in self._body_cache:
            return self._body_cache[skill_name]
        meta = self._index[skill_name]
        raw = meta.path.read_text(encoding="utf-8")
        _, body = _split_frontmatter(raw)
        body_tokens = _estimate_tokens(body)
        if body_tokens >= 5000:
            raise SkillValidationError(
                f"Skill '{skill_name}' body exceeds 5,000 token budget ({body_tokens} tokens)"
            )
        loaded = LoadedSkill(metadata=meta, body=body, approx_body_tokens=body_tokens)
        self._body_cache[skill_name] = loaded
        return loaded

    def resolve_memory_entries(self, topic_keyword: str | None = None) -> list[dict[str, Any]]:
        """Read dated vault memory notes sorted newest-first (recency gate: newest entry wins)."""
        entries: list[dict[str, Any]] = []
        if not self.memory_dir.is_dir():
            return entries
        for md_file in self.memory_dir.glob("*/*.md"):
            match = DATE_PREFIX_RE.match(md_file.name)
            entry_date = match.group(1) if match else "1970-01-01"
            content = md_file.read_text(encoding="utf-8")
            if topic_keyword and topic_keyword.lower() not in content.lower():
                continue
            entries.append(
                {
                    "date": entry_date,
                    "category": md_file.parent.name,
                    "path": str(md_file),
                    "content": content,
                }
            )
        entries.sort(key=lambda e: (e["date"], e["path"]), reverse=True)
        return entries

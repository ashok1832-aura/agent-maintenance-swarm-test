"""buildspec STEP 2: merge the per-agent YAML files into one ``src/config/agent-config.yaml``.

The scaffolder writes one file per agent when it creates the repo::

    config/yaml-config/root_agent.yaml          the root agent; its tool_agents list holds
                                                references: [{config_path: tool_agents/a.yaml}]
    config/yaml-config/tool_agents/<name>.yaml  one sub-agent each

This step replaces each ``config_path`` reference with that file's content (recursively, for
nested sub-agents) and writes the result. ``agent.py`` and ``agent_deploy.py`` read only the
merged file.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from src.config.config_reader import load_yaml
from src.utils.log_helper import get_logger

logger = get_logger(__name__)


def _resolve_tool_agents(
    tool_agents: list[dict[str, Any]], base_dir: Path, visited: set[str]
) -> list[dict[str, Any]]:
    """Replace every ``{config_path: ...}`` entry with the content of that file."""
    resolved: list[dict[str, Any]] = []
    for entry in tool_agents:
        if "config_path" not in entry:  # already inline
            resolved.append(entry)
            continue
        path = base_dir / entry["config_path"]
        canonical = str(path.resolve())
        if canonical in visited:
            raise ValueError(f"Circular tool_agent reference detected: {path}")
        agent = load_yaml(path)
        logger.info("✅ Loaded sub-agent config: %s", path)
        if "tool_agents" in agent:
            agent["tool_agents"] = _resolve_tool_agents(
                agent["tool_agents"], path.parent, visited | {canonical}
            )
        resolved.append(agent)
    return resolved


def merge_agent_config(
    root_config_path: str | Path = "config/yaml-config/root_agent.yaml",
    tool_agents_dir: str | Path = "config/yaml-config/tool_agents",
    output_path: str | Path = "src/config/agent-config.yaml",
) -> Path:
    """Write the merged config to *output_path* and return that path."""
    config = load_yaml(root_config_path)
    logger.info("✅ Loaded root agent config: %s", root_config_path)
    root_block = next(iter(config.values()), None)
    if isinstance(root_block, dict) and "tool_agents" in root_block:
        # config_path values are relative to the folder above tool_agents/, not to root_agent.yaml
        root_block["tool_agents"] = _resolve_tool_agents(
            root_block["tool_agents"], Path(tool_agents_dir).parent, set()
        )

    out = Path(output_path)
    if out.exists():
        logger.warning("⚠️ Output file already exists and will be overwritten: %s", out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as fh:
        fh.write("# generated — do not edit\n")
        yaml.dump(config, fh, default_flow_style=False, allow_unicode=True, sort_keys=False)
    logger.info("✅ Generated merged agent config: %s", out)
    return out


if __name__ == "__main__":
    merge_agent_config()

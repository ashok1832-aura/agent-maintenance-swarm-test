"""Unit tests for src/config/agent_config_generator.py."""

from pathlib import Path

import pytest
import yaml

from src.config.agent_config_generator import merge_agent_config


def _write_yaml(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        yaml.dump(data, fh, allow_unicode=True)


@pytest.fixture
def root_config(tmp_path: Path) -> Path:
    root = tmp_path / "config" / "yaml-config" / "root_agent.yaml"
    _write_yaml(
        root,
        {
            "root_agent": {
                "agent_type": "Agent",
                "name": "orchestrator",
                "tool_agents": [
                    {"config_path": "tool_agents/agent_a.yaml"},
                    {"config_path": "tool_agents/agent_b.yaml"},
                ],
            }
        },
    )
    _write_yaml(
        tmp_path / "config" / "yaml-config" / "tool_agents" / "agent_a.yaml",
        {"agent_type": "Agent", "name": "agent_a", "description": "A"},
    )
    _write_yaml(
        tmp_path / "config" / "yaml-config" / "tool_agents" / "agent_b.yaml",
        {"agent_type": "Agent", "name": "agent_b", "description": "B"},
    )
    return root


def _tool_agents_dir(root_config: Path) -> Path:
    """The tool_agents dir sitting beside *root_config*.

    ``merge_agent_config`` resolves each ``config_path`` against this directory's
    parent, so it must be passed explicitly in tests that build their own tree
    under tmp_path — otherwise the repo's real config/ dir is used.
    """
    return root_config.parent / "tool_agents"


class TestGenerate:
    def test_missing_root_config_raises(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            merge_agent_config(root_config_path=tmp_path / "nonexistent.yaml")

    def test_missing_tool_agent_file_raises(self, tmp_path: Path) -> None:
        root = tmp_path / "root.yaml"
        _write_yaml(
            root,
            {
                "root_agent": {
                    "name": "orchestrator",
                    "tool_agents": [{"config_path": "tool_agents/missing.yaml"}],
                }
            },
        )
        with pytest.raises(FileNotFoundError):
            merge_agent_config(
                root_config_path=root,
                tool_agents_dir=_tool_agents_dir(root),
                output_path=tmp_path / "out.yaml",
            )

    def test_circular_reference_raises(self, tmp_path: Path) -> None:
        root = tmp_path / "root.yaml"
        _write_yaml(
            root,
            {
                "root_agent": {
                    "name": "orchestrator",
                    "tool_agents": [{"config_path": "loop.yaml"}],
                }
            },
        )
        _write_yaml(
            tmp_path / "loop.yaml",
            {"name": "looper", "tool_agents": [{"config_path": "loop.yaml"}]},
        )
        with pytest.raises(ValueError, match="Circular tool_agent reference"):
            merge_agent_config(
                root_config_path=root,
                tool_agents_dir=_tool_agents_dir(root),
                output_path=tmp_path / "out.yaml",
            )

    def test_merge_output_shape(self, root_config: Path, tmp_path: Path) -> None:
        out_path = tmp_path / "merged.yaml"
        result_path = merge_agent_config(
            root_config_path=root_config,
            tool_agents_dir=_tool_agents_dir(root_config),
            output_path=out_path,
        )

        assert result_path == out_path
        assert out_path.exists()

        merged = yaml.safe_load(out_path.read_text(encoding="utf-8"))
        agent = merged["root_agent"]
        assert agent["name"] == "orchestrator"
        assert len(agent["tool_agents"]) == 2
        assert agent["tool_agents"][0]["name"] == "agent_a"
        assert agent["tool_agents"][1]["name"] == "agent_b"

    def test_generated_header_written(self, root_config: Path, tmp_path: Path) -> None:
        out_path = tmp_path / "merged.yaml"
        merge_agent_config(
            root_config_path=root_config,
            tool_agents_dir=_tool_agents_dir(root_config),
            output_path=out_path,
        )
        assert out_path.read_text(encoding="utf-8").startswith("# generated — do not edit\n")

    def test_output_overwrite_warns(
        self, root_config: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        out_path = tmp_path / "merged.yaml"
        tool_agents_dir = _tool_agents_dir(root_config)
        merge_agent_config(
            root_config_path=root_config,
            tool_agents_dir=tool_agents_dir,
            output_path=out_path,
        )
        with caplog.at_level("WARNING"):
            merge_agent_config(
                root_config_path=root_config,
                tool_agents_dir=tool_agents_dir,
                output_path=out_path,
            )
        assert any("already exists" in message for message in caplog.messages)

    def test_inlined_tool_agents_pass_through(self, tmp_path: Path) -> None:
        """The scaffolder renders `config_path` references (covered above), but an agent written
        inline — by hand, or by a template whose render.yaml has no for_each — must be carried
        through untouched rather than dropped.
        """
        root = tmp_path / "root.yaml"
        _write_yaml(
            root,
            {"root_agent": {"name": "orchestrator", "tool_agents": [{"name": "agent_a"}]}},
        )
        out_path = tmp_path / "out.yaml"

        merge_agent_config(root_config_path=root, output_path=out_path)

        merged = yaml.safe_load(out_path.read_text(encoding="utf-8"))
        assert merged["root_agent"]["tool_agents"] == [{"name": "agent_a"}]

    def test_no_tool_agents_key_passes_through(self, tmp_path: Path) -> None:
        root = tmp_path / "root.yaml"
        _write_yaml(root, {"root_agent": {"name": "solo"}})
        out_path = tmp_path / "out.yaml"
        merge_agent_config(root_config_path=root, output_path=out_path)
        merged = yaml.safe_load(out_path.read_text(encoding="utf-8"))
        assert merged["root_agent"]["name"] == "solo"
        assert "tool_agents" not in merged["root_agent"]

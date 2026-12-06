"""The composition root loads the provided knowledge base for the agent; a broken folder stops
startup with a labelled message (PRD 004 error matrix)."""

import pytest

from intake_agent.channels import ScriptedChannel
from intake_agent.config import Settings, default_knowledge_dir
from intake_agent.factory import StartupError, open_session_runner
from intake_agent.knowledge import KnowledgeBaseError


async def test_the_session_runner_answers_from_the_provided_knowledge_base_by_default(tmp_path):
    settings = Settings(use_fakes=True, data_dir=tmp_path)
    assert settings.knowledge_dir.name == "knowledge_base"  # the repository's folder

    async with open_session_runner(settings) as runner:
        record = await runner.run(ScriptedChannel(["Can I cancel my order?"]))

    assert [lookup.article_ids[0] for lookup in record.kb_lookups] == ["order-changes"]


async def test_a_missing_knowledge_folder_stops_startup_naming_the_setting(tmp_path):
    settings = Settings(use_fakes=True, data_dir=tmp_path, knowledge_dir=tmp_path / "nowhere")

    with pytest.raises(StartupError, match="INTAKE_KNOWLEDGE_DIR") as raised:
        async with open_session_runner(settings):
            pass

    assert isinstance(raised.value.cause, KnowledgeBaseError)


async def test_a_broken_article_stops_startup_naming_the_file(tmp_path):
    folder = tmp_path / "kb"
    folder.mkdir()
    (folder / "refunds.md").write_text("# Refunds\n\nNo front matter.\n", encoding="utf-8")
    settings = Settings(use_fakes=True, data_dir=tmp_path, knowledge_dir=folder)

    with pytest.raises(StartupError, match=r"refunds\.md: no front matter"):
        async with open_session_runner(settings):
            pass


def test_the_default_knowledge_folder_is_the_first_root_that_has_one(tmp_path):
    """Run from the repository, the folder sits next to `src/`; on Vercel the package may be
    installed elsewhere, and the function's working directory (the bundle root) has it."""
    installed, bundle = tmp_path / "site-packages", tmp_path / "task"
    (bundle / "knowledge_base").mkdir(parents=True)

    assert default_knowledge_dir([installed, bundle]) == bundle / "knowledge_base"
    # Neither has it: the first, so the startup error names where it was expected.
    assert default_knowledge_dir([installed, tmp_path]) == installed / "knowledge_base"

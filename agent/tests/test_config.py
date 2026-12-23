from pathlib import Path

import pydantic
import pytest

from voca.config import (
    DecisionConfig,
    DelegationAgent,
    Settings,
    ToolsConfig,
    default_root,
)
from voca.conversation.approval_stream import Thresholds

EXAMPLE = Path(__file__).resolve().parents[2] / "config.example.toml"


def write_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    monkeypatch.setenv("VOCA_CONFIG", str(path))
    return path


def test_defaults_without_file(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings()
    assert settings.agent_port == 8084
    assert settings.state_dir.name == ".local"
    assert settings.instructions_dir == Path.home() / ".voca" / "instructions"
    agent = settings.agent
    assert agent.tts_voice == "clone-perf"
    assert agent.tts_sample_rate == 24000
    assert settings.tts_url == "http://127.0.0.1:8085/v1"
    assert settings.audio_url == "http://127.0.0.1:8082/v1"
    assert agent.vad_min_silence == 0.3
    assert agent.interruption_min_duration == 0.5
    assert agent.interruption_min_words == 0
    assert agent.aec_warmup == 3.0
    assert agent.endpointing_min_delay == 0.2
    assert agent.preemptive_generation is True
    model = settings.model
    assert model.thinking_budget == 128
    assert model.context_tokens == 16384
    assert model.temperature is None
    assert model.top_k is None
    assert model.top_p is None
    assert model.repeat_penalty is None
    assert settings.trim_to_tokens() == 6553
    assert settings.trim_at_tokens() == 13926
    assert settings.session.path == Path.home() / ".voca" / "sessions.sqlite3"
    assert settings.memory.path == Path.home() / ".voca" / "memory.md"
    assert settings.compression.model.url == "https://litellm.priney.com/v1"
    assert settings.litellm_key is None
    assert settings.delegation.path == Path.home() / ".voca" / "tasks.sqlite3"
    assert settings.delegation.run_timeout == 900
    assert settings.hermes_url == ""
    assert settings.hermes_key is None
    monkeypatch.setenv("VOCA_AGENT_PORT", "9999")
    assert Settings().agent_port == 9999
    monkeypatch.setenv("VOCA_INSTRUCTIONS_DIR", "~/x")
    assert Settings().instructions_dir == Path.home() / "x"


def test_memory_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOCA_MEMORY__PATH", "~/m.md")
    assert Settings().memory.path == Path.home() / "m.md"
    monkeypatch.delenv("VOCA_MEMORY__PATH")
    write_config(tmp_path, monkeypatch, '[memory]\npath = "/tmp/x.md"\n')
    assert Settings().memory.path == Path("/tmp/x.md")
    write_config(tmp_path, monkeypatch, "[memory]\nunknown = 1\n")
    with pytest.raises(ValueError):
        Settings()


def test_memory_extraction_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    memory = Settings().memory
    assert memory.every_turns == 10
    assert memory.max_chars == 2200
    assert memory.model.url == "https://litellm.priney.com/v1"
    assert memory.model.model == "glm-5.3-flash"
    assert memory.model.timeout_s == 60
    monkeypatch.setenv("VOCA_MEMORY__EVERY_TURNS", "3")
    monkeypatch.setenv("VOCA_MEMORY__MODEL__TIMEOUT_S", "9")
    memory = Settings().memory
    assert memory.every_turns == 3
    assert memory.model.timeout_s == 9
    monkeypatch.delenv("VOCA_MEMORY__EVERY_TURNS")
    monkeypatch.delenv("VOCA_MEMORY__MODEL__TIMEOUT_S")
    write_config(tmp_path, monkeypatch, "[memory]\nevery_turns = 0\n")
    assert Settings().memory.every_turns == 0
    for text in (
        "[memory]\nevery_turns = -1\n",
        "[memory]\nmax_chars = 0\n",
        "[memory]\ninterval_hours = 1\n",
        '[memory.model]\napi_key = "x"\n',
    ):
        write_config(tmp_path, monkeypatch, text)
        with pytest.raises(pydantic.ValidationError):
            Settings()


def test_skills_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    skills = Settings().skills
    assert skills.max_description_chars == 200
    assert skills.max_body_chars == 4000
    assert skills.max_listed == 20
    monkeypatch.setenv("VOCA_SKILLS__MAX_LISTED", "5")
    assert Settings().skills.max_listed == 5
    monkeypatch.delenv("VOCA_SKILLS__MAX_LISTED")
    write_config(tmp_path, monkeypatch, "[skills]\nmax_body_chars = 100\n")
    assert Settings().skills.max_body_chars == 100
    for text in ("[skills]\nmax_listed = 0\n", "[skills]\nunknown = 1\n"):
        write_config(tmp_path, monkeypatch, text)
        with pytest.raises(ValueError):
            Settings()


def test_skills_model_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    skills = Settings().skills
    assert skills.context_items == 20
    assert skills.model.model == "glm-5.3-flash"
    assert skills.model.timeout_s == 60
    assert skills.model.url == "https://litellm.priney.com/v1"
    monkeypatch.setenv("VOCA_SKILLS__MODEL__TIMEOUT_S", "9")
    assert Settings().skills.model.timeout_s == 9
    monkeypatch.delenv("VOCA_SKILLS__MODEL__TIMEOUT_S")
    monkeypatch.setenv("VOCA_SKILLS__CONTEXT_ITEMS", "5")
    assert Settings().skills.context_items == 5
    monkeypatch.delenv("VOCA_SKILLS__CONTEXT_ITEMS")
    for text in ("[skills]\ncontext_items = 0\n", "[skills.model]\nunknown = 1\n"):
        write_config(tmp_path, monkeypatch, text)
        with pytest.raises(ValueError):
            Settings()
    criteria = DecisionConfig().sorter_route_criteria
    assert "скиллы" not in DecisionConfig().sorter_route_instructions
    assert "команды о скиллах агента" in criteria["quick"]
    assert "посмотреть коммиты или код" in criteria["work"]
    assert "заняться PR" in criteria["work"]


def test_file_overrides_defaults_env_overrides_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_config(
        tmp_path,
        monkeypatch,
        "[compression]\nthreshold = 0.5\ntrim_to = 0.3\n"
        '[agent]\ntts_voice = "M1"\n'
        "[compression.model]\ntimeout_s = 9\n",
    )
    settings = Settings()
    assert settings.compression.threshold == 0.5
    assert settings.compression.trim_to == 0.3
    assert settings.agent.tts_voice == "M1"
    assert settings.compression.model.timeout_s == 9
    monkeypatch.setenv("VOCA_COMPRESSION__THRESHOLD", "0.08")
    settings = Settings()
    assert settings.compression.threshold == 0.08
    assert settings.compression.trim_to == 0.3
    assert Settings(compression={"threshold": 0.07}).compression.threshold == 0.07


def test_key_only_from_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOCA_LITELLM_KEY", "abc")
    key = Settings().litellm_key
    assert key is not None
    assert key.get_secret_value() == "abc"
    monkeypatch.setenv("VOCA_LITELLM_KEY", "")
    assert Settings().litellm_key is None
    monkeypatch.delenv("VOCA_LITELLM_KEY")
    write_config(tmp_path, monkeypatch, '[compression.model]\napi_key = "x"\n')
    with pytest.raises(pydantic.ValidationError):
        Settings()
    write_config(tmp_path, monkeypatch, 'api_key = "x"\n')
    with pytest.raises(pydantic.ValidationError):
        Settings()
    write_config(tmp_path, monkeypatch, 'litellm_key = "x"\n')
    with pytest.raises(ValueError, match="VOCA_LITELLM_KEY"):
        Settings()


def test_delegation_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOCA_DELEGATION__RUN_TIMEOUT", "20")
    assert Settings().delegation.run_timeout == 20
    monkeypatch.setenv("VOCA_DELEGATION__PATH", "~/t.sqlite3")
    assert Settings().delegation.path == Path.home() / "t.sqlite3"
    monkeypatch.delenv("VOCA_DELEGATION__RUN_TIMEOUT")
    monkeypatch.delenv("VOCA_DELEGATION__PATH")
    write_config(tmp_path, monkeypatch, "[delegation]\nrun_timeout = 0\n")
    with pytest.raises(ValueError):
        Settings()
    write_config(tmp_path, monkeypatch, "[delegation]\nunknown = 1\n")
    with pytest.raises(pydantic.ValidationError):
        Settings()
    monkeypatch.delenv("VOCA_CONFIG")
    assert Settings().delegation.approval_timeout_s == 300
    assert Settings().delegation.approval_reminder_s == 60
    write_config(tmp_path, monkeypatch, "[delegation]\napproval_reminder_s = 300\n")
    with pytest.raises(pydantic.ValidationError):
        Settings()
    monkeypatch.delenv("VOCA_CONFIG")
    assert Settings().delegation.answer_timeout_s == 300
    monkeypatch.setenv("VOCA_DELEGATION__ANSWER_TIMEOUT_S", "30")
    assert Settings().delegation.answer_timeout_s == 30
    monkeypatch.delenv("VOCA_DELEGATION__ANSWER_TIMEOUT_S")
    write_config(tmp_path, monkeypatch, "[delegation]\nanswer_timeout_s = 0\n")
    with pytest.raises(pydantic.ValidationError):
        Settings()


def test_hermes_key_only_from_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VOCA_HERMES_KEY", "abc")
    key = Settings().hermes_key
    assert key is not None
    assert key.get_secret_value() == "abc"
    monkeypatch.setenv("VOCA_HERMES_KEY", "")
    assert Settings().hermes_key is None
    monkeypatch.delenv("VOCA_HERMES_KEY")
    monkeypatch.setenv("VOCA_HERMES_URL", "https://h.example")
    assert Settings().hermes_url == "https://h.example"
    monkeypatch.delenv("VOCA_HERMES_URL")
    write_config(tmp_path, monkeypatch, 'hermes_key = "x"\n')
    with pytest.raises(ValueError, match="VOCA_HERMES_KEY"):
        Settings()


def test_delegation_agents_default(monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings().delegation_agents() == []
    monkeypatch.setenv("VOCA_HERMES_URL", "https://h.example/")
    assert Settings().delegation_agents() == [
        DelegationAgent(
            name="hermes",
            card_url="https://h.example/.well-known/agent-card.json",
            token_env="VOCA_HERMES_KEY",
            url="https://h.example/a2a",
        )
    ]


AGENTS = """
[[delegation.agents]]
name = "hermes"
card_url = "https://h.example/.well-known/agent-card.json"
token_env = "VOCA_HERMES_KEY"

[[delegation.agents]]
name = "mypi"
card_url = "https://m.example/.well-known/agent-card.json"
token_env = "VOCA_MYPI_A2A_KEY"
url = "https://m.example/a2a"
"""


def test_delegation_agents_from_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VOCA_HERMES_URL", "https://other.example")
    write_config(tmp_path, monkeypatch, AGENTS)
    agents = Settings().delegation_agents()
    assert [(agent.name, agent.token_env, agent.url) for agent in agents] == [
        ("hermes", "VOCA_HERMES_KEY", ""),
        ("mypi", "VOCA_MYPI_A2A_KEY", "https://m.example/a2a"),
    ]
    for text in (
        AGENTS.replace('"mypi"', '"hermes"'),
        AGENTS.replace('url = "https://m.example/a2a"', 'token = "x"'),
        AGENTS.replace('"mypi"', '"Bad"'),
        AGENTS.replace('"VOCA_MYPI_A2A_KEY"', '"lower"'),
        AGENTS.replace(
            'card_url = "https://m.example/.well-known/agent-card.json"',
            'card_url = ""',
        ),
    ):
        write_config(tmp_path, monkeypatch, text)
        with pytest.raises(ValueError):
            Settings()
    write_config(tmp_path, monkeypatch, AGENTS.replace('"mypi"', '"hermes"'))
    with pytest.raises(ValueError, match="имя повторяется: hermes"):
        Settings()


def test_invalid_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for text in (
        "[compression\n",
        "[compression]\nhard_limit = 0.3\n",
        "[compression]\ntrim_to = 0\n",
        "[compression]\nhard_limit = 1.0\n",
        "[compression]\nthreshold = 0.85\n",
        '[compression]\ndaily_at = "25:00"\n',
    ):
        write_config(tmp_path, monkeypatch, text)
        with pytest.raises(ValueError):
            Settings()
    write_config(tmp_path, monkeypatch, '[compression]\ndaily_at = ""\n')
    assert Settings().compression.daily_at == ""
    write_config(tmp_path, monkeypatch, "[compression]\nthreshold = 0\n")
    assert Settings().compression.threshold == 0


def test_example_config_is_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    defaults = Settings().model_dump()
    monkeypatch.setenv("VOCA_CONFIG", str(EXAMPLE))
    assert EXAMPLE.is_file()
    assert Settings().model_dump() == defaults


def test_approval_section_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    section = "approval"
    write_config(tmp_path, monkeypatch, f'[{section}]\nconfirm = ["Да"]\n')
    with pytest.raises(pydantic.ValidationError):
        Settings()


def test_decision_defaults() -> None:
    decision = Settings().decision
    assert decision.enabled is True
    assert decision.url == "http://127.0.0.1:8086"
    assert decision.model == "d1-2B"
    assert decision.timeout_s == 1.5
    assert decision.thresholds() == Thresholds(0.45, 0.50, 0.59)
    prompt = decision.sorter_prompt()
    assert prompt.read_instructions == decision.sorter_read_instructions
    assert set(prompt.read_criteria) == {"read", "other"}
    assert prompt.stream_instructions == decision.sorter_stream_instructions
    assert set(prompt.stream_criteria) == {
        "approve",
        "deny",
        "next",
        "repeat",
        "ask",
        "exit",
        "other",
    }
    assert prompt.call_instructions == decision.sorter_call_instructions
    assert set(prompt.call_criteria) == {"call", "other"}


def test_decision_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOCA_DECISION__URL", "http://127.0.0.1:9999")
    monkeypatch.setenv("VOCA_DECISION__ENABLED", "false")
    monkeypatch.setenv("VOCA_DECISION__THRESHOLD_HIGH", "0.9")
    decision = Settings().decision
    assert decision.url == "http://127.0.0.1:9999"
    assert decision.enabled is False
    assert decision.thresholds().high == 0.9


@pytest.mark.parametrize(
    "text",
    [
        '[decision.sorter_answer_criteria]\napprove = "a"\n',
        '[decision]\nsorter_target_request = "запрос {n}"\n',
        '[decision.sorter_read_criteria]\nread = "r"\n',
        '[decision.sorter_read_criteria]\nread = "r"\nother = " "\n',
        (
            '[decision.sorter_stream_criteria]\napprove = "a"\ndeny = "d"\n'
            'next = "n"\nrepeat = "r"\nask = "q"\nother = "o"\n'
        ),
        '[decision]\nsorter_stream_instructions = ""\n',
        "[decision]\nthreshold_high = 0\n",
        "[decision]\nthreshold_deny = 0.5\n",
        "[decision]\nthreshold_low = 1.5\n",
        '[decision]\ninstructions = "x"\n',
        "[decision]\nthreshold = 0.6\n",
        "[decision]\nextra_threshold = 0.5\n",
        '[decision]\nurl = ""\n',
        '[decision]\nmodel = ""\n',
        '[decision]\nextra = "x"\n',
        "[decision]\ntimeout_s = 0\n",
    ],
)
def test_decision_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    write_config(tmp_path, monkeypatch, text)
    with pytest.raises(pydantic.ValidationError):
        Settings()


@pytest.mark.parametrize(
    "text",
    [
        (
            '[decision.sorter_route_criteria]\nwork = "w"\nquick = "q"\n'
            'talk = "t"\nsteer = "s"\n'
        ),
        (
            '[decision.sorter_route_criteria]\nwork = "w"\nquick = "q"\n'
            'talk = "t"\nsteer = "s"\nend = "e"\nother = "o"\n'
        ),
        (
            '[decision.sorter_route_criteria]\nwork = "w"\nquick = " "\n'
            'talk = "t"\nsteer = "s"\nend = "e"\n'
        ),
        '[decision]\nsorter_route_instructions = ""\n',
        "[decision]\nroute_threshold = 0\n",
        "[decision]\nroute_threshold = 1.5\n",
    ],
)
def test_route_criteria_must_be_complete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    decision = Settings().decision
    prompt = decision.sorter_prompt()
    assert prompt.route_instructions == decision.sorter_route_instructions
    assert prompt.route_criteria == decision.sorter_route_criteria
    assert list(decision.sorter_route_criteria) == [
        "work",
        "quick",
        "talk",
        "steer",
        "end",
    ]
    write_config(tmp_path, monkeypatch, text)
    with pytest.raises(pydantic.ValidationError):
        Settings()


@pytest.mark.parametrize(
    "text",
    [
        '[decision.sorter_answer_criteria]\nanswer = "a"\n',
        '[decision.sorter_answer_criteria]\nanswer = "a"\nother = "o"\n',
        (
            '[decision.sorter_answer_criteria]\nanswer = "a"\nask = "q"\nother = "o"\n'
            'more = "m"\n'
        ),
        '[decision.sorter_answer_criteria]\nanswer = "a"\nask = "q"\nother = " "\n',
        '[decision]\nsorter_answer_instructions = ""\n',
        "[decision]\nanswer_threshold = 0\n",
        "[decision]\nanswer_threshold = 1.5\n",
        "[decision]\nanswer_check_low = 0\n",
        "[decision]\nanswer_check_low = 0.8\n",
    ],
)
def test_answer_criteria_must_be_complete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    decision = Settings().decision
    prompt = decision.sorter_prompt()
    assert prompt.answer_instructions == decision.sorter_answer_instructions
    assert prompt.answer_criteria == decision.sorter_answer_criteria
    assert list(decision.sorter_answer_criteria) == ["answer", "ask", "other"]
    assert decision.answer_check_low == 0.3
    write_config(tmp_path, monkeypatch, text)
    with pytest.raises(pydantic.ValidationError):
        Settings()


@pytest.mark.parametrize(
    "text",
    [
        '[decision.sorter_call_criteria]\ncall = "c"\n',
        '[decision.sorter_call_criteria]\ncall = "c"\nother = "o"\nmore = "m"\n',
        '[decision.sorter_call_criteria]\ncall = "c"\nother = " "\n',
        '[decision]\nsorter_call_instructions = ""\n',
    ],
)
def test_call_criteria_must_be_complete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    decision = Settings().decision
    prompt = decision.sorter_prompt()
    assert prompt.call_instructions == decision.sorter_call_instructions
    assert prompt.call_criteria == decision.sorter_call_criteria
    assert list(decision.sorter_call_criteria) == ["call", "other"]
    write_config(tmp_path, monkeypatch, text)
    with pytest.raises(pydantic.ValidationError):
        Settings()


def test_agent_turn_defaults() -> None:
    agent = Settings().agent
    assert agent.glue_window_s == 3.0
    assert agent.action_silence_s == 0.5
    assert agent.event_silence_s == 1.5


def test_sorter_defaults() -> None:
    decision = Settings().decision
    assert decision.sorter_instructions == (
        "Ассистент разговаривает с пользователем голосом. В состоянии — последняя "
        "фраза ассистента и фраза пользователя в виде распознанной речи. Что это за "
        "фраза пользователя?"
    )
    assert decision.sorter_criteria == {
        "noise": "шум, обрывок, поддакивание или междометие без смысла: "
        "«угу», «ага», «yeah», «okay», «ну»",
        "reply": "осмысленная реплика: ответ, вопрос, просьба или мысль",
    }
    assert decision.sorter_timeout_s == 0.3
    assert decision.sorter_keep_words == [
        "нет",
        "не",
        "ни",
        "стоп",
        "да",
        "давай",
        "хватит",
        "стой",
        "подожди",
        "подождите",
        "погоди",
        "замолчи",
        "замолчите",
        "достаточно",
        "тихо",
    ]
    assert decision.sorter_max_words == 4
    assert decision.sorter_min_words == 2
    prompt = decision.sorter_prompt()
    assert prompt.keep_words == frozenset(
        {
            "нет",
            "не",
            "ни",
            "стоп",
            "да",
            "давай",
            "хватит",
            "стой",
            "подожди",
            "подождите",
            "погоди",
            "замолчи",
            "замолчите",
            "достаточно",
            "тихо",
        }
    )
    assert prompt.instructions == decision.sorter_instructions
    assert prompt.criteria == decision.sorter_criteria
    assert (prompt.max_words, prompt.min_words) == (4, 2)


def test_sorter_keep_words_normalized(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOCA_DECISION__SORTER_KEEP_WORDS", '["Ещё", "НЕТ"]')
    assert Settings().decision.sorter_prompt().keep_words == frozenset({"еще", "нет"})


@pytest.mark.parametrize(
    "text",
    [
        '[decision.sorter_criteria]\nnoise = "n"\n',
        '[decision.sorter_criteria]\nnoise = "n"\nreply = "r"\nother = "o"\n',
        '[decision.sorter_criteria]\nnoise = " "\nreply = "r"\n',
        '[decision]\nsorter_instructions = ""\n',
        '[decision]\nsorter_keep_words = ["не надо"]\n',
        "[decision]\nsorter_keep_words = []\n",
        "[decision]\nsorter_timeout_s = 0\n",
        "[decision]\nsorter_max_words = 0\n",
        "[decision]\nsorter_min_words = 0\n",
    ],
)
def test_sorter_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    write_config(tmp_path, monkeypatch, text)
    with pytest.raises(pydantic.ValidationError):
        Settings()


def test_models_defaults() -> None:
    models = Settings().models
    assert models.root == default_root()
    assert (models.root / "scripts" / "up.sh").is_file()
    assert models.load_words == ["загрузи", "загрузить", "загрузись", "проснись"]
    assert models.words() == frozenset(
        {"загрузи", "загрузить", "загрузись", "проснись"}
    )


def test_models_words_lowercase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_config(tmp_path, monkeypatch, '[models]\nload_words = ["Ещё", "ПРОСНИСЬ"]\n')
    assert Settings().models.words() == frozenset({"еще", "проснись"})


def test_models_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOCA_MODELS__ROOT", "/tmp/x")
    assert Settings().models.root == Path("/tmp/x")


@pytest.mark.parametrize(
    "text",
    [
        "[models]\nload_words = []\n",
        '[models]\nload_words = ["два слова"]\n',
        '[models]\nextra = "x"\n',
    ],
)
def test_models_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    write_config(tmp_path, monkeypatch, text)
    with pytest.raises(ValueError):
        Settings()


def test_activation_defaults() -> None:
    activation = Settings().activation
    assert activation.enabled is False
    assert activation.names == ["джарвис", "jarvis"]
    assert activation.words() == frozenset({"джарвис", "jarvis"})
    assert activation.stop_words() == frozenset(
        {
            ("отбой",),
            ("спасибо", "все"),
            ("все",),
            ("все", "пока"),
            ("пока",),
            ("жди", "обращения"),
            ("ждать", "обращения"),
            ("хватит",),
            ("на", "сегодня", "все"),
            ("все", "хватит"),
            ("хватит", "на", "сегодня"),
            ("на", "сегодня", "хватит"),
            ("мы", "закончили"),
            ("закончили",),
        }
    )
    assert activation.idle_s == 30.0
    assert activation.call_timeout_s == 1.5
    assert activation.call_threshold == 0.7
    assert activation.end_threshold == 0.85


def test_activation_words_lowercase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_config(tmp_path, monkeypatch, '[activation]\nnames = ["Вока", "VOCA"]\n')
    assert Settings().activation.words() == frozenset({"вока", "voca"})


@pytest.mark.parametrize(
    "text",
    [
        "[activation]\nnames = []\n",
        '[activation]\nnames = ["два слова"]\n',
        '[activation]\nstop_phrases = [" , "]\n',
        "[activation]\ncall_threshold = 1.5\n",
        "[activation]\nidle_s = 0\n",
        "[activation]\ncall_timeout_s = 0\n",
        "[activation]\nend_threshold = 0\n",
        '[activation]\nextra = "x"\n',
    ],
)
def test_activation_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    write_config(tmp_path, monkeypatch, text)
    with pytest.raises(ValueError):
        Settings()


def test_tools_off_by_default() -> None:
    assert Settings().tools is None


def test_tools_section(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_config(
        tmp_path,
        monkeypatch,
        "[tools]\n"
        'weather_city = "Город"\n'
        'firecrawl_key_file = "~/k"\n'
        'mypi_url = "http://mypi.example:8737"\n'
        'mypi_token_file = "~/t"\n'
        'mypi_inbox_to = "global"\n',
    )
    tools = Settings().tools
    assert tools is not None
    assert tools.weather_city == "Город"
    assert tools.firecrawl_key_file == Path.home() / "k"
    assert tools.mypi_url == "http://mypi.example:8737"
    assert tools.mypi_token_file == Path.home() / "t"
    assert tools.mypi_inbox_to == "global"
    assert tools.timeout_s == 8
    write_config(tmp_path, monkeypatch, "[tools]\n")
    assert Settings().tools == ToolsConfig()


def test_tools_keys_refused_in_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("firecrawl_key", "mypi_token"):
        write_config(tmp_path, monkeypatch, f'[tools]\n{name} = "x"\n')
        with pytest.raises(ValueError, match=f"{name}_file"):
            Settings()


def test_tools_timeout_positive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_config(tmp_path, monkeypatch, "[tools]\ntimeout_s = 0\n")
    with pytest.raises(pydantic.ValidationError):
        Settings()
    monkeypatch.delenv("VOCA_CONFIG")
    monkeypatch.setenv("VOCA_TOOLS__TIMEOUT_S", "3")
    tools = Settings().tools
    assert tools is not None
    assert tools.timeout_s == 3

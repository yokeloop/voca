import os
import re
from pathlib import Path
from typing import Any, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

from voca.conversation.approval_stream import Thresholds
from voca.conversation.verdict import (
    ANSWERS,
    CALLS,
    KINDS,
    MOVES,
    READS,
    ROUTES,
    SorterPrompt,
    words,
)

WORD = re.compile(r"^\w+$")
DAILY_AT = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def default_state_dir() -> Path:
    return Path(__file__).resolve().parents[3] / ".local"


def default_root() -> Path:
    return Path(__file__).resolve().parents[3]


def config_path() -> Path:
    return Path(os.environ.get("VOCA_CONFIG", "~/.voca/config.toml")).expanduser()


class ModelConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # equal to -c in scripts/llama.sh
    context_tokens: int = Field(default=16384, gt=0)
    thinking_budget: int = Field(default=128, ge=0)
    temperature: float | None = None
    top_k: int | None = None
    top_p: float | None = None
    repeat_penalty: float | None = None


class AgentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tts_voice: str = "clone-perf"
    tts_sample_rate: int = Field(default=24000, gt=0)
    vad_min_silence: float = 0.3
    interruption_min_duration: float = 0.5
    interruption_min_words: int = 0
    aec_warmup: float = 3.0
    endpointing_min_delay: float = 0.2
    preemptive_generation: bool = True
    glue_window_s: float = Field(default=3.0, gt=0)
    action_silence_s: float = Field(default=0.5, ge=0)
    event_silence_s: float = Field(default=1.5, ge=0)


class DecisionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    url: str = "http://127.0.0.1:8086"
    model: str = "d1-2B"
    timeout_s: float = Field(default=1.5, gt=0)
    sorter_instructions: str = (
        "Ассистент разговаривает с пользователем голосом. В состоянии — последняя "
        "фраза ассистента и фраза пользователя в виде распознанной речи. Что это за "
        "фраза пользователя?"
    )
    sorter_criteria: dict[str, str] = {
        "noise": "шум, обрывок, поддакивание или междометие без смысла: "
        "«угу», «ага», «yeah», «okay», «ну»",
        "reply": "осмысленная реплика: ответ, вопрос, просьба или мысль",
    }
    sorter_timeout_s: float = Field(default=0.3, gt=0)
    sorter_keep_words: list[str] = Field(
        default=[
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
        ],
        min_length=1,
    )
    sorter_max_words: int = Field(default=4, ge=1)
    sorter_min_words: int = Field(default=2, ge=1)
    sorter_read_instructions: str = (
        "Ассистент сообщил пользователю, что Hermes просит разрешения, и зачитывает "
        "запросы только по просьбе. Просит ли пользователь этой фразой зачитать "
        "уведомления?"
    )
    sorter_read_criteria: dict[str, str] = {
        "read": "просит зачитать уведомления или запросы Hermes, спрашивает, что "
        "просит Hermes: «зачитай уведомления», «что там просит Hermes?», "
        "«давай, зачитай»",
        "other": "говорит о другом: обычная реплика, вопрос или просьба не о "
        "запросах Hermes",
    }
    sorter_stream_instructions: str = (
        "Ассистент зачитал пользователю запрос Hermes на разрешение действия и "
        "спросил «Разрешить?». Что пользователь отвечает этой фразой? Вопрос или "
        "просьба о другом действии — не разрешение и не запрет."
    )
    sorter_stream_criteria: dict[str, str] = {
        "approve": "разрешает: да, давай, разрешаю, подтверждаю",
        "deny": "запрещает: нет, не надо, отклони",
        "next": "просит пропустить этот запрос и перейти к следующему",
        "repeat": "просит повторить запрос",
        "ask": "спрашивает о запросе: что именно будет сделано, зачем, опасно ли",
        "exit": "просит закончить с запросами и вернуться к разговору",
        "other": "говорит о другом и не отвечает на запрос",
    }
    sorter_route_instructions: str = (
        "Голосовой ассистент умеет сам быстро: погода, время, короткий поиск, задачи "
        "и входящие mypi, память о пользователе: запомнить, забыть, вспомнить, "
        "проверить запись, а также узнать статус уже запущенного поручения Hermes, "
        "передать ему сообщение или остановить его. Долгую работу (код, "
        "репозитории, файлы, серверы, логи, глубокое исследование, длинные тексты, "
        "планы) он поручает Hermes. Что нужно сделать по фразе пользователя?"
    )
    sorter_route_criteria: dict[str, str] = {
        "work": "поручить Hermes или агенту новую долгую работу (посмотреть коммиты "
        "или код, репозитории, заняться PR, зависимости, переводы, проверки на "
        "серверах), запустить агента",
        "quick": "быстрое действие самому (в том числе команды о скиллах агента: "
        "создать, поправить, удалить, перечислить скилл) или вопрос об уже "
        "запущенном поручении",
        "talk": "просто ответить словами",
        "steer": "поправка к поручению, которое Hermes уже выполняет: «пусть ещё "
        "и…», «скажи ему, чтобы…», «передай тому, что…»",
        "end": "пользователь заканчивает разговор, прощается или отпускает "
        "ассистента и больше ничего не просит: «отбой», «спасибо, всё», «пока», "
        "«можешь отдыхать», «больше ничего не надо», «на сегодня всё»; не конец: "
        "благодарность и сразу новая просьба («спасибо, а теперь погода»), «отбой "
        "тревоги», «всё понятно, а теперь…»",
    }
    route_threshold: float = Field(default=0.4, gt=0, le=1)
    sorter_answer_instructions: str = (
        "Hermes, выполняя поручение, задал пользователю вопрос; последняя "
        "фраза агента — этот вопрос, после него могут быть перечислены "
        "варианты ответа. Варианты — только подсказка: своё значение вместо "
        "них — тоже ответ. Что делает пользователь этой фразой?"
    )
    sorter_answer_criteria: dict[str, str] = {
        "answer": "отвечает на вопрос Hermes: выбирает вариант или даёт своё значение "
        "вместо вариантов — называет имя, название, цвет, текст или решение, "
        "соглашается, отказывается или просит пропустить, даже одним словом и с "
        "вопросительной интонацией без вопросительного слова: «третий», «давай "
        "жёлтый», «назови его сводка за неделю», «да, стирай», «не надо, оставь», "
        "«красный?»",
        "ask": "спрашивает о самом вопросе Hermes, а не отвечает: просит объяснить, "
        "уточнить, повторить, сравнить варианты или посоветовать, переспрашивает о "
        "варианте с вопросительным словом, сомневается или просит время подумать: «а "
        "для чего это?», «а какой красный?», «почему именно так?», «чем они "
        "отличаются?», «скажи ещё раз, что он спросил», «а ты бы что выбрал?», "
        "«секунду, я соображу»",
        "other": "говорит о другом, не о вопросе Hermes: «какая погода?», «запомни, "
        "что…», новая просьба: «поручи ему ещё…»",
    }
    answer_threshold: float = Field(default=0.7, gt=0, le=1)
    answer_check_low: float = Field(default=0.3, gt=0, le=1)
    sorter_call_instructions: str = (
        "Голосового ассистента зовут по имени; его имена — в состоянии, в строке "
        "«имя агента». Фраза пользователя распознана из речи, рядом могут говорить "
        "другие люди. Кому сказана фраза: самому ассистенту, которого позвали по "
        "имени, или другим людям, которые говорят об ассистенте или о проекте с тем "
        "же названием?"
    )
    sorter_call_criteria: dict[str, str] = {
        "call": "сказана ассистенту: имя — обращение к нему, как к собеседнику на "
        "«ты»: «<имя>, сделай…», «…, <имя>?», или фраза — одно имя",
        "other": "сказана не ассистенту: об ассистенте говорят в третьем лице "
        "(«<имя> тормозит», «<имя> ответит», «настраивал <имя>», «<имя> это "
        "кто?»); или в фразе нет имени из строки «имя агента», даже если это "
        "просьба или вопрос",
    }
    threshold_low: float = Field(default=0.45, gt=0, le=1)
    threshold_medium: float = Field(default=0.50, gt=0, le=1)
    threshold_high: float = Field(default=0.59, gt=0, le=1)

    @model_validator(mode="after")
    def complete(self) -> Self:
        if set(self.sorter_criteria) != set(KINDS):
            raise ValueError("decision.sorter_criteria: нужны " + ", ".join(KINDS))
        if set(self.sorter_read_criteria) != set(READS):
            raise ValueError("decision.sorter_read_criteria: нужны " + ", ".join(READS))
        if set(self.sorter_stream_criteria) != set(MOVES):
            raise ValueError(
                "decision.sorter_stream_criteria: нужны " + ", ".join(MOVES)
            )
        if set(self.sorter_route_criteria) != set(ROUTES):
            raise ValueError(
                "decision.sorter_route_criteria: нужны " + ", ".join(ROUTES)
            )
        if self.answer_check_low > self.answer_threshold:
            raise ValueError(
                "decision.answer_check_low: не больше decision.answer_threshold"
            )
        if set(self.sorter_answer_criteria) != set(ANSWERS):
            raise ValueError(
                "decision.sorter_answer_criteria: нужны " + ", ".join(ANSWERS)
            )
        if set(self.sorter_call_criteria) != set(CALLS):
            raise ValueError("decision.sorter_call_criteria: нужны " + ", ".join(CALLS))
        texts = {
            "url": self.url,
            "model": self.model,
            "sorter_instructions": self.sorter_instructions,
            **{
                f"sorter_criteria.{name}": text
                for name, text in self.sorter_criteria.items()
            },
            "sorter_read_instructions": self.sorter_read_instructions,
            **{
                f"sorter_read_criteria.{name}": text
                for name, text in self.sorter_read_criteria.items()
            },
            "sorter_stream_instructions": self.sorter_stream_instructions,
            **{
                f"sorter_stream_criteria.{name}": text
                for name, text in self.sorter_stream_criteria.items()
            },
            "sorter_route_instructions": self.sorter_route_instructions,
            **{
                f"sorter_route_criteria.{name}": text
                for name, text in self.sorter_route_criteria.items()
            },
            "sorter_answer_instructions": self.sorter_answer_instructions,
            **{
                f"sorter_answer_criteria.{name}": text
                for name, text in self.sorter_answer_criteria.items()
            },
            "sorter_call_instructions": self.sorter_call_instructions,
            **{
                f"sorter_call_criteria.{name}": text
                for name, text in self.sorter_call_criteria.items()
            },
        }
        for name, text in texts.items():
            if not text.strip():
                raise ValueError(f"decision.{name}: пустой текст")
        for word in self.sorter_keep_words:
            if not WORD.match(word):
                raise ValueError(f"decision.sorter_keep_words: одно слово: {word!r}")
        return self

    def sorter_prompt(self) -> SorterPrompt:
        return SorterPrompt(
            instructions=self.sorter_instructions,
            criteria=dict(self.sorter_criteria),
            keep_words=frozenset(
                word.lower().replace("ё", "е") for word in self.sorter_keep_words
            ),
            max_words=self.sorter_max_words,
            min_words=self.sorter_min_words,
            read_instructions=self.sorter_read_instructions,
            read_criteria=dict(self.sorter_read_criteria),
            stream_instructions=self.sorter_stream_instructions,
            stream_criteria=dict(self.sorter_stream_criteria),
            route_instructions=self.sorter_route_instructions,
            route_criteria=dict(self.sorter_route_criteria),
            answer_instructions=self.sorter_answer_instructions,
            answer_criteria=dict(self.sorter_answer_criteria),
            call_instructions=self.sorter_call_instructions,
            call_criteria=dict(self.sorter_call_criteria),
        )

    def thresholds(self) -> Thresholds:
        return Thresholds(
            low=self.threshold_low,
            medium=self.threshold_medium,
            high=self.threshold_high,
        )


class SessionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: Path = Field(default=Path("~/.voca/sessions.sqlite3"), validate_default=True)
    history_on_join: int = Field(default=50, ge=0)

    @field_validator("path")
    @classmethod
    def expand_path(cls, value: Path) -> Path:
        return value.expanduser()


class MemoryModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = "https://litellm.priney.com/v1"
    model: str = "glm-5.3-flash"
    timeout_s: float = Field(default=60, gt=0)


class MemoryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: Path = Field(default=Path("~/.voca/memory.md"), validate_default=True)
    every_turns: int = Field(default=10, ge=0)
    max_chars: int = Field(default=2200, gt=0)
    model: MemoryModel = Field(default_factory=MemoryModel)

    @field_validator("path")
    @classmethod
    def expand_path(cls, value: Path) -> Path:
        return value.expanduser()


class SkillsModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = "https://litellm.priney.com/v1"
    model: str = "glm-5.3-flash"
    timeout_s: float = Field(default=60, gt=0)


class SkillsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_description_chars: int = Field(default=200, gt=0)
    max_body_chars: int = Field(default=4000, gt=0)
    max_listed: int = Field(default=20, gt=0)
    context_items: int = Field(default=20, gt=0)
    model: SkillsModel = Field(default_factory=SkillsModel)


class CompressionModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = "https://litellm.priney.com/v1"
    model: str = "glm-5.3-flash"
    timeout_s: float = Field(default=60, gt=0)


class CompressionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    threshold: float = Field(default=0.60, ge=0)
    hard_limit: float = 0.85
    trim_to: float = 0.40
    tail_ratio: float = Field(default=0.20, gt=0, lt=1)
    tail_turns_min: int = Field(default=2, ge=0)
    idle_hours: float = Field(default=4, ge=0)
    daily_at: str = "04:00"
    model: CompressionModel = Field(default_factory=CompressionModel)

    @field_validator("daily_at")
    @classmethod
    def check_daily_at(cls, value: str) -> str:
        if value != "" and not DAILY_AT.match(value):
            raise ValueError("daily_at: HH:MM или пустая строка")
        return value

    @model_validator(mode="after")
    def check_limits(self) -> Self:
        if (
            not 0 < self.trim_to < self.hard_limit < 1
            or self.threshold >= self.hard_limit
        ):
            raise ValueError(
                "compression: нужно 0 < trim_to < hard_limit < 1 "
                "и threshold < hard_limit"
            )
        return self


class DelegationAgent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")
    card_url: str = Field(min_length=1)
    token_env: str = Field(pattern=r"^[A-Z][A-Z0-9_]*$")
    url: str = ""


class DelegationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: Path = Field(default=Path("~/.voca/tasks.sqlite3"), validate_default=True)
    run_timeout: float = Field(default=900.0, gt=0)
    approval_timeout_s: float = Field(default=300.0, gt=0)
    approval_reminder_s: float = Field(default=60.0, ge=0)
    answer_timeout_s: float = Field(default=300.0, gt=0)
    agents: list[DelegationAgent] = []

    @field_validator("path")
    @classmethod
    def expand_path(cls, value: Path) -> Path:
        return value.expanduser()

    @model_validator(mode="after")
    def reminder_before_timeout(self) -> Self:
        if self.approval_reminder_s >= self.approval_timeout_s:
            raise ValueError("delegation: approval_reminder_s < approval_timeout_s")
        return self

    @model_validator(mode="after")
    def unique_agents(self) -> Self:
        names: set[str] = set()
        for agent in self.agents:
            if agent.name in names:
                raise ValueError(f"delegation.agents: имя повторяется: {agent.name}")
            names.add(agent.name)
        return self


class ModelsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    root: Path = Field(default_factory=default_root)
    load_words: list[str] = ["загрузи", "загрузить", "загрузись", "проснись"]

    @model_validator(mode="after")
    def single_words(self) -> Self:
        if not self.load_words:
            raise ValueError("models.load_words: нужно хотя бы одно слово")
        for word in self.load_words:
            if not WORD.match(word):
                raise ValueError(f"models.load_words: одно слово: {word!r}")
        return self

    def words(self) -> frozenset[str]:
        return frozenset(word.lower().replace("ё", "е") for word in self.load_words)


class ActivationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    names: list[str] = ["джарвис", "jarvis"]
    call_threshold: float = Field(default=0.7, ge=0, le=1)
    stop_phrases: list[str] = [
        "отбой",
        "спасибо всё",
        "всё",
        "всё пока",
        "пока",
        "жди обращения",
        "ждать обращения",
        "хватит",
        "на сегодня всё",
        "всё хватит",
        "хватит на сегодня",
        "на сегодня хватит",
        "мы закончили",
        "закончили",
    ]
    idle_s: float = Field(default=30.0, gt=0)
    call_timeout_s: float = Field(default=1.5, gt=0)
    end_threshold: float = Field(default=0.85, gt=0, le=1)

    @model_validator(mode="after")
    def check(self) -> Self:
        if not self.names:
            raise ValueError("activation.names: нужно хотя бы одно имя")
        for name in self.names:
            if not WORD.match(name):
                raise ValueError(f"activation.names: одно слово: {name!r}")
        for phrase in self.stop_phrases:
            if not words(phrase):
                raise ValueError(f"activation.stop_phrases: пустая фраза: {phrase!r}")
        return self

    def words(self) -> frozenset[str]:
        return frozenset(name.lower().replace("ё", "е") for name in self.names)

    def stop_words(self) -> frozenset[tuple[str, ...]]:
        return frozenset(tuple(words(phrase)) for phrase in self.stop_phrases)


class ToolsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    weather_city: str = ""
    firecrawl_key_file: Path | None = None
    mypi_url: str = ""
    mypi_token_file: Path | None = None
    mypi_inbox_to: str = ""
    timeout_s: float = Field(default=8.0, gt=0)

    @field_validator("firecrawl_key_file", "mypi_token_file")
    @classmethod
    def expand_paths(cls, value: Path | None) -> Path | None:
        return None if value is None else value.expanduser()


class ConfigFile(TomlConfigSettingsSource):
    def __call__(self) -> dict[str, Any]:
        data = super().__call__()
        if "litellm_key" in data:
            raise ValueError(
                f"{config_path()}: litellm_key в файле не читается — "
                "ключ только в VOCA_LITELLM_KEY"
            )
        if "hermes_key" in data:
            raise ValueError(
                f"{config_path()}: hermes_key в файле не читается — "
                "ключ только в VOCA_HERMES_KEY"
            )
        section = data.get("tools")
        if isinstance(section, dict):
            for name in ("firecrawl_key", "mypi_token"):
                if name in section:
                    raise ValueError(
                        f"{config_path()}: tools.{name} в файле не читается — "
                        f"только путь к файлу в tools.{name}_file"
                    )
        return data


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="VOCA_", env_nested_delimiter="__", extra="forbid"
    )

    web_host: str = "127.0.0.1"
    web_port: int = 8083
    public_livekit_url: str = "ws://127.0.0.1:7880"
    livekit_api_key: str = "devkey"
    livekit_api_secret: str = "secret"
    livekit_url: str = "ws://127.0.0.1:7880"
    audio_url: str = "http://127.0.0.1:8082/v1"
    tts_url: str = "http://127.0.0.1:8085/v1"
    llm_url: str = "http://127.0.0.1:8081/v1"
    llm_profile: str = "bolt-e4b"
    agent_port: int = 8084
    state_dir: Path = Field(default_factory=default_state_dir)
    instructions_dir: Path = Path("~/.voca/instructions")
    litellm_key: SecretStr | None = None
    hermes_url: str = ""
    hermes_key: SecretStr | None = None
    model: ModelConfig = Field(default_factory=ModelConfig)
    agent: AgentConfig = Field(default_factory=AgentConfig)
    session: SessionConfig = Field(default_factory=SessionConfig)
    memory: MemoryConfig = Field(default_factory=MemoryConfig)
    skills: SkillsConfig = Field(default_factory=SkillsConfig)
    compression: CompressionConfig = Field(default_factory=CompressionConfig)
    delegation: DelegationConfig = Field(default_factory=DelegationConfig)
    decision: DecisionConfig = Field(default_factory=DecisionConfig)
    models: ModelsConfig = Field(default_factory=ModelsConfig)
    activation: ActivationConfig = Field(default_factory=ActivationConfig)
    tools: ToolsConfig | None = None

    @field_validator("instructions_dir")
    @classmethod
    def expand_instructions_dir(cls, value: Path) -> Path:
        return value.expanduser()

    @field_validator("litellm_key", "hermes_key", mode="before")
    @classmethod
    def empty_key_is_none(cls, value: object) -> object:
        return None if value == "" else value

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            init_settings,
            env_settings,
            ConfigFile(settings_cls, toml_file=config_path()),
        )

    def delegation_agents(self) -> list[DelegationAgent]:
        if self.delegation.agents:
            return self.delegation.agents
        url = self.hermes_url.strip().rstrip("/")
        if not url:
            return []
        return [
            DelegationAgent(
                name="hermes",
                card_url=f"{url}/.well-known/agent-card.json",
                token_env="VOCA_HERMES_KEY",
                url=f"{url}/a2a",
            )
        ]

    def trim_at_tokens(self) -> int:
        return int(self.compression.hard_limit * self.model.context_tokens)

    def trim_to_tokens(self) -> int:
        return int(self.compression.trim_to * self.model.context_tokens)

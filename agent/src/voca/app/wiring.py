import asyncio
import concurrent.futures
import logging
import time
from collections.abc import Callable
from typing import Any, cast

import httpx
import openai as openai_sdk
from livekit.agents import (
    DEFAULT_API_CONNECT_OPTIONS,
    APIConnectOptions,
    APIError,
    llm,
    stt,
    tts,
    utils,
    vad,
)
from livekit.agents.types import NotGivenOr
from livekit.agents.utils import is_given
from livekit.agents.voice import AgentSession, SessionConnectOptions
from livekit.agents.voice.transcription.text_transforms import TextTransforms
from livekit.plugins import openai
from openai import Omit, omit
from openai._models import FinalRequestOptions
from openai.types.chat import (
    ChatCompletionMessageFunctionToolCall,
    ChatCompletionMessageParam,
    ChatCompletionToolChoiceOptionParam,
    ChatCompletionToolParam,
)
from pydantic import SecretStr

from voca.config import CompressionModel, MemoryModel, Settings, SkillsModel
from voca.conversation.compaction import Limits
from voca.conversation.decision import DecisionClient
from voca.conversation.skills import SkillLimits
from voca.conversation.summarizer import Summarizer
from voca.speech.markup import strip_latex_and_tables
from voca.speech.prepare import Prepared, prepare
from voca.telemetry.jsonl import JsonlLog
from voca.tools.build import own_tools, read_secret
from voca.tools.memory import MemoryTool
from voca.tools.mypi import Mypi
from voca.tools.search import FIRECRAWL_URL, Search
from voca.tools.skills import SkillsTool
from voca.tools.turn import Turns
from voca.tools.weather import Weather

OnPrepared = Callable[[str, Prepared, float], None]

# the framework closes the session after this many consecutive component failures
MAX_UNRECOVERABLE_ERRORS = 1_000_000

TTS_TEXT_TRANSFORMS: list[TextTransforms] = [
    "filter_markdown",
    "filter_emoji",
    strip_latex_and_tables,
]

SAMPLING = ("temperature", "top_k", "top_p", "repeat_penalty")


class SpeechLanguageClient(openai_sdk.AsyncOpenAI):
    def __init__(
        self,
        *,
        speech_language: str,
        speech_options: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        self._speech_language = speech_language
        self._speech_options = speech_options or {}
        super().__init__(**kwargs)

    async def _prepare_options(
        self, options: FinalRequestOptions
    ) -> FinalRequestOptions:
        options = await super()._prepare_options(options)
        if options.url == "/audio/speech" and isinstance(options.json_data, dict):
            options.json_data = {
                **options.json_data,
                **self._speech_options,
                "language": self._speech_language,
            }
        return options


class PreparedTTS(tts.TTS[Any]):
    def __init__(
        self,
        inner: tts.TTS[Any],
        executor: concurrent.futures.Executor,
        on_prepared: OnPrepared,
    ) -> None:
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=False),
            sample_rate=inner.sample_rate,
            num_channels=inner.num_channels,
        )
        self.inner = inner
        self.executor = executor
        self.on_prepared = on_prepared

    def synthesize(
        self,
        text: str,
        *,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
    ) -> "PreparedStream":
        return PreparedStream(tts=self, input_text=text, conn_options=conn_options)


class PreparedStream(tts.ChunkedStream):
    def __init__(
        self, *, tts: PreparedTTS, input_text: str, conn_options: APIConnectOptions
    ) -> None:
        super().__init__(tts=tts, input_text=input_text, conn_options=conn_options)
        self._prepared_tts = tts

    async def _run(self, output_emitter: tts.AudioEmitter) -> None:
        owner = self._prepared_tts
        start = time.perf_counter()
        prepared = await asyncio.get_running_loop().run_in_executor(
            owner.executor, prepare, self.input_text
        )
        owner.on_prepared(
            self.input_text, prepared, (time.perf_counter() - start) * 1000
        )
        output_emitter.initialize(
            request_id=utils.shortuuid(),
            sample_rate=owner.sample_rate,
            num_channels=owner.num_channels,
            mime_type="audio/pcm",
        )
        async with owner.inner.synthesize(
            prepared.text, conn_options=APIConnectOptions(max_retry=0)
        ) as stream:
            async for audio in stream:
                output_emitter.push(audio.frame.data.tobytes())
        output_emitter.flush()


def make_stt(settings: Settings, vad: vad.VAD) -> stt.StreamAdapter:
    return stt.StreamAdapter(
        stt=openai.STT(
            model="asr", language="ru", base_url=settings.audio_url, api_key="none"
        ),
        vad=vad,
    )


LLM_CONN_OPTIONS = APIConnectOptions(max_retry=1, timeout=5.0)
PLAIN_READ_TIMEOUT = 20.0


def llm_extra_body(settings: Settings) -> dict[str, Any]:
    extra_body: dict[str, Any] = {
        "thinking_budget_tokens": settings.model.thinking_budget
    }
    for name in SAMPLING:
        value = getattr(settings.model, name)
        if value is not None:
            extra_body[name] = value
    return extra_body


def make_llm(settings: Settings) -> openai.LLM:
    return openai.LLM(
        model=settings.llm_profile,
        base_url=settings.llm_url,
        api_key="none",
        extra_body=llm_extra_body(settings),
    )


class Completion:
    def __init__(self, settings: Settings) -> None:
        self.client = openai_sdk.AsyncOpenAI(
            base_url=settings.llm_url,
            api_key="none",
            max_retries=LLM_CONN_OPTIONS.max_retry,
            timeout=openai_sdk.Timeout(
                LLM_CONN_OPTIONS.timeout, read=PLAIN_READ_TIMEOUT
            ),
        )
        self.model = settings.llm_profile
        self.extra_body = llm_extra_body(settings)

    async def __call__(
        self,
        chat_ctx: llm.ChatContext,
        tools: list[llm.Tool],
        tool_choice: NotGivenOr[llm.ToolChoice],
    ) -> llm.ChatChunk:
        messages, _ = chat_ctx.to_provider_format("openai")
        schemas = llm.ToolContext(tools).parse_function_tools("openai", strict=True)
        choice: ChatCompletionToolChoiceOptionParam | Omit = omit
        if isinstance(tool_choice, dict):
            choice = {
                "type": "function",
                "function": {"name": tool_choice["function"]["name"]},
            }
        elif is_given(tool_choice):
            choice = tool_choice
        try:
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=cast(list[ChatCompletionMessageParam], messages),
                tools=cast(list[ChatCompletionToolParam], schemas) or omit,
                tool_choice=choice if schemas else omit,
                stream=False,
                extra_body=self.extra_body,
            )
        except openai_sdk.APIError as error:
            raise APIError(str(error)) from error
        message = response.choices[0].message
        calls = [
            llm.FunctionToolCall(
                name=call.function.name,
                arguments=call.function.arguments,
                call_id=call.id,
            )
            for call in message.tool_calls or []
            if isinstance(call, ChatCompletionMessageFunctionToolCall)
        ]
        return llm.ChatChunk(
            id=response.id,
            delta=llm.ChoiceDelta(
                role="assistant", content=message.content or "", tool_calls=calls
            ),
        )

    async def aclose(self) -> None:
        await self.client.close()


def make_complete(settings: Settings) -> Completion:
    return Completion(settings)


def compaction_limits(settings: Settings) -> Limits:
    window = settings.model.context_tokens
    c = settings.compression
    return Limits(
        threshold=int(c.threshold * window),
        tail_budget=int(c.tail_ratio * c.threshold * window),
        tail_turns_min=c.tail_turns_min,
        idle_hours=c.idle_hours,
        daily_at=c.daily_at,
    )


def litellm_model(
    key: SecretStr | None, section: CompressionModel | MemoryModel | SkillsModel
) -> Summarizer:
    if key is None:
        return Summarizer(None, model=section.model)
    return Summarizer(
        openai_sdk.AsyncOpenAI(
            api_key=key.get_secret_value(),
            base_url=section.url,
            timeout=section.timeout_s,
            max_retries=0,
        ),
        model=section.model,
    )


def make_summarizer(settings: Settings) -> Summarizer:
    return litellm_model(settings.litellm_key, settings.compression.model)


def make_memory_model(settings: Settings) -> Summarizer:
    return litellm_model(settings.litellm_key, settings.memory.model)


def make_skill_model(settings: Settings) -> Summarizer:
    return litellm_model(settings.litellm_key, settings.skills.model)


def make_decider(settings: Settings) -> DecisionClient:
    decision = settings.decision
    if not decision.enabled:
        return DecisionClient(
            None,
            model=decision.model,
            sorter=decision.sorter_prompt(),
            sorter_timeout_s=decision.sorter_timeout_s,
            call_timeout_s=settings.activation.call_timeout_s,
        )
    return DecisionClient(
        httpx.AsyncClient(
            base_url=decision.url.rstrip("/"), timeout=decision.timeout_s
        ),
        model=decision.model,
        sorter=decision.sorter_prompt(),
        sorter_timeout_s=decision.sorter_timeout_s,
        call_timeout_s=settings.activation.call_timeout_s,
    )


def skill_limits(settings: Settings) -> SkillLimits:
    return SkillLimits(
        settings.skills.max_description_chars,
        settings.skills.max_body_chars,
        settings.skills.max_listed,
    )


def make_tools(settings: Settings, turns: Turns) -> list[llm.Tool]:
    config = settings.tools
    memory = MemoryTool(settings.memory.path, settings.memory.max_chars)
    skills = SkillsTool(settings.instructions_dir / "skills", skill_limits(settings))
    if config is None:
        return own_tools(
            turns, weather=None, search=None, mypi=None, memory=memory, skills=skills
        )
    log = logging.getLogger("voca.tools")
    weather = Weather(httpx.AsyncClient(timeout=config.timeout_s), config.weather_city)
    search: Search | None = None
    if config.firecrawl_key_file is not None:
        key = read_secret(config.firecrawl_key_file)
        if key is None:
            log.warning(
                "web_search off: key file not read: %s", config.firecrawl_key_file
            )
        else:
            search = Search(
                httpx.AsyncClient(
                    base_url=FIRECRAWL_URL,
                    headers={"Authorization": f"Bearer {key}"},
                    timeout=config.timeout_s,
                ),
                config.timeout_s,
            )
    mypi: Mypi | None = None
    if not config.mypi_url or config.mypi_token_file is None:
        if config.mypi_url or config.mypi_token_file is not None:
            log.warning("mypi tools off: mypi_url and mypi_token_file are both needed")
    else:
        token = read_secret(config.mypi_token_file)
        if token is None:
            log.warning(
                "mypi tools off: token file not read: %s", config.mypi_token_file
            )
        else:
            mypi = Mypi(
                httpx.AsyncClient(
                    base_url=config.mypi_url.rstrip("/"),
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=config.timeout_s,
                ),
                config.mypi_inbox_to,
            )
    return own_tools(
        turns, weather=weather, search=search, mypi=mypi, memory=memory, skills=skills
    )


async def check_context(
    settings: Settings, log: JsonlLog, *, timeout: float = 1.0
) -> None:
    url = settings.llm_url.rstrip("/").removesuffix("/v1") + "/props"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.get(url)
            response.raise_for_status()
            n_ctx = response.json()["default_generation_settings"]["n_ctx"]
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return
    if not isinstance(n_ctx, int):
        return
    if n_ctx != settings.model.context_tokens:
        log.write(
            "context_mismatch",
            n_ctx=n_ctx,
            context_tokens=settings.model.context_tokens,
        )


def make_tts(
    settings: Settings,
    executor: concurrent.futures.Executor,
    on_prepared: OnPrepared,
) -> tts.StreamAdapter:
    inner = openai.TTS(
        model="tts",
        voice=settings.agent.tts_voice,
        response_format="pcm",
        sample_rate=settings.agent.tts_sample_rate,
        client=SpeechLanguageClient(
            speech_language="ru",
            base_url=settings.tts_url,
            api_key="none",
            max_retries=0,
        ),
    )
    return tts.StreamAdapter(tts=PreparedTTS(inner, executor, on_prepared))


def build_session(
    settings: Settings,
    *,
    vad: vad.VAD,
    executor: concurrent.futures.Executor,
    on_prepared: OnPrepared,
) -> AgentSession[None]:
    return AgentSession(
        vad=vad,
        stt=make_stt(settings, vad),
        llm=make_llm(settings),
        tts=make_tts(settings, executor, on_prepared),
        tts_text_transforms=TTS_TEXT_TRANSFORMS,
        conn_options=SessionConnectOptions(
            stt_conn_options=APIConnectOptions(max_retry=1, timeout=5.0),
            llm_conn_options=LLM_CONN_OPTIONS,
            tts_conn_options=APIConnectOptions(max_retry=1, timeout=5.0),
            max_unrecoverable_errors=MAX_UNRECOVERABLE_ERRORS,
        ),
        aec_warmup_duration=settings.agent.aec_warmup,
        turn_handling={
            "turn_detection": "vad",
            "endpointing": {"min_delay": settings.agent.endpointing_min_delay},
            "interruption": {
                "mode": "vad",
                "min_duration": settings.agent.interruption_min_duration,
                "min_words": settings.agent.interruption_min_words,
            },
            "preemptive_generation": {"enabled": settings.agent.preemptive_generation},
        },
    )

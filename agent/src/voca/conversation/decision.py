import asyncio
import time

import httpx

from voca.conversation.verdict import (
    Ask,
    DecisionFailure,
    Sorted,
    SorterPrompt,
    read_sort,
    sorter_body,
)

PATH = "/v1/systemone"


class DecisionClient:
    def __init__(
        self,
        client: httpx.AsyncClient | None,
        *,
        model: str,
        sorter: SorterPrompt | None = None,
        sorter_timeout_s: float = 0.3,
        call_timeout_s: float = 1.5,
    ) -> None:
        self.client = client
        self.model = model
        self.sorter = sorter
        self.sorter_timeout_s = sorter_timeout_s
        self.call_timeout_s = call_timeout_s

    async def sort(
        self, state: dict[str, str], ask: Ask = "plain", *, call: bool = False
    ) -> Sorted | DecisionFailure:
        if self.client is None or self.sorter is None:
            return DecisionFailure("disabled", 0)
        started = time.monotonic()
        reason: str | None = None
        data: object = None
        timeout_s = self.call_timeout_s if call else self.sorter_timeout_s
        try:
            async with asyncio.timeout(timeout_s):
                response = await self.client.post(
                    PATH,
                    json=sorter_body(self.sorter, state, self.model, ask, call=call),
                    timeout=timeout_s,
                )
                response.raise_for_status()
                data = response.json()
        except (httpx.TimeoutException, TimeoutError):
            reason = "timeout"
        except httpx.HTTPStatusError as error:
            reason = f"http_{error.response.status_code}"
        except httpx.HTTPError:
            reason = "connection"
        except ValueError:
            reason = "bad_answer"
        ms = round((time.monotonic() - started) * 1000)
        if reason is not None:
            return DecisionFailure(reason, ms)
        return read_sort(data, ms, ask, call=call)

    async def aclose(self) -> None:
        if self.client is not None:
            await self.client.aclose()

from typing import Any

import httpx
from livekit.agents import ToolError

from voca.conversation.agent import clip

MYPI_FAILED = "mypi сейчас недоступен"
MYPI_REFUSED = "mypi не знает такого проекта, задачи или статуса"
INBOX_NEEDED = "Назови, чьи входящие: global, организация, код проекта или ключ задачи"
TASKS_SHOWN = 10
TASKS_FETCHED = 50
INBOX_DEFAULT = 5
INBOX_MAX = 20


class Mypi:
    def __init__(self, client: httpx.AsyncClient, inbox_to: str) -> None:
        self.client = client
        self.inbox_to = inbox_to

    async def _get(self, path: str, params: dict[str, Any]) -> Any:
        try:
            response = await self.client.get(path, params=params)
        except httpx.HTTPError as error:
            raise ToolError(MYPI_FAILED) from error
        if response.status_code == 400:
            raise ToolError(MYPI_REFUSED)
        if response.status_code != 200:
            raise ToolError(MYPI_FAILED)
        try:
            return response.json()["data"]
        except (KeyError, TypeError, ValueError) as error:
            raise ToolError(MYPI_FAILED) from error

    async def task_list(
        self, project: str | None, status: str | None
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": TASKS_FETCHED}
        if project and project.strip():
            params["project"] = project.strip().upper()
        if status and status.strip():
            params["status"] = status.strip()
        data = await self._get("/v1/tasks", params)
        try:
            tasks = [
                task
                for task in data["items"]
                if "status" in params or not task.get("isTerminal")
            ]
            shown = [
                {"key": task["key"], "title": task["title"], "status": task["status"]}
                for task in tasks[:TASKS_SHOWN]
            ]
        except (KeyError, TypeError, AttributeError) as error:
            raise ToolError(MYPI_FAILED) from error
        return {"tasks": shown, "count": len(tasks)}

    async def task_show(self, key: str) -> dict[str, Any]:
        data = await self._get(f"/v1/tasks/{key.strip().upper()}", {})
        try:
            return {
                "key": data["key"],
                "title": data["title"],
                "status": data["status"],
                "project": data.get("project"),
                "parent": data.get("parent"),
                "updated_at": data.get("updatedAt"),
            }
        except (KeyError, TypeError, AttributeError) as error:
            raise ToolError(MYPI_FAILED) from error

    async def inbox(self, to: str | None, limit: int | None) -> dict[str, Any]:
        recipient = (to or self.inbox_to).strip()
        if not recipient:
            raise ToolError(INBOX_NEEDED)
        count = min(max(INBOX_DEFAULT if limit is None else limit, 1), INBOX_MAX)
        data = await self._get(
            "/v1/events", {"to": recipient, "delivered": "false", "limit": count}
        )
        try:
            events = [
                {
                    "from": event.get("from"),
                    "text": clip(event.get("text") or "", 300),
                    "created_at": event.get("createdAt"),
                }
                for event in data["items"]
            ]
        except (KeyError, TypeError, AttributeError) as error:
            raise ToolError(MYPI_FAILED) from error
        return {"events": events}

from typing import Any

from hermes_a2a import VERSION
from hermes_a2a.mapping import EXT

MODES = ["text/plain", "application/json"]


def card(public_url: str) -> dict[str, Any]:
    return {
        "name": "Hermes (voca)",
        "description": (
            "Hermes agent of the VOCA profile: code, repositories, files, servers, "
            "logs, research and long texts."
        ),
        "version": VERSION,
        "provider": {
            "organization": "yokeloop",
            "url": "https://github.com/yokeloop/voca",
        },
        "supportedInterfaces": [
            {"url": public_url, "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}
        ],
        "capabilities": {
            "streaming": True,
            "pushNotifications": False,
            "extensions": [
                {
                    "uri": EXT,
                    "description": "Approvals, questions, steering and steps of a Hermes run",
                    "required": False,
                }
            ],
        },
        "securitySchemes": {
            "bearer": {
                "httpAuthSecurityScheme": {
                    "scheme": "Bearer",
                    "description": "API_SERVER_KEY of the Hermes profile voca",
                }
            }
        },
        "securityRequirements": [{"schemes": {"bearer": {"list": []}}}],
        "defaultInputModes": MODES,
        "defaultOutputModes": MODES,
        "skills": [
            {
                "id": "delegate",
                "name": "Delegate work to Hermes",
                "description": (
                    "Long work: code, repositories, files, servers, logs, research, "
                    "long texts. Asks before dangerous commands."
                ),
                "tags": ["code", "research", "ops"],
                "examples": [
                    "Посмотри последние коммиты в репозитории voca",
                    "Найди в логах rpi ошибки за сегодня",
                ],
            }
        ],
    }

from hermes_a2a import VERSION
from hermes_a2a.card import card
from hermes_a2a.mapping import EXT


def test_card_fields() -> None:
    value = card("https://h.example/a2a")
    for field in (
        "name",
        "description",
        "version",
        "provider",
        "supportedInterfaces",
        "capabilities",
        "securitySchemes",
        "securityRequirements",
        "defaultInputModes",
        "defaultOutputModes",
        "skills",
    ):
        assert field in value
    assert value["version"] == VERSION
    assert value["supportedInterfaces"][0] == {
        "url": "https://h.example/a2a",
        "protocolBinding": "JSONRPC",
        "protocolVersion": "1.0",
    }
    assert value["capabilities"]["streaming"] is True
    (extension,) = value["capabilities"]["extensions"]
    assert extension["uri"] == EXT
    assert extension["required"] is False
    assert value["skills"][0]["id"] == "delegate"

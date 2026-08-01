"""
LLM lookup service tests.
"""

from unittest.mock import MagicMock, patch
import pytest
from lute.db import db
from lute.models.repositories import UserSettingRepository
from lute.read.llm_lookup import LlmLookupException, LlmLookupService


def _configure_llm_settings():
    "Configure LLM lookup settings for tests."
    repo = UserSettingRepository(db.session)
    repo.set_value("llm_lookup_enabled", "1")
    repo.set_value("llm_lookup_url", "https://example.com/v1/chat/completions")
    repo.set_value("llm_lookup_api_key", "test-key")
    repo.set_value("llm_lookup_model", "test-model")
    repo.set_value(
        "llm_lookup_prompt",
        "Explain [TERM] in [LANGUAGE]. Sentence: [SENTENCE]. Paragraph: [PARAGRAPH]",
    )
    repo.set_value("llm_lookup_timeout", "12")
    db.session.commit()


def _mock_response(content):
    "Return a mocked requests response."
    response = MagicMock()
    response.raise_for_status.return_value = None
    response.headers = {"Content-Type": "application/json"}
    response.json.return_value = {"choices": [{"message": {"content": content}}]}
    return response


def _mock_streaming_response(lines):
    "Return a mocked streaming requests response."
    response = MagicMock()
    response.raise_for_status.return_value = None
    response.headers = {"Content-Type": "text/event-stream"}
    response.iter_lines.return_value = lines
    return response


def test_llm_lookup_posts_openai_compatible_payload(spanish):
    "LLM lookup sends the configured payload and returns the message content."
    _configure_llm_settings()

    with patch("lute.read.llm_lookup.requests.post") as mock_post:
        mock_post.return_value = _mock_response("contextual meaning")

        result = LlmLookupService(db.session).lookup(
            "gato", "El gato duerme.", "El gato duerme. Es negro.", spanish.id
        )

    assert result == "contextual meaning"
    mock_post.assert_called_once()
    _, kwargs = mock_post.call_args
    assert kwargs["headers"]["Authorization"] == "Bearer test-key"
    assert kwargs["timeout"] == 12
    assert kwargs["json"]["model"] == "test-model"
    prompt = kwargs["json"]["messages"][0]["content"]
    assert "gato" in prompt
    assert "Spanish" in prompt
    assert "El gato duerme." in prompt
    assert "El gato duerme. Es negro." in prompt


def test_llm_lookup_requires_enabled_setting(app_context):
    "Disabled lookup fails before calling the network."
    repo = UserSettingRepository(db.session)
    repo.set_value("llm_lookup_enabled", "0")
    db.session.commit()

    with patch("lute.read.llm_lookup.requests.post") as mock_post:
        with pytest.raises(LlmLookupException, match="disabled"):
            LlmLookupService(db.session).lookup("gato", "", "", None)

    mock_post.assert_not_called()


def test_llm_lookup_streams_openai_compatible_delta_chunks(spanish):
    "Streaming lookup requests stream mode and yields delta content chunks."
    _configure_llm_settings()
    lines = [
        'data: {"choices":[{"delta":{"content":"contextual "}}]}',
        'data: {"choices":[{"delta":{"content":"meaning"}}]}',
        "data: [DONE]",
    ]

    with patch("lute.read.llm_lookup.requests.post") as mock_post:
        mock_post.return_value = _mock_streaming_response(lines)
        chunks = list(
            LlmLookupService(db.session).stream_lookup(
                "gato", "El gato duerme.", "El gato duerme. Es negro.", spanish.id
            )
        )

    assert chunks == ["contextual ", "meaning"]
    mock_post.assert_called_once()
    _, kwargs = mock_post.call_args
    assert kwargs["stream"] is True
    assert kwargs["json"]["stream"] is True
    assert kwargs["json"]["model"] == "test-model"

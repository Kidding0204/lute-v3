"""
LLM-backed contextual term lookup.
"""

import requests
from lute.models.language import Language
from lute.models.repositories import UserSettingRepository


DEFAULT_LLM_LOOKUP_PROMPT = """You are helping a language learner understand a word in context.

Give the precise meaning of the target term in the supplied context. Include the part of speech or lemma if useful, explain briefly why this meaning fits, and keep the answer concise.

Target language: [LANGUAGE]
Target term: [TERM]
Sentence: [SENTENCE]
Paragraph: [PARAGRAPH]
"""


class LlmLookupException(Exception):
    "Raised when LLM lookup cannot complete."


class LlmLookupService:
    "Service for OpenAI-compatible chat completion lookups."

    def __init__(self, session):
        self.session = session
        self.repo = UserSettingRepository(session)

    def _setting(self, keyname, default=""):
        "Return stripped setting value."
        val = self.repo.get_value(keyname)
        if val is None:
            return default
        return str(val).strip()

    def _language_name(self, lang_id):
        "Return language name, if known."
        try:
            lang_id = int(lang_id)
        except (TypeError, ValueError):
            return ""
        lang = self.session.get(Language, lang_id)
        return "" if lang is None else lang.name

    def _render_prompt(self, term, sentence, paragraph, lang_id):
        "Render the user prompt template with lookup values."
        prompt = self._setting("llm_lookup_prompt", DEFAULT_LLM_LOOKUP_PROMPT)
        if prompt == "":
            prompt = DEFAULT_LLM_LOOKUP_PROMPT

        replacements = {
            "[LANGUAGE]": self._language_name(lang_id),
            "[TERM]": term,
            "[SENTENCE]": sentence,
            "[PARAGRAPH]": paragraph,
        }
        rendered = prompt
        for key, val in replacements.items():
            rendered = rendered.replace(key, val or "")

        if not any(k in prompt for k in replacements):
            rendered += (
                "\n\nContext supplied by Lute:"
                f"\nTarget language: {replacements['[LANGUAGE]']}"
                f"\nTarget term: {term}"
                f"\nSentence: {sentence}"
                f"\nParagraph: {paragraph}"
            )
        return rendered

    def _payload(self, prompt):
        "Build an OpenAI-compatible chat completion request payload."
        model = self._setting("llm_lookup_model")
        if model == "":
            raise LlmLookupException("LLM lookup model is not configured.")

        return {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.2,
        }

    def _headers(self):
        "Build request headers."
        headers = {"Content-Type": "application/json"}
        api_key = self._setting("llm_lookup_api_key")
        if api_key != "":
            headers["Authorization"] = f"Bearer {api_key}"
        return headers

    def lookup(self, term, sentence, paragraph, lang_id):
        "Return LLM lookup text."
        enabled = self._setting("llm_lookup_enabled", "0") == "1"
        if not enabled:
            raise LlmLookupException("LLM lookup is disabled.")

        endpoint = self._setting("llm_lookup_url")
        if endpoint == "":
            raise LlmLookupException("LLM lookup URL is not configured.")

        term = (term or "").strip()
        if term == "":
            raise LlmLookupException("No term supplied for LLM lookup.")

        sentence = (sentence or "").strip()
        paragraph = (paragraph or "").strip()
        prompt = self._render_prompt(term, sentence, paragraph, lang_id)

        try:
            timeout = int(self._setting("llm_lookup_timeout", "30"))
        except ValueError:
            timeout = 30

        try:
            response = requests.post(
                endpoint,
                headers=self._headers(),
                json=self._payload(prompt),
                timeout=timeout,
            )
            response.raise_for_status()
            data = response.json()
        except requests.exceptions.RequestException as e:
            raise LlmLookupException(str(e)) from e
        except ValueError as e:
            raise LlmLookupException("LLM response was not valid JSON.") from e

        choices = data.get("choices", [])
        if len(choices) == 0:
            raise LlmLookupException("LLM response did not include choices.")

        first = choices[0]
        message = first.get("message", {})
        content = message.get("content") or first.get("text") or ""
        content = content.strip()
        if content == "":
            raise LlmLookupException("LLM response was empty.")
        return content

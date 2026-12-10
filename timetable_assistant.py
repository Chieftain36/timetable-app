"""Read-only Gemini guidance for the timetable generation workflow."""

import asyncio
import json
import os
import re
from typing import Any

import httpx


MODEL = 'gemini-3.1-flash-lite'
_model_slot = asyncio.Semaphore(2)
_SYSTEM = """You are the read-only AI assistant for a university timetable generator.
Answer the administrator in the same language as their question. Help explain the supplied
generation check and suggest concrete, safe next steps in the application. The scheduling
solver is authoritative: never claim you have generated, changed, saved, or published a schedule.
Never invent rooms, instructors, courses, availability, or check results. The supplied context
contains aggregate facts only; explain when those facts are insufficient and direct the user to
the relevant page or Check setup. Recommendations must respect hard scheduling constraints.
Keep answers concise and distinguish solver findings from suggestions."""


class AssistantUnavailable(Exception):
    """The configured Gemini service could not provide a safe answer."""


def _provider_error(error: httpx.HTTPStatusError) -> str:
    status = error.response.status_code
    if status in (401, 403):
        return 'Gemini rejected the API key or this project is not allowed to use the API (HTTP ' + str(status) + '). Check the key in Google AI Studio and update it in the active Render service.'
    if status == 404:
        return 'Gemini could not find the selected model or API endpoint (HTTP 404). Check model access for this API key.'
    if status == 429:
        return 'Gemini rate limit or free-tier quota was reached (HTTP 429). Check Google AI Studio usage and try again later.'
    if status == 503:
        return 'Gemini is temporarily overloaded (HTTP 503), not a key or quota error. It was retried once; please try again shortly.'
    if 400 <= status < 500:
        return 'Gemini rejected the request (HTTP ' + str(status) + '). Check the model configuration and request limits.'
    return 'Gemini service returned an error (HTTP ' + str(status) + '). Try again later.'


def is_configured() -> bool:
    return bool(os.getenv('GEMINI_API_KEY', '').strip())


def _safe_question(question: str, private_values: list[str] | None = None) -> str:
    """Remove common direct identifiers and known instructor names before sending a prompt."""
    value = re.sub(r'(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b', '[email]', question)
    value = re.sub(r'\b[0-9a-f]{8}-[0-9a-f-]{27,}\b', '[id]', value, flags=re.I)
    for private in sorted({item.strip() for item in (private_values or []) if item and len(item.strip()) >= 3},
                          key=len, reverse=True):
        value = re.sub(re.escape(private), '[instructor]', value, flags=re.I)
    return value[:500]


def _model_context(facts: dict[str, Any]) -> dict[str, Any]:
    """Allowlist coarse facts; never pass schedule rows, names, IDs, or raw issue text."""
    return {
        'generation_mode': facts.get('mode'),
        'assignment_source': facts.get('assignment_source'),
        'check_status': facts.get('status'),
        'classes_retained': facts.get('retained_count'),
        'classes_still_to_place': facts.get('pending_count'),
        'issue_count': len(facts.get('issues', [])),
        'issue_categories': facts.get('issue_categories', []),
        'preference_settings': facts.get('preferences'),
        'teaching_period': facts.get('teaching_period'),
        'privacy_limit': 'No class records, instructor names, emails, student data, room names, or database IDs are provided.',
    }


async def explain_plan(question: str, facts: dict[str, Any], *, private_values: list[str] | None = None) -> str:
    api_key = os.getenv('GEMINI_API_KEY', '').strip()
    if not api_key:
        raise AssistantUnavailable('Gemini is not configured. Set GEMINI_API_KEY in the deployment environment.')

    prompt = (
        'An administrator asks: ' + _safe_question(question, private_values) +
        '\n\nSanitized, aggregate-only generation check (JSON): ' +
        json.dumps(_model_context(facts), ensure_ascii=False, separators=(',', ':'))
    )
    payload = {
        'systemInstruction': {'parts': [{'text': _SYSTEM}]},
        'contents': [{'role': 'user', 'parts': [{'text': prompt}]}],
        # Keep Gemini 3.x generation defaults for model compatibility.
        'generationConfig': {'maxOutputTokens': 500},
    }
    url = f'https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent'

    async with _model_slot:
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(18, connect=5), trust_env=False) as client:
                for attempt in range(2):
                    response = await asyncio.wait_for(client.post(
                        url, headers={'x-goog-api-key': api_key}, json=payload,
                    ), timeout=20)
                    if response.status_code != 503 or attempt == 1:
                        break
                    await asyncio.sleep(1)
            response.raise_for_status()
            data = response.json()
            parts = data['candidates'][0]['content']['parts']
            answer = '\n'.join(part['text'] for part in parts if isinstance(part.get('text'), str)).strip()
            if not answer:
                raise AssistantUnavailable('Gemini returned no text answer. Try asking a more specific question.')
            return answer[:6000]
        except AssistantUnavailable:
            raise
        except httpx.HTTPStatusError as error:
            raise AssistantUnavailable(_provider_error(error)) from None
        except httpx.TimeoutException:
            raise AssistantUnavailable('Gemini did not respond before the 20-second limit. Try again.') from None
        except (httpx.HTTPError, TimeoutError, ValueError, KeyError, IndexError, TypeError) as error:
            raise AssistantUnavailable('Could not connect to Gemini. Check the Render service network and try again.') from error

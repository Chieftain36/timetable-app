"""Read-only scheduling advice with an optional local language model."""

import asyncio
import json
import os
from typing import Any

import httpx


_model_slot = asyncio.Semaphore(1)

_GUIDANCE = {
    'assignments': (
        'Open Teaching loads and add an active assignment with a course, group, instructor and weekly load. '
        'Return to Generate timetable and run Check setup.',
        'Откройте Teaching loads и добавьте активную нагрузку с предметом, группой, преподавателем и числом занятий в неделю. '
        'Затем вернитесь в Generate timetable и нажмите Check setup.',
    ),
    'rooms': (
        'Open Period & rooms and check the course room type and equipment. In Rooms, check that an active room '
        'has the required equipment and enough seats for the group.',
        'Откройте Period & rooms и проверьте тип аудитории и оборудование, заданные для предмета. '
        'В Rooms проверьте, что есть активная аудитория с нужным оборудованием и достаточной вместимостью.',
    ),
    'availability': (
        'Check Time slots for an active interval of the required duration. The instructor can review their '
        'unavailable hours in Availability. Then run Check setup again.',
        'Проверьте в Time slots, что есть активный интервал нужной длительности. Преподаватель может проверить '
        'свои недоступные часы в Availability. Затем повторите Check setup.',
    ),
    'preferences': (
        'In Preferences, choose whether to avoid early classes, minimize gaps or spread classes across days. '
        'Click Save preferences. These choices guide the solver among placements that satisfy all hard rules.',
        'В Preferences выберите, нужно ли избегать ранних пар, сокращать окна или распределять занятия по дням. '
        'Нажмите Save preferences. Генератор использует эти параметры при выборе между допустимыми вариантами.',
    ),
    'publication': (
        'Open Review draft, check the placements in Weekly timetable and run Conflict check. '
        'Once the draft is ready, publish it separately.',
        'Откройте Review draft, проверьте занятия в Weekly timetable и запустите Conflict check. '
        'Когда черновик будет готов, опубликуйте его отдельно.',
    ),
    'conflicts': (
        'Review the issues from Check setup. Compare the affected classes in Review draft and verify locked '
        'placements before changing rules or assignments.',
        'Посмотрите замечания из Check setup. Сверьте затронутые занятия в Review draft и проверьте закреплённые '
        'пары перед изменением правил или нагрузки.',
    ),
    'other': (
        'I can help with teaching loads, rooms, instructor availability, generation modes, preferences and draft review.',
        'Могу подсказать, как настроить нагрузку, аудитории, доступность преподавателя, режим генерации, '
        'предпочтения и проверку черновика.',
    ),
}

_SYSTEM = """Classify the user's question about this scheduling application.
Return only the one topic defined by the JSON schema. Use mode for keeping or replacing existing draft classes,
even if the user mentions adding classes. Use assignments for creating a teaching load, rooms for capacity or
equipment, availability for blocked hours or slot duration, preferences for early hours, gaps or distribution,
publication for publishing or reviewing the result, and conflicts for errors or locked placements.
Use other for unrelated questions. The question may be in English, Russian or another language.
Examples:
- "How do I add classes and keep my existing draft?" => mode
- "Как добавить занятия и сохранить текущий черновик?" => mode
- "Где добавить нагрузку для группы?" => assignments
- "Какие правила нужны для лаборатории?" => rooms"""


def _answer(topic: str, question: str, facts: dict[str, Any]) -> str:
    russian = any('\u0400' <= char <= '\u052f' for char in question)
    if topic == 'mode':
        if russian:
            answer = ('Чтобы сохранить текущий черновик, выберите Saved teaching loads и включите '
                      'Add missing classes to the working draft. При пересборке заменяются только незакреплённые '
                      'занятия. Опубликованное расписание обновляется отдельно.')
        else:
            answer = ('To keep the current draft, select Saved teaching loads and turn on Add missing classes '
                      'to the working draft. Rebuilding replaces unlocked classes and keeps locked ones. '
                      'Publish separately to update the official timetable.')
        if facts['status'] == 'setup_required':
            answer += (' Сначала исправьте замечание из проверки настроек.' if russian
                       else ' First resolve the setup issue shown in the check.')
        return answer
    return _GUIDANCE[topic][int(russian)]


async def explain_plan(question: str, facts: dict[str, Any]) -> str | None:
    model = os.getenv('TIMETABLE_ASSISTANT_MODEL', 'qwen3:1.7b').strip()
    if not model or _model_slot.locked():
        return None
    async with _model_slot:
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(24, connect=1), trust_env=False) as client:
                response = await asyncio.wait_for(client.post(
                    'http://127.0.0.1:11434/api/chat',
                    json={
                        'model': model,
                        'messages': [
                            {'role': 'system', 'content': _SYSTEM},
                            {'role': 'user', 'content': question},
                        ],
                        'format': {'type': 'object', 'properties': {'topic': {
                            'type': 'string', 'enum': ['mode', *_GUIDANCE]}}, 'required': ['topic']},
                        'stream': False,
                        'think': False,
                        'keep_alive': '5m',
                        'options': {'num_ctx': 2048, 'num_predict': 48, 'temperature': 0},
                    },
                ), timeout=25)
                response.raise_for_status()
                topic = json.loads(response.json()['message']['content'])['topic']
                return _answer(topic, question, facts) if topic == 'mode' or topic in _GUIDANCE else None
        except (httpx.HTTPError, TimeoutError, ValueError, KeyError, TypeError):
            return None

# Timetable-App — передача проекта, 8 декабря 2026

## Где остановились

INF 451, проект № 6, practice group 07-P. Семь спринтов, 35 user stories. Цель последней рабочей сессии — дать преподавателю публичный стенд с теми же учебными данными, что у локального semester-preview. Код опубликован, данные перенесены, вход и два ключевых API-сценария проверены. Адрес преподавателя: https://timetable-app-oa6b.onrender.com/

Согласованный непосредственный шаг — продолжить в новом чате Codex, открыв **этот же worktree**. Отдельной новой задачи после передачи пользователь не утвердил. Полезный следующий шаг перед показом — пройти в браузере путь преподавателя (вход → Weekly timetable → Room availability → Instructor workload → Generate timetable / assistant). Это рекомендация, полный браузерный прогон после переноса ещё не зафиксирован. По документации пользователь просил сначала отдельные материалы для разделов 3–5; их интеграция в 78-страничный отчёт ждёт решения пользователя.

## Git и файлы

- Рабочая папка: `C:\Users\aibek\.codex\worktrees\semester-preview\Timetable-App`. Имя каталога историческое. Рабочая ветка — `codex/timetable-assistant`, отслеживает `origin/codex/timetable-assistant`.
- HEAD: `d5dfbaef3355114566ca86441ea4ee0efff55497` — Include timetable planning assistant in deployment branch. При подготовке передачи обе удалённые ветки, `codex/timetable-assistant` и подключённая к Render `codex/semester-preview`, указывали на этот коммит. Репозиторий: https://github.com/Chieftain36/timetable-app
- Перед созданием этого файла изменения отслеживаемых файлов отсутствовали. Неотслеживаемые: `tmp/`, `tools/build_second_video.ps1`; теперь также `HANDOFF.md`. Материалы в `output/` и локальном runtime не считай частью свежего клона. Не добавляй временные каталоги, дампы, персональные данные и секреты в Git.
- `index.html` — интерфейс на HTML/CSS/vanilla JS. `main.py`, `models.py`, `auth.py`, `database.py` — HTTP API, валидация, JWT/роли, соединения и транзакции. `schema.sql`, `migrations/` — физическая схема и обновления.
- `scheduler.py` — детерминированный решатель; `planning.py` — рабочее и опубликованное расписания, настройки и API ассистента; `timetable_assistant.py` — пояснения и необязательная локальная модель. `university_data.py`, `sprint6.py`, `sprint7.py`, `audit_history.py`, `timetable_exports.py` — импорт, функции поздних спринтов, история и экспорт.

## Что проверено

| Где и как | Результат последней проверки в сессии |
|---|---|
| Локальный PostgreSQL 18, SQL к базе timetable_semester_preview_20261126 | 1 488 импортированных встреч, 168 аудиторий, 157 пользователей, 20 рабочих размещений. Это источник переноса. Более старые ориентиры 746/133 относятся к другому стенду. |
| Render, проект Timetable → Production | Веб-сервис timetable-app, БД timetable-db, Frankfurt. До переноса в БД было 2 пользователя и 0 импортированных встреч, аудиторий и рабочих размещений. Вход студента возвращал 401. |
| Перенос в Render | Одна транзакция с проверкой числа строк по таблицам, сохранением существующего администратора и сопоставлением идентификаторов аккаунтов. После фиксации: 158 пользователей, 150 профилей преподавателей, 161 курс, 168 аудиторий, 84 интервала, 950 секций, 1 488 импортированных встреч, 20 рабочих размещений, 4 версии, 5 заявок и 462 события аудита. Разница в числе пользователей ожидаема. Повторно импортировать поверх заполненной БД не нужно. |
| Публичный HTTPS API | Успешный вход студента и администратора; запрос студента к GET /api/v1/planning/timetable?source=published вернул 18 записей. На POST /api/v1/planning/assistant администратор получил status=feasible и answer_source=built_in. Это проверка возможности генерации без записи расписания. |
| Что остаётся непроверенным | Полный набор тестов после публикации, все 35 историй в публичном браузере и ответ Ollama на Render. Вызов генеративной модели не подтверждён. При простое бесплатный Render может запускаться около минуты. |

## Запуск на компьютере Айбека (PowerShell)

Открой новое окно PowerShell без заданного DATABASE_URL от Render. Вторая папка ниже содержит локальный кластер и Python. Пропуск DatabaseName выбирает **другую**, более старую демобазу.

```powershell
Set-Location -LiteralPath 'C:\Users\aibek\.codex\worktrees\semester-preview\Timetable-App'
$rt = 'C:\Users\aibek\Desktop\Lessons\FALL 2026\INF 451\Timetable-App\test-results'
$py = Join-Path $rt 'demo-native-venv\Scripts\python.exe'
.\start-defense.ps1 -DatabaseName timetable_semester_preview_20261126 -RuntimeDirectory $rt -PythonPath $py -Port 8000
```

Открой http://localhost:8000/. PostgreSQL слушает 127.0.0.1:55443. Для прежнего preview на 8003 подставь этот порт в команду запуска. Проверка уже работающего preview из второго окна с теми же переменными: `.\start-defense.ps1 -RuntimeDirectory $rt -PythonPath $py -Port 8003 -VerifyDemo`. Скрипт выбирает профиль проверки по порту; при несовпадении счётчиков сначала сверь профиль и имя базы. Для обычного старта не требуются флаги миграции или повторного импорта.

## Тесты

Из корня проекта, в отдельной тестовой оболочке. Интеграционные тесты с реальным PostgreSQL запускай только с изолированной одноразовой тестовой базой. Команды ниже — инструкция, а не утверждение о свежем успешном прогоне.

```powershell
Remove-Item Env:SPRINT2_TEST_DSN -ErrorAction SilentlyContinue
Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
& $py -m pytest -q
# Если нужны только тесты планирования:
& $py -m pytest -q test_planning.py
# Для UI, после установки Node.js и зависимостей проекта:
npm test
```

При отсутствии тестового DSN часть интеграционных проверок пропускается. Все пути JS-скриптов в цепочке npm test найдены при подготовке передачи; сам npm test здесь не запускался. См. package.json, docs/SECURITY_AND_TESTS.md, test_app.py, test_planning.py, test_sprint7.py и tests/. Не вызывай генерацию с replace_existing=true на данных для защиты: операция заменяет рабочие размещения.

## Документация и модель данных

Пути ниже относительно корня worktree.

- Полный проверенный PDF с ранее встроенной ER-диаграммой: `output/pdf/Final submission/Project 6 - Final with ER Diagram.pdf` (78 страниц, рисунок 2 на странице 6). В каталоге сейчас присутствуют `Project 6 documentation - 07-P.docx` и `Project_documentation.docx`; перед редактированием проверь раздел 4 в нужном Word-файле. Имя последней PDF-копии не гарантирует одноимённый DOCX.
- Отдельные материалы по референсам: `output/pdf/Design review/Architecture - Data model - UI design.pdf`. Последняя спецификация с Mermaid: `output/Architecture specification/Timetable architecture.md`, рядом HTML и PDF. Таблица историй: `C:\Users\aibek\Downloads\Telegram Desktop\1_6_Intelligent_University (4).xlsx`. Требования: `C:\Users\aibek\Downloads\Project Documentation Requirements 2024.pdf`.
- **Фактическая БД:** физическая ER-диаграмма в `output/pdf/Final submission/Timetable - Full ER Diagram.svg` описывает 21 таблицу и 33 внешних ключа по schema.sql. Рабочие размещения — schedules; импорт — university_imports / university_sections / university_meetings. Версии используют timetable_versions.entries (JSONB); заявки хранят original/proposed, аудит — before/after.
- **Предложенная 3NF:** TERM и COURSE_SECTION выделяют семестр и секцию; TEACHING_ASSIGNMENT связывает секцию и преподавателя; DRAFT_PLACEMENT держит ссылки на назначение, комнату и слот. VERSION_ENTRY представляет строки версии отдельно, CHANGE_REQUEST ссылается на исходную строку, AUDIT_FIELD_CHANGE хранит изменения полей. Это проектная рекомендация, а не миграция или описание уже развёрнутых таблиц.

## Договорённости и ограничения

Для общения — русский; отчёт, диаграммы и материалы защиты — английский. Использовать предоставленные данные SDU, реальные названия предметов и секций. При совпадении курсов между PDF приоритет у файла с меньшим номером, для неполных версий использовать исправленные файлы. В справке о наличии аудиторий Free/Occupied относится к временному интервалу выбранного расписания. Ассистент проверяет и объясняет планирование; расписание строит решатель. Проверяй поле answer_source перед заявлениями об использовании модели.

Для преподавателя использовать публичную ссылку. Не переносить учётные данные в новый чат или отчёт. В предыдущей переписке раскрывались реквизиты подключения и сторонний токен; ротация не подтверждена. Этот файл содержит только сведения для продолжения работы. Доступы владелец управляет отдельно.

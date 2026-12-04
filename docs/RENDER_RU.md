# Развёртывание Sprint 7 на Render

Используйте GitHub-репозиторий `Chieftain36/timetable-app` и ветку `codex/semester-preview`. В Render понадобятся два сервиса в одном регионе: PostgreSQL и Docker Web Service.

## 1. Проект и новая база

1. Откройте Render Dashboard и выберите **New → Project**. Назовите проект **Timetable Sprint 7**, а первый environment — **Production**.
2. Выберите **New → Postgres**. Укажите имя **timetable-sprint7-db**, созданный проект, environment **Production** и нужный регион. Дождитесь статуса **Available**.
3. Сверьте план до создания. Бесплатный экземпляр PostgreSQL действует 30 дней. В одном workspace разрешён один активный бесплатный экземпляр. Если он уже занят и доступен, можно создать отдельную базу внутри него командой `CREATE DATABASE timetable_sprint7;`. Переподключитесь к этой базе и замените имя базы в конце обоих URL. Срок действия экземпляра при этом остаётся прежним.

[Создание проекта](https://render.com/docs/projects) · [Создание PostgreSQL](https://render.com/docs/postgresql-creating-connecting) · [Бесплатные сервисы](https://render.com/docs/free)

## 2. Инициализация базы

1. На странице **Info** новой базы откройте раздел подключения. Для PowerShell используйте внешний адрес сервера, имя новой базы и имя пользователя. `psql` запросит пароль отдельно.

   ```powershell
   & 'C:/Program Files/PostgreSQL/18/bin/psql.exe' 'host=EXTERNAL_HOST port=5432 dbname=NEW_DB_NAME user=DB_USER sslmode=require' -W
   ```

   Замените путь к `psql.exe`, если установлен другой выпуск PostgreSQL. **EXTERNAL_HOST** — полное доменное имя из внешнего URL.
2. Сверьте имя базы и адрес в выводе `\conninfo`. В сессии `psql` выполните команды ниже. Замените путь на абсолютный путь к `schema.sql` из актуальной ветки.

   ```text
   \set ON_ERROR_STOP on
   \i 'C:/path/to/Timetable-App/schema.sql'
   SELECT current_database(), to_regclass('public.timetable_versions');
   \q
   ```

3. Убедитесь, что запрос вернул имя новой базы и таблицу `timetable_versions`. `schema.sql` создаёт пустую схему со всеми таблицами. Для демонстрации загрузите в неё синтетические наборы данных отдельно.

[Подключение к базе](https://render.com/docs/postgresql-creating-connecting) · [Поддерживаемые расширения PostgreSQL](https://render.com/docs/postgresql-extensions)

## 3. Публичный веб-сервис

Выберите **New → Web Service**, подключите GitHub и выберите `Chieftain36/timetable-app`.

| Поле | Значение |
| --- | --- |
| Name | `timetable-sprint7` или свободное имя |
| Project / Environment | **Timetable Sprint 7 / Production** |
| Branch | `codex/semester-preview` |
| Region | Тот же, что у PostgreSQL |
| Language | **Docker** |
| Root Directory | Пустое поле |
| Dockerfile Path | `./Dockerfile` |
| Health Check Path | `/` |

В **Environment Variables** добавьте следующие значения.

| Переменная | Значение |
| --- | --- |
| `DATABASE_URL` | **Internal Database URL** новой PostgreSQL из Render |
| `JWT_SECRET_KEY` | Новый случайный ключ от 32 символов |
| `BOOTSTRAP_ADMIN_EMAIL` | Email первого администратора |
| `BOOTSTRAP_ADMIN_PASSWORD` | Новый уникальный пароль первого администратора |
| `PORT` | `8000` |

Нажмите **Deploy Web Service**. Render соберёт Docker-образ и покажет публичный адрес `*.onrender.com` после запуска.

[Сборка Docker на Render](https://render.com/docs/docker) · [Настройка веб-сервиса](https://render.com/docs/web-services)

## 4. Проверка по публичному адресу

1. Откройте URL в приватном окне. Войдите под созданным администратором и откройте **Weekly timetable** и **Timetable insights**.
2. Добавьте тестового студента и преподавателя, подготовьте синтетическое расписание и опубликуйте его. Убедитесь, что обе роли видят свои занятия через публичную ссылку.
3. Перед отключением старой версии проверьте ссылку с другого устройства. Для бесплатного веб-сервиса первый запрос после простоя может занять около минуты.

[Поведение бесплатного веб-сервиса](https://render.com/docs/free#free-web-services)

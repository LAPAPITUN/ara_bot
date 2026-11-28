# Бот магазина автозапчастей

Telegram-бот на aiogram 3. Меню, заявка в три шага, новости с рассылкой и команды администратора. Отвечает только в личных чатах.

Данные лежат в SQLite (`shop.db`): пользователи, заявки, новости и счётчик антиспама. В Docker база хранится в томе `bot-data` и не пропадает при пересборке образа.

## Что нужно заранее

- Docker и Docker Compose v2 (`docker compose`, не отдельный `docker-compose`)
- Файл `.env` в корне проекта

```
BOT_TOKEN=токен_от_BotFather
ADMIN_ID=числовой_id_админа
```

Токен и id не коммитьте. Оба значения обязательны: без них процесс сразу завершится.

Старые `users.txt`, `orders.txt` и `news.txt` бот без Docker ищет рядом с `bot.py`. В контейнере он читает их из `/data`. Скопируйте файлы в том и перезапустите бота, пока база ещё пустая:

```powershell
docker compose up -d
docker compose cp .\users.txt bot:/data/users.txt
docker compose cp .\orders.txt bot:/data/orders.txt
docker compose cp .\news.txt bot:/data/news.txt
docker compose restart
```

Импорт выполняется один раз, только если в базе ещё нет отметки о переносе. Повторный restart файлы заново не дублирует.

## Docker

Все команды выполняются из корня проекта, где лежит `compose.yaml`.

### Первый запуск и старт

Собрать образ и запустить бота в фоне:

```bash
docker compose up -d --build
```

Если образ уже собран и нужно просто поднять остановленный стек:

```bash
docker compose up -d
```

Посмотреть, что контейнер работает:

```bash
docker compose ps
```

Логи в реальном времени (выход — Ctrl+C, контейнер при этом не останавливается):

```bash
docker compose logs -f
```

Последние 100 строк:

```bash
docker compose logs --tail 100
```

### Остановка

Остановить контейнеры, не удаляя том с базой:

```bash
docker compose stop
```

Остановить и удалить контейнеры. Том `bot-data` остаётся:

```bash
docker compose down
```

Снова запустить после `stop` или `down`:

```bash
docker compose up -d
```

### Обновление

Подтянуть новый код и перезапустить уже собранный сервис (если менялся только код на этой машине, без чужого registry):

```bash
git pull
docker compose up -d --build
```

Перезапуск без пересборки, если менялся только `.env`:

```bash
docker compose up -d --force-recreate
```

### Пересборка

Пересобрать образ и заменить контейнер:

```bash
docker compose build --no-cache
docker compose up -d
```

Короткая форма, когда кэш сборки ещё полезен:

```bash
docker compose up -d --build
```

Команда `down` базу не стирает. Том удалится только явно:

```bash
docker compose down -v
```

После `-v` заявки и пользователи в Docker пропадут.

Зайти в контейнер:

```bash
docker compose exec bot sh
```

## Локальный запуск без Docker

```bash
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python bot.py
```

На Linux и macOS активация такая: `source venv/bin/activate`. База появится рядом с `bot.py`, если не задан `DATA_DIR`.

## Команды бота

Для администратора (`ADMIN_ID`):

- `/news` — создать новость и разослать её
- `/stats` — пользователи, заявки, новости
- `/last` — последние заявки
- `/users` — число пользователей
- `/export` — файл со всеми заявками
- `/cancel` — отменить текущий шаг

Клиенту достаточно `/start` и кнопок меню.

## Git

Ниже обычный цикл. Сообщения коммитов пишите по смыслу изменения.

Посмотреть состояние и что именно изменилось:

```bash
git status
git diff
```

Забрать историю, если репозиторий ещё не склонирован:

```bash
git clone <url-репозитория>
cd ara_bot
```

Обновить локальную ветку с сервера:

```bash
git pull
```

Новая ветка под задачу:

```bash
git switch -c feature/имя-задачи
```

Вернуться на основную ветку:

```bash
git switch main
```

Добавить файлы и зафиксировать. `.env`, `shop.db` и каталог `data/` в коммит не входят: они в `.gitignore`.

```bash
git add bot.py compose.yaml Dockerfile
git commit -m "Кратко, зачем это изменение"
```

Отправить ветку на сервер:

```bash
git push -u origin HEAD
```

Посмотреть последние коммиты:

```bash
git log --oneline -15
```

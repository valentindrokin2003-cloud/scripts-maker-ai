# CRM-интеграция: запуск и использование

Эта инструкция описывает, как запустить связку **Sber CRM → B2B Script Agent**
на ветке `feature/crm-integration`.

---

## Что это даёт

Вместо ручной загрузки Excel-брифа — список «Подбор контрагентов B2B»
запросов подтягивается напрямую из Sber CRM. Один клик — и пайплайн
автоматически:

1. Скачивает ТЗ из карточки запроса
2. Подмешивает в копию Excel надёжные `name` + `INN` из CRM
3. Прогоняет 7-шаговый пайплайн (DeepSeek + словари + OKVED)
4. Сохраняет готовый `.ipynb` в `output/`

---

## 1. Установка зависимостей (один раз)

```bash
cd ~/Projects/scripts-maker-ai
git checkout feature/crm-integration

# создать и активировать venv (если ещё нет)
python3 -m venv .venv
source .venv/bin/activate

# поставить все Python-зависимости
pip install -r requirements.txt

# скачать браузерный движок для Playwright (~150 MB, один раз)
playwright install chromium
```

---

## 2. Ключ DeepSeek

Если ещё нет `.env`:

```bash
cp .env.example .env
```

Открой `.env` и впиши ключ:

```
DEEPSEEK_API_KEY=sk-...
```

Получить ключ: https://platform.deepseek.com/

---

## 3. Первый вход в Sber CRM (один раз)

Cookie-токен живёт несколько недель. Обновлять надо редко.

**Вариант A — через Web UI (рекомендуется):**

1. Запусти сервер (см. раздел 4)
2. Открой `http://127.0.0.1:8765/crm`
3. Если cookies истекли — автоматически появится модалка
   «Вход в Sber CRM» с кнопкой
4. Нажми кнопку → откроется отдельное окно браузера
5. Пройди Sber ID (SMS или приложение)
6. Окно закроется само, страница обновится

**Вариант B — через CLI (если UI недоступен):**

```bash
python scripts/sbercrm_login.py
```

Откроется браузер, после входа auth state сохранится в `~/.sbercrm/auth.json`.

---

## 4. Запуск сервера

```bash
cd ~/Projects/scripts-maker-ai
source .venv/bin/activate
export SBERCRM_VERIFY_SSL=0       # важно: корпоративный CA Сбера
python3 ui_server.py
```

В логе должно появиться:

```
B2B Script UI is running at http://127.0.0.1:8765
```

Дополнительные опции:

```bash
# открыть доступ с других машин в сети
python3 ui_server.py --host 0.0.0.0 --port 8765

# ограничить размер загрузок
MAX_UPLOAD_BYTES=26214400 python3 ui_server.py
```

---

## 5. Использование

### Web UI

| URL | Что |
|---|---|
| http://127.0.0.1:8765/ | Старый UI — ручная загрузка Excel |
| http://127.0.0.1:8765/crm | **CRM UI** — список запросов, обработка в 1 клик |

На `/crm`:

1. Слева — список свежих «Подбор контрагентов B2B» (50 штук, последние сверху)
2. Фильтр по организации/номеру
3. Клик по строке → справа карточка: ИНН, контакты, комментарий, файлы
4. Кнопка **«Обработать ТЗ»** → запускает пайплайн
5. Прогресс-бар и 7 шагов — как обычно
6. По завершении — кнопка **«Скачать notebook»**

Бейдж в правом верхнем углу показывает статус CRM:
- 🟢 «CRM подключена»
- 🔴 «CRM: нет входа» — кликни чтобы перелогиниться
- 🟡 «Проверяю…»

### CLI (без UI)

```bash
# Список 20 свежих B2B-запросов
python scripts/crm_sync.py list

# Детали конкретной записи (файлы, ИНН, комментарий)
python scripts/crm_sync.py show <record_id>

# Скачать ТЗ + обогатить + прогнать пайплайн
python scripts/crm_sync.py process <record_id>

# Указать свою папку для результата
python scripts/crm_sync.py process <record_id> --output-dir output/my_run

# Пропустить проверку доступности DeepSeek API
python scripts/crm_sync.py process <record_id> --skip-api-check
```

---

## 6. Куда что сохраняется

```
~/Projects/scripts-maker-ai/
├── .runtime/crm/<record_id>/downloads/
│   ├── <name>.xlsx                  ← оригинал ТЗ из CRM
│   └── <name>_enriched.xlsx         ← копия с вписанными ИНН+названием
│
├── output/crm/<record_id>/
│   └── <name>_script.ipynb          ← готовый notebook
│
├── output/ui/
│   └── <name>_script.ipynb          ← копия для скачивания из Web UI
│
└── logs/
    ├── agent_<timestamp>.log        ← лог пайплайна
    └── sbercrm_login_<ts>.log       ← лог входа в CRM (для отладки)
```

Все эти папки уже в `.gitignore` — клиентские данные (чужие ИНН, ТЗ) в
репозиторий не попадают.

---

## 7. Типовые проблемы

| Симптом | Причина / фикс |
|---|---|
| `Auth file not found` | Не залогинился — см. раздел 3 |
| `SSL: CERTIFICATE_VERIFY_FAILED` | Забыл `export SBERCRM_VERIFY_SSL=0` |
| `DEEPSEEK_API_KEY не задан` | Нет `.env` или ключа — см. раздел 2 |
| `playwright not installed` или `Please run playwright install` | `playwright install chromium` — см. раздел 1 |
| Модалка логина не закрывается | Подожди 5-10 сек после входа. Если зависла — смотри `logs/sbercrm_login_*.log` |
| Timeout при обращении к CRM | CRM тормозит. Retry уже встроен (3 попытки), но если совсем плохо — попробуй позже |
| `ModuleNotFoundError: No module named 'src'` | Скрипт запущен не из корня проекта, или не активирован venv |
| В карточке CRM нет Excel-файла | Аналитик не приложил ТЗ. Обработать не получится, нужно просить приложить |

---

## 8. Architecture (кратко)

```
                ┌──────────────────────────────────┐
                │  ui_server.py (HTTP, stdlib)     │
                │  /crm → web/crm.html + JS        │
                └──────┬────────────────────┬──────┘
                       │ /api/crm/*          │ spawn subprocess
                       ▼                     ▼
        ┌────────────────────────┐  ┌─────────────────────┐
        │ src/crm_client.py      │  │ scripts/            │
        │  - list_b2b_requests   │  │  sbercrm_login.py   │
        │  - get_request         │  │  (headed Playwright │
        │  - list_files          │  │   для re-login)     │
        │  - download_file       │  └─────────────────────┘
        └────────┬───────────────┘
                 │ xlsx bytes
                 ▼
        ┌────────────────────────┐
        │ src/excel_enricher.py  │  ← вписывает name + INN в копию Excel
        └────────┬───────────────┘
                 │ enriched xlsx
                 ▼
        ┌────────────────────────┐
        │ src/pipeline.py        │  ← 7-шаговый DeepSeek-агент
        │  run_pipeline(...)     │
        └────────┬───────────────┘
                 │ .ipynb
                 ▼
              output/
```

Полный технический отчёт по исследованию CRM API — в
`~/Downloads/sbercrm_integration_report.md`.

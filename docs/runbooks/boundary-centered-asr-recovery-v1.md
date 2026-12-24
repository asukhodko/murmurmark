# Проверка стыков ASR

[Решение: DO_NOT_PROMOTE](../research/2026-12-24-boundary-centered-asr-recovery-v1.md) ·
[Контракт](../contracts/boundary-centered-asr-recovery-v1.md).
Для обычной встречи ничего запускать не надо. Эксперимент не входит
в установленный CLI; запускай его только из исходного репозитория.

## Готовая проверка

Работай офлайн в локальной копии с исходным архивом. Потребуются та же
версия Python и библиотеки, `whisper-cli` и исходная модель. Не обновляй
публикации и не возобновляй встречи специально ради этой проверки.

```bash
source .venv/bin/activate
P=sessions/_reports/boundary-centered-asr-recovery-v1/private
RUN=scripts/audit-boundary-centered-asr.py
python -B scripts/check-boundary-asr-recovery.py
shasum -a 256 "$P/inputs.json" "$P/seal.json" "$P/control/summary.json"
```

Контрольные суммы исходного опыта в порядке команды:

```text
539ef6a2d665fdc7e007556afad0f72f93af678e5f5e92a35a1a1ec3926d44bc
99b4821163fdc6805a02413f07e73f29ce144dcf2cc291f1b9d05c38f805ed21
6e03edc8105d115d630ac0cc6d59afcfda33961d2599d2e853334f9030fc9ae8
```

Повтор использует только существующие ответы модели. Указанные параметры
относятся к исходному замеру, не меняют конфигурацию встреч и не предназначены
для обхода более строгих ограничений. При несовпадении профиля эксперимент
следует остановить, а не повышать лимиты.

```bash
SEAL=99b4821163fdc6805a02413f07e73f29ce144dcf2cc291f1b9d05c38f805ed21
MURMURMARK_RESOURCE_PROFILE=opportunistic MURMURMARK_MAX_COMPUTE_THREADS=3 \
  python -B "$RUN" replay --seal-sha256 "$SEAL"
```

Успех: шесть встреч, 462 стыка, 33 попадания, 0 вызовов, тот же `digest`.
Исходная стоимость хранится в `control/*.timing.json`, её привязка
к результатам в `control/measurement.json`. Повтор не является холодным запуском.
`control/H*.md` содержит речь и не предназначен для Git или для слепого ревью.

## Если исходное аудио уже удалено

Штатная очистка может удалить входы незакреплённых встреч. Этот опыт не
закрепляет сессии и не создаёт вторую копию звука. Пока сохранён приватный
каталог `control`, можно проверить **только основание отказа** по результатам
этого запуска, без модели, кэша и исходных записей:

```bash
python3 -I -B - <<'PY'
from hashlib import sha256
import json
from pathlib import Path

root = Path("sessions/_reports/boundary-centered-asr-recovery-v1/private/control")

def checked(name, digest):
    data = (root / name).read_bytes()
    if sha256(data).hexdigest() != digest:
        raise SystemExit(f"Несовпадение SHA-256: {name}")
    return json.loads(data)

report = checked("summary.json", "6e03edc8105d115d630ac0cc6d59afcfda33961d2599d2e853334f9030fc9ae8")
counts = []
joins = 0
for label, digest in report["cases"].items():
    case = checked(label + ".json", digest)
    joins += sum(len(group) for group in case["events"].values())
    counts.append(sum(row["id"].startswith("recovery_")
                      for group in case["shadow"].values() for row in group))
affected = sum(n > 0 for n in counts)
print(len(counts), joins, sum(counts), affected)
if len(counts) < 6 or joins < 300 or (sum(counts) >= 10 and affected >= 3):
    raise SystemExit("Недостаточно оснований для отказа по числу вставок")
print("DO_NOT_PROMOTE")
PY
```

Ожидается `6 462 1 1`: встречи, стыки, вставки и встречи со вставками.
Это верхняя граница эффекта. Такая проверка не заменяет повтор с аудио,
прослушивание, измерение стоимости или оценку правильности слов.

## Прямые ответы

Для этого решения они необязательны. При отдельном исследовании попроси
слушателя, который не видел гипотез, работать в интерактивном терминале macOS:

```bash
python -B scripts/review-boundary-asr.py progress
python -B scripts/review-boundary-asr.py review --limit 5
```

Введи дословно услышанное на целевой дорожке. Стык на шестой секунде.
`/r` повторяет фрагмент, `/b` проигрывает вторую дорожку и затем целевую,
`/s` тишина, `/e` эхо, `/m` смесь, `/i` неразборчиво, `/x` непригодно,
`/q` выход. Поддержана русская раскладка; история хранит команды повтора,
а не расшифровки. Каждый ответ сохраняется отдельно от review встреч.
Не присваивай наблюдениям агента статус ответа человека.

## Новый опыт

Только в отдельном защищённом архиве, в котором ещё нет результатов
этого опыта. До просмотра контрольных оценок зафиксируй [протокол](../project/2026-12-24-boundary-centered-asr-recovery.md),
одну встречу разработки и минимум шесть новых контролей целиком.
Нужны исходные CAF и подготовленный звук, все отчёты окон, публикации,
а также предыдущий `_reports/overlap-aware-asr-chunk-reconciliation-v1/private/freeze.json`.
Укажи абсолютный путь к корню сессий без симлинков, имена каталогов
без префикса `sessions/`. Пример для Bash, переменные задаются до запуска:

```bash
set -eu
RUN=scripts/audit-boundary-centered-asr.py
python -B "$RUN" freeze --sessions-root "$ARCHIVE" --development "$D" \
  --control "$H1" "$H2" "$H3" "$H4" "$H5" "$H6"
python -B "$RUN" development --sessions-root "$ARCHIVE"
```

Сверь состав, отпечатки входов и разработку. Присвой `INPUT_SHA` ранее
записанное значение из `freeze`, а не результат пересчёта неизвестных файлов.

```bash
python -B "$RUN" seal --sessions-root "$ARCHIVE" --inputs-sha256 "$INPUT_SHA"
```

Запиши выведенный `SEAL` до чтения H. Для возобновления повторяй `control`
с тем же ключом. Строки встреч показывают фактические вызовы этого запуска.
В итоговой сводке `control` у завершённых встреч остаются исходные замеры,
а `replay` показывает стоимость проверки. Не удаляй кэш и не подменяй контроль.

```bash
python -B "$RUN" control --sessions-root "$ARCHIVE" --seal-sha256 "$SEAL"
python -B "$RUN" replay --sessions-root "$ARCHIVE" --seal-sha256 "$SEAL"
```

Изменились версия, данные, кэш или результаты? Не переписывай отпечатки.
Сохрани отказ и выясни причину. При неполных данных нет оценки точности.
Откат эксперимента не требует записи в сессию: штатный читатель никогда
не выбирает `shadow`. Возвращайся к `murmurmark transcript "$SESSION"`.

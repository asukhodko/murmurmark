# Review Safety And Compute Accounting

Updated: 2026-10-07. Maintenance within Bounded Evidence Compute v1, not producer promotion.

## План И Критерии

| Работа | Проверяемый результат | Состояние |
| --- | --- | --- |
| Защитить короткое Me от необоснованного auto-keep | Совпадающие mic/remote слова без независимой local активности остаются needs_review, включая remote + silence | Реализовано, synthetic и saved-evidence replay пройдены |
| Убрать повторную подготовку при автоматическом apply | Lifecycle применяет только fingerprint-bound preview, не пересобирает clips и не запускает judges повторно | Реализовано, CLI/helper tests пройдены |
| Оставить время для применения | Preview получает остаток optional budget за вычетом min(30s, 30% остатка) | Реализовано, budget tests пройдены |
| Отделить прогноз от записанных решений | Очередь, потенциальное закрытие, projected remainder и actual writes различимы; секунды не выдаются за время работы человека | Реализовано, tests пройдены |
| Сохранять историю вычислений judge | Отдельные run records, реальные model calls, lazy decode wall/CPU, cache hits; cached-only refresh не стирает предыдущий run | Реализовано, synthetic cache/interrupt tests пройдены |
| Проверить регрессии и согласовать план | Полный check suite, privacy/planning checks, raw/text conservation | Пройдено; после финальной правки accounting повторены профильные проверки и smoke |

## Устройство

```text
bounded enrichment -> existing scoped evidence
    -> preview (no new judge/Target-Me inference; reserve apply budget)
    -> current content fingerprint?
         yes -> atomic decisions -> one profile materialization -> cached final refresh
         no  -> no decision writes; explicit stale-preview failure

judge invocation -> unique run record -> measured decode calls / cache hits
    -> current summary pointing to this run; earlier records remain
```

`review suggested apply --prepared-only` проверяет SHA-256 workspace, template, прежних решений,
answer sheets, lane manifests, selected dialogue, clips и зависимостей evidence/implementation.
Перед записью проверка повторяется. Отсутствующий или изменённый preview не разрешает применение.
JSON/JSONL решений и отчёт публикуются через временный файл и atomic replace; это не одна общая
транзакция двух файлов. После прерывания решения могут быть записаны, а отчёт ещё нет: повторный
старый preview не применяется, остаток восстанавливается из сохранённых решений.

Обычная явная `review suggested apply` сохраняет прежнюю подготовку и bounded convergence.
Lifecycle использует prepared-only и один проход: новые вопросы требуют нового preview.
Reserve не гарантирует завершение apply за 30 секунд; deadline и сохранение checkpoint остаются.

Сверка отчётов различает unanswered progress и unresolved snapshot: ответ `needs_review` не закрывает
вопрос, явный `skip` сохраняет прежний контракт очереди. Неизвестная длительность остаётся `null`,
не нулём и не старым числом из readiness. Отсутствие suggested report не означает пустую очередь.

Guard запрещает только `keep_me`, когда короткий mic decode совпадает с remote, speaker-state
достаточно покрывает интервал, local/double-talk активность почти отсутствует и независимого
group-local подтверждения нет. Тишина вокруг remote-речи не является local evidence. Это не новый
детектор эха и не основание удалить слова. Genuine short answers, negation, unique local continuation
и подтверждённый double-talk проверяются отдельными положительными synthetic controls.

`faster_whisper_judge_runs/<run-id>.json` хранит только работу stronger-audio judge. Неучтённый старый
summary архивируется как legacy без выдуманного cumulative времени. Незавершённая запись вызова
означает неизвестный итог, не нулевую стоимость. Primary/current-micro/shadow-micro по-прежнему имеют
лишь внешние activity observations: эти счётчики нельзя складывать с judge timings как точный total.

## Проверка На Сохранённых Данных

Три доступные сессии: 236/512/431 source utterances и 11/17/21 canonical judge rows. Проверены
49 сохранённых решений без нового ASR: одно `keep_me` стало `needs_review`; остальные 48 не изменились.
Новых keep/drop нет. Raw, исходные ASR JSON, selected dialogue и сохранённые judge inputs проверены
по SHA-256. Сессии, ответы пользователя и публикации не переписывались.

Приватные baseline и replay: `sessions/_reports/review-safety-2026-10-07/`.
Воспроизведение: `scripts/check-transcript-evidence-repair-corpus.py --check-judge-safety` с явными
`--baseline` и `--out`. Это replay классификатора, не проверка слов или голосов прослушиванием.

## Проверки И Ограничения

- `scripts/check.sh` пройден, включая Swift tests, lint, Python checks, CLI smoke и release acceptance.
- После финального согласования queue accounting повторены `check-session-state-reconciliation.py`,
  `check-session-quality-reconciliation.py`, `check-enrichment-coherence.py`,
  `check-suggested-review-preview.py`, `check-review-queue-snapshot.py`, `check-review-publication.py`
  и `scripts/smoke-fixture.sh`; все пройдены. Добавлена регрессия для answered-but-unresolved и null duration.
- Debug/release собраны; release self-test пройден. Новые проверки подготовленного apply и judge ledger
  проверены на Python 3.12 и системном Python 3.9; compile и diff checks пройдены.
- Повторная полная обработка реальной встречи, новое прослушивание и wall-clock сравнение cold/warm
  не выполнялись. Удалена повторная работа при apply, но ускорение полного lifecycle пока не измерено.

## Следующий Пакет

1. **Скорость основного ASR.** Зафиксировать новый producer qualification corpus со всеми прежними
   negative/fallback controls. После допуска добавить точные primary/current/shadow model-call counters
   и exact-PCM reuse. Измерить cold/warm lifecycle при неизменном resource profile. Пока DO_NOT_PROMOTE:
   raw отсутствует у 11/12 старых qualification sessions; короткие canaries не заменяют этот gate.
2. **Принадлежность слов.** Собрать targeted двухдорожечные примеры short Me, повторов, перебиваний,
   отрицаний и уникального продолжения. Independent word truth должна подтвердить выбор слов внутри
   точного интервала. Контекст, семантика и согласие разных mic-ASR не являются достаточным доказательством.
3. **Однородность голосовых кластеров.** Проверять устойчивость одного голоса внутри каждого кластера,
   boundary/minority/overlap и abstention на direct voice truth. Высокое coverage не доказывает purity.
   Жалоба на один label в разных докладах задаёт кандидаты для проверки, не разрешение объединять,
   разделять или именовать людей по содержанию речи.
4. **Стоимость ручной проверки.** Сохранить общие listening contexts с отдельными решениями. Считать
   unresolved questions, approximate-time display notices и union audio раздельно. Новый guard может
   увеличить очередь на одну строку: это исправление уверенности, а не измеренное падение качества.

Не менять capture, raw, resource profile, frozen ASR/selector hashes, Echo policy, speaker thresholds
или export gates в рамках этого ремонта. Отображение per-turn warnings уже исправлено; не ставить
его заново. Bounded Evidence Compute остаётся единственной текущей целью.

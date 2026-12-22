# Current Goal

Updated: 2026-12-22

This document expands the single executable goal from `docs/roadmap/murmurmark-cli-roadmap.plan.yaml`.
`scripts/check-planning-consistency.py` keeps the README, roadmap and OpsKarta wording aligned.

## Modern Remote Diarization v1

OpsKarta nearest goal: Modern Remote Diarization v1: подготовить независимый эталон и сравнить локальное разделение голосов с Coverage v3 на тех же словах и интервалах. Проверить смешение, редкие голоса и наложения, не подменяя точность покрытием.

[Durable Attributed Transcript & Archive Recovery v1](2026-12-22-durable-attributed-transcript.md)
восстановил чтение 73 публикаций. Номера снова видны у всех 128 ранее атрибутированных
встреч из 135. Их правильность по аудио этим не проверена.

## Критерии завершения

1. Начать с **Transcript Quality Benchmark v1**. Разделить разработку и контроль по целым
   встречам. До испытаний зафиксировать состав, SHA-256, доступность аудио, разметку,
   соответствие анонимных голосов, критерии допуска, пороги и ресурсные ограничения.
   Не выбирать фрагменты только из очереди review. Развести ручной эталон и диагностику.
2. Сравнить Coverage v3 и локальных кандидатов на одинаковом аудио, словах и интервалах.
   Не использовать имена, содержание разговора или тестовую разметку для назначения голосов.
   Не изменять исходные записи, транскрипции и решения пользователя.
3. Измерить смешение и дробление кластеров, ошибки границ, потерю коротких и редких
   реплик, ложные назначения, пропуски и одновременную речь. DER/JER только при сплошной
   разметке. Отдельно показать стоимость, время до результата и случаи отказа.
4. Разрешить `PROMOTE` только после прохождения замороженных критериев на отложенных
   встречах без потери слов, ролей, хронологии, review или доступности публикации.
   При регрессии (`DO_NOT_PROMOTE`) или недостатке эталона (`REFERENCE_INSUFFICIENT`)
   оставить Coverage v3 и назвать точное ограничение.
5. Сохранить воспроизводимую приватную сверку и обезличенный результат. Пройти проверки
   регрессий, сборки, поставки, планов и OpsKarta; согласовать документацию со статусом.

## Следующие этапы

**Local ASR Engine Comparison v1**: сравнить локальные движки на одинаковом входе.
[Аудит Human-Reviewed Lexical Seed](../research/2026-12-22-lexical-seed-lineage-v1.md)
завершён отдельно: 24/24 цепочки прослежены, слепая разметка остаётся на 8/28.
[Стыки окон Whisper](../research/2026-12-22-overlap-aware-asr-chunk-reconciliation-v1.md):
`DO_NOT_PROMOTE`, 0 правок на 592 контрольных стыках. Сравнивать движки на одинаковых
границах. Отдельно проверить возможные пропуски на обеих дорожках, прежде чем
пробовать восстановление слов. Черновики и проверка с подсказками не заменяют прямой эталон.
[Совместимость архива](2026-12-21-archive-compatibility.md) и
[защита публикации и хранения](2026-12-21-publication-storage.md) остаются обязательными.

## Предыдущие проверки

27 октября: [пересмотр закреплений](../contracts/retention-policy.md#explicit-session-compaction)
оставил 27 источников. Приватный отчёт: `sessions/_reports/private-pins/review-2026-10-27/report.json`.
Закрепление материала не означает квалификацию корпуса.

Записи за 7, 12 и 13 октября описывают локальную рабочую копию на те даты.
В декабрьский выпуск вошли проверка подготовленного review, учёт запусков судьи
и изолированное испытание кэша. Извлечение поручений не входит в эту поставку.

Checkpoint 13 октября: [word ownership и recovery](2026-10-13-word-ownership-and-recovery.md)
добавляет zero-duration review, отдельные audio anchors, word-span triage mixed Me, bounded audit
для reused-v3 labels и минимальный бюджет preview. Recovery из cached word timestamps остаётся
отдельным DO_NOT_PROMOTE-кандидатом без замены текста; candidate cache различает callback calls
и неизвестное число model invocations. Frozen producer и strict selector неизменны. Этот ремонт
не закрывает qualification goal и не доказывает ускорение production.

Checkpoint 12 октября: [ограниченный оконный анализ](2026-10-12-bounded-voice-and-compute-repair.md)
проверяет длинные remote-реплики для provisional read view, сохраняет unknown при конфликте и
не меняет строгие cluster gates. Shared PCM не считается двумя независимыми micro-ASR голосами.
Добавлен replay переноса слов/интервалов каждого потребителя exact-PCM cache. Frozen producer,
его hashes и production cache не изменены; full-producer qualification остаётся открытой.

Checkpoint 7 октября: [review safety и budget](2026-10-07-review-safety-and-budget.md) закрывают
необоснованный auto-keep короткого Me при shared remote decode, отделяют preview от actual writes
и используют подготовленный fingerprint-bound apply без повторной подготовки/нового judge inference.
Резерв времени оставляет возможность применить решения; per-run ledger сохраняет реальные вызовы
stronger-audio judge даже после cached-only refresh. На 49 сохранённых решениях трёх сессий изменилось
только одно keep -> needs_review, raw/ASR/текст не изменены. Это не primary-ASR instrumentation,
не доказательство слов/голосов и не завершение квалификации producer.

Вечерний checkpoint 6 октября: [selected read-view repair](2026-10-06-selected-read-view-repair.md)
доставляет полную текущую review-очередь и проверенные display times в default output, включая strict
selection, без изменения frozen publisher. Добавлен внешний наблюдатель primary/current/shadow
activity. Это не точные decode timings, не ускорение и не включение candidate cache.

Checkpoint 6 октября: общий interval ownership check добавлен для обычных Me/remote кандидатов,
в том числе с пустым `repair`. Подозрительная плотность после сужения попадает в publication и
полную очередь; обычное VAD-уточнение само по себе не создаёт обязательное ревью. Исходные,
recognition и выбранные границы сохраняются раздельно. Финализация использует только кэш
speaker evidence и review-метаданные, не режет WAV и не переписывает ответы. Shared listening
сохраняет независимые решения. Три cached reconciliation прошли за 11.00/9.77/6.94s в пределах
30s; это не измерение полного lifecycle. На трёх доступных сессиях выполнены шесть cold/warm
canaries (один decode на пару, одинаковый relative output). Изменение producer, новый word
selector и ослабление cluster gates не продвинуты: остаются отдельные qualification gates.
[Работы и точный остаток](2026-10-06-transcript-evidence-repair.md).

Checkpoint 5 октября: устранены два ограничения полноты review (40 строк и 80 групп), preview
отделён от полной очереди и шаблона. Проверены сохранение v3 labels при изменении review-метаданных
и отказ от reuse при изменении вложенных word timestamps/неизвестных входных полей. На контрольной
85-минутной сессии cached reconciliation сохранил raw/текст, пять меток и покрытие 96.0157%; остаток
теперь честно содержит 226 вопросов / 632.42s уникального аудио. Это не рост числа ошибок.

В 735 подготовленных micro clips найдены 324 уникальных PCM; все 207 групп повторов имеют одинаковые
сохранённые decode outputs. Это потенциал reuse, не измеренное ускорение production. Добавлен
`scripts/check-micro-asr-cache-replay.py`: read-only inventory и отдельные bounded cold/warm canaries.
Два реальных canary прошли: один decode на пару, тот же relative output; cold 3.009/2.023s,
warm 0.014/0.006s при прежних profile/nice/трёх потоках. Это не full-session benchmark.
Candidate cache проверяет config fingerprint после ожидания lock и не переиспользует CPU fallback
как результат GPU-конфигурации. Producer/policy hashes не изменены; corpus qualification остаётся
обязательным условием включения. [Проверки и границы](../testing/2026-10-05-review-accounting-and-cache.md).

Промежуточный ремонт публикации 1 октября отделён от изменения producer. Provisional view
показывает локальные review-причины, проверяет вложенные времена и не ставит remote-текст раньше
доказанного конца цифровой тишины. Это приблизительный display bound, не word alignment и не
пересчёт overlaps/Me repair. Micro-ASR context ownership теперь проверяется в review; remote
needs_review больше не теряется из-за Me-only фильтра. Слова и frozen evidence не переписываются.
Состояние и следующий допуск: [repair checkpoint](2026-10-01-acoustic-publication-repair.md);
корпус и границы проверки: [отчёт](../testing/2026-10-01-acoustic-publication-repair.md).

Helper прошёл synthetic checks: шесть concurrent requests дают один fake decode; current/shadow
могут разделять session-local cache. Это не production benchmark. Primary transcriber и strict
selector пока не изменены. Интеграция и квалификационный корпус остаются открытой работой.

## Completed Checkpoint: Review-Safe Attributed Handoff v1

R1-R4/R6 реализованы: compatible publication, scoped review/provenance, bounded cancellation и
fingerprint-bound очередь. Три cached replay дали coverage 84.97%, 91.67%, 49.54% без нового ASR
и изменения raw/основного текста. Coverage не является accuracy; quality/export gates сохранены.
Выпускные проверки и ограничения: [отчёт](../testing/2026-09-30-review-safe-handoff.md).

## Completed Checkpoint: Word-Level Chronology Localization v1

Этап `45f1785` закрыл 9/14 строк и 52,83 с. Пять строк / 37,14 с остались открытыми.
[Результаты](../testing/2026-08-21-word-level-chronology-localization-v1.md) и
[команды проверки](../runbooks/word-level-chronology-localization-v1.md).

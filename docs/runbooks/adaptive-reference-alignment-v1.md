# Проверка Adaptive Reference Alignment v1

Это локальный эксперимент. В штатной записи менять ничего не нужно.
Для регрессии на синтетике из корня проекта:

```bash
.venv/bin/python -B scripts/check-adaptive-reference-alignment.py
```

Для проверки [результата](../research/2026-12-21-adaptive-reference-alignment-v1.md)
на исходной машине нужны приватный снимок, исходные файлы и версии из
`private/freeze.json`. Они не входят в Git. Проверять в отдельной оболочке:

```bash
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
Q=scripts/qualify-adaptive-reference-alignment.py
RUNS=sessions/_reports/adaptive-reference-alignment-v1/private/runs
nice -n 15 .venv/bin/python -B "$Q" verify --out "$RUNS/v1"
```

Ожидается `DO_NOT_PROMOTE` с `dev_remote=false` и `hard_remote=false`.
`verify` проверяет хеши и пересчитывает решение из сохранённых метрик, не запускает FIR.
При отсутствии файлов или несовпадении версии остановиться. Не подменять снимок
новыми входными данными и не повторять обработку исходных встреч.

Для полного воспроизведения того же эксперимента использовать новый каталог:

```bash
OUT="$RUNS/replay-$(date +%Y%m%d-%H%M%S)"
for stage in development lock holdout verify; do
  nice -n 15 .venv/bin/python -B "$Q" "$stage" --out "$OUT" || break
done
```

Сверить `baseline`, `candidate`, решения по шагам и метрики, исключая время.
Время входит в отчёты, поэтому их хеши между запусками будут разными.
Не менять кандидата по результатам hard_test. Повторный запуск проверяет
воспроизводимость, не создаёт независимую выборку. Не обращаться к sealed.
[Контракт](../contracts/adaptive-reference-alignment-v1.md).

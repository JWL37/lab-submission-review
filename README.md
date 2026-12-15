# Приём лабораторных работ

`school-lab` принимает сдачи в JSONL, сравнивает работы по токенам и AST, хранит отчёты и решения преподавателя в SQLite. Проект объединяет ЛР 1–4 по Python Core, основной уровень. Все примеры синтетические.

[Установка](#установка-и-проверка) · [Проверка wheel](#проверка-wheel-вне-репозитория) · [Ответы к защите](DEFENSE.md) · [Использование ИИ](AI_USAGE.md)

| Лабораторная | Запуск | Материалы |
| --- | --- | --- |
| 1. Приём и анализ | [Импорт JSONL](#импорт-jsonl) | [Отчёт](REPORT.md) · [Ответы](DEFENSE.md#лр-1) |
| 2. Сходство | [Сравнение и метрики](#лр-2-этап-а) | [Отчёт](REPORT_LAB2.md) · [Ответы](DEFENSE.md#лр-2) |
| 3. Исполнитель и хранение | [Очередь](#лр-3-этап-а) · [SQLite](#лр-3-этап-б) | [Отчёт](REPORT_LAB3.md) · [Ответы](DEFENSE.md#лр-3) |
| 4. Надёжность и релиз | [Сбои](#лр-4-этап-а) · [Разбор](#лр-4-этап-б) | [Отчёт](REPORT_LAB4.md) · [Ответы](DEFENSE.md#лр-4) |

## Установка и проверка

Нужны Git, Python 3.13 с `venv` и macOS или Linux. Для сборки используется `setuptools>=75`. У приложения нет сторонних зависимостей времени выполнения.

### Получить проект

Если вы уже открыли итоговую версию ЛР 4 с командой `similarity`, переходите к [сборке](#собрать-пакет-и-запустить-тесты).

После публикации тега `lab-4` на GitHub получите проект через Git.

```sh
git clone --branch lab-4 https://github.com/JWL37/lab-submission-review.git
cd lab-submission-review
```

Если тег пока доступен только локально, выполните из корня репозитория следующие команды.

```sh
git clone --branch lab-4 . ../lab-submission-review-check
cd ../lab-submission-review-check
```

### Собрать пакет и запустить тесты

Выполняйте команды из корня проекта. Интерпретатор указан явно, активация окружения не требуется. Если подходящий setuptools уже есть в `.venv`, команду его установки можно пропустить. Для установки без сети укажите вместо имени setuptools путь к его локальному wheel и добавьте `--no-index`.

```sh
unset PYTHONPATH
python3.13 -m venv .venv
.venv/bin/python -m pip install "setuptools>=75"
.venv/bin/python -m pip wheel --no-build-isolation --no-index --no-deps --wheel-dir dist .
.venv/bin/python -m pip install --no-index --no-deps --force-reinstall dist/lab_submission_review-1.0.0-py3-none-any.whl
.venv/bin/school-lab --help
.venv/bin/python -m unittest discover -s tests -v
```

В справке должна появиться команда `similarity`. В доработанной версии полный прогон содержит 124 теста и заканчивается строкой `OK`.

### Проверка wheel вне репозитория

После сборки выполните блок целиком. Он создаст отдельный каталог для проверки, скопирует туда один wheel и примеры и установит пакет в чистое окружение без сети. После закрывающей скобки терминал останется в корне проекта.

```sh
(
  set -e
  unset PYTHONPATH
  check_dir=$(mktemp -d ../lab4-verification.XXXXXX)
  cp dist/lab_submission_review-1.0.0-py3-none-any.whl "$check_dir/"
  cp -R examples "$check_dir/"
  cd "$check_dir"
  echo "$PWD/verification.log"
  python3.13 -m venv .venv
  .venv/bin/python -m pip install --no-index --no-deps lab_submission_review-1.0.0-py3-none-any.whl
  .venv/bin/school-lab --help
  .venv/bin/python examples/lab4/verify.py > verification.log 2>&1 || { cat verification.log; exit 1; }
  cat verification.log
)
```

В журнале проверьте импорт из `lib/python3.13/site-packages/school_lab/` и два успешных теста плагинов. Затем [сценарий](examples/lab4/verify.py) принимает две работы, анализирует `sub-002`, сравнивает её с `sub-001`, сохраняет два решения, сверяет отзыв и восстанавливает базу из копии. Ожидаемые строки — `token · 3/30 = 10.00%` и `ast · 34/116 = 29.31%`. После восстановления сравнения читаются без файла заданий. В последней строке ожидаются `"version": "1.0.0"` и `"verification": "ok"`. SHA-256 относится к конкретной сборке и может меняться при пересборке.

Для независимой проверки другому студенту или преподавателю нужно сохранить свою роль, ОС, версию Python, выполненные команды и `verification.log`. Перед передачей журнала удалите личные данные и лишние пути.

## Импорт JSONL

```sh
.venv/bin/school-lab import examples/submissions.jsonl
.venv/bin/school-lab import examples/invalid_submissions.jsonl || test $? = 1
.venv/bin/python examples/demo.py
```

Первый импорт принимает две сдачи. Во втором примере ожидается код 1, две принятые работы, один повтор и три ошибки по строкам 2, 4 и 5. [Демонстрация](examples/demo.py) выдаёт шесть отчётов. Для `sub-001` проверка `length` указывает строки кода 1, 3 и 4, а `template` находит разрешённое совпадение в строке 1.

## Вызов из Python

```python
from pathlib import Path
from school_lab.intake import MemoryRepository, SubmissionService
from school_lab.sources import JSONLSource, import_source

service = SubmissionService(MemoryRepository())
source = JSONLSource(Path("examples/submissions.jsonl"))
print(import_source(source, service).accepted)
print(import_source(source, service).duplicate)
```

Оба вызова печатают одинаковые два ID. Репозиторий живёт между вызовами. Для проверки одного разобранного объекта служит `school_lab.submission.parse_submission`, для проверки с сохранением — `service.accept`.

## ЛР 2. Этап А

После установки выполните из корня проекта команды сравнения.

```sh
.venv/bin/school-lab import examples/lab2/submissions.jsonl
.venv/bin/python examples/demo.py
.venv/bin/python -m school_lab.experiment --output build/lab2 --query e0 -k 3
head -1 build/lab2/comparisons.jsonl
wc -l build/lab2/comparisons.jsonl
```

В [корпусе](examples/lab2/) 36 синтетических сдач для двух заданий. Импорт принимает все 36 без ошибок и повторов. Демонстрация ЛР 1 по-прежнему выводит шесть отчётов. Для запроса `e0` первые три кандидата у обоих методов — `e1`, `e2`, `e3`. У переименованной версии `e3` оценка token равна 1/3, AST даёт 1. В файле `comparisons.jsonl` 96 строк, по две на каждую из 48 размеченных пар. Поиск соседей на состав этих пар не влияет. В `settings.json` сохраняются задания и хеши входов.

## ЛР 2. Этап Б

### Качество и повторный запуск

Первая команда подбирает пороги. Вторая читает уже сохранённые значения из [результатов ЛР 2](results/lab2/) и пропускает подбор. В обоих случаях я использую одни и те же сдачи, разбиение и разметку. `diff` и `cmp` при совпадении ничего не печатают.

```sh
.venv/bin/python -m school_lab.experiment --output build/lab2
cat build/lab2/thresholds.json build/lab2/metrics.json
.venv/bin/python -m school_lab.experiment --output build/replay --thresholds results/lab2/thresholds.json
diff -r build/lab2 build/replay
cmp build/lab2/comparisons.jsonl results/lab2/comparisons.jsonl
cmp build/lab2/metrics.json results/lab2/metrics.json
```

### Обязательные проверки по отдельности

```sh
# Приём, схемы, ошибки, CLI и анализаторы ЛР 1
.venv/bin/python -m unittest -v tests.test_submission tests.test_sources tests.test_intake tests.test_cli tests.test_analysis
# Остановка чтения после первой строки, закрытие файла, ошибки и повторные ID
.venv/bin/python -m unittest -v tests.test_stream
# Копии, пробелы, переименование, независимый код, шаблон и границы блока
.venv/bin/python -m unittest -v tests.test_similarity
# Пустой код, SyntaxError, self-match, повторные версии, top-k и координаты
.venv/bin/python -m unittest -v tests.test_comparison
# Происхождение, утечка семейств, матрица ошибок и повтор с сохранёнными порогами
.venv/bin/python -m unittest -v tests.test_corpus tests.test_evaluation
# Размеры файлов, независимость нагрузки, медианы и смена шаблона
.venv/bin/python -m unittest -v tests.test_benchmark tests.test_template_demo
```

### Смена шаблона на защите

```sh
mkdir -p build
.venv/bin/python examples/lab2/template_demo.py --template examples/lab2/extended.txt > build/template.json
cat build/template.json
cmp build/template.json results/lab2/template.json
```

Для произвольного блока я сохраняю его целые строки в UTF-8 с исходными отступами и передаю путь через `--template`. Например, следующая команда разрешает только тело функции в строке 4. Здесь я заменяю прежний блок, поэтому импорт снова участвует в сравнении.

```sh
printf '    return sum(values)\n' > build/teacher.txt
.venv/bin/python examples/lab2/template_demo.py --template build/teacher.txt
```

### Проверка в отдельном окружении и измерения

Для воспроизведения без сети я собираю wheel локально в имеющейся `.venv` с setuptools. В новое окружение устанавливаю только проект. Для сравнения нужна история Git с коммитом этапа А ЛР 2. Я копирую текущий пакет в `build/baseline` и подставляю только прежний `tokens.py`. Так в обоих вариантах одинаковы проверки, обработка AST и расчёт метрик. Рабочее дерево исходников и теги остаются на месте.

```sh
.venv/bin/python -m pip wheel --no-build-isolation --no-deps --no-index --wheel-dir build/wheels .
.venv/bin/python -m venv build/verify-lab2
build/verify-lab2/bin/python -m pip install --no-index --no-deps build/wheels/lab_submission_review-1.0.0-py3-none-any.whl
build/verify-lab2/bin/python -m unittest discover -s tests
build/verify-lab2/bin/python -m school_lab.experiment --output build/lab2 --query e0 -k 3

mkdir -p build/baseline/school_lab
cp src/school_lab/*.py build/baseline/school_lab/
git show 79f2cc4:src/school_lab/tokens.py > build/baseline/school_lab/tokens.py
PYTHONPATH="$PWD/build/baseline" build/verify-lab2/bin/python -m unittest discover -s tests
PYTHONPATH="$PWD/build/baseline" build/verify-lab2/bin/python -m school_lab.experiment --output build/baseline-results
diff -r build/baseline-results build/lab2
PYTHONPATH="$PWD/build/baseline" build/verify-lab2/bin/python examples/lab2/benchmark.py --output build/before
build/verify-lab2/bin/python examples/lab2/benchmark.py --output build/after
cat build/before/token.txt build/after/token.txt
cat build/before/measurements.json build/after/measurements.json
```

Для каждого размера сценарий [benchmark.py](examples/lab2/benchmark.py) заново создаёт файл в `build/load/` с seed 3217. Я сверяю `sha256`, число троек `grams` и медианы трёх значений в `samples`. Профили для 1000 записей лежат в `token.txt` и `ast.txt`. Системная нагрузка влияет на время, поэтому побайтно сравниваю только результаты качества. [Отчёт](REPORT_LAB2.md) содержит условия, измерения и разбор ошибок.

## ЛР 3. Этап А

```sh
.venv/bin/school-lab analyze --batch examples/lab3/jobs.jsonl \
  --submissions examples/submissions.jsonl --assignments examples/assignments.json \
  --concurrency-limit 3 --queue-limit 20 --timeout 10
.venv/bin/python examples/lab3/demo.py
.venv/bin/python -m unittest -v tests.test_jobs tests.test_runner tests.test_lab3_cli tests.test_lab3_benchmark
.venv/bin/python -m examples.lab3.benchmark --output build/lab3/measurements.json
```

В [пакете](examples/lab3/jobs.jsonl) четыре запроса для двух версий. В режиме `--submissions` я загружаю сдачи в память на время процесса. В JSON сверяю `import`, четыре `jobs` со статусом `succeeded` и пустой список `errors`. Номер `line_no` относится к строке соответствующего файла. Для отдельного сбоя применяю `collect-errors` — завершаю остальные запросы и возвращаю код 1 с итоговой сводкой. Ошибка чтения или параметров даёт код 2. Полная очередь даёт явный отказ `queue_full`.

[Демонстрация отмены](examples/lab3/demo.py) ждёт сигнала из работающего анализатора. Я вижу `running`, затем `cancelled`, признак выхода `exited=true`, отсутствие отчёта `report_unavailable` и успех соседней проверки. В [тестах](tests/test_runner.py) отдельно проверяю пик 3 на 20 заданиях, отказ шестому при трёх активных и двух ожидающих, отмену до старта, зависание, тайм-аут, ошибку и закрытие пула.

В [исходных измерениях](results/lab3/measurements.json) медиана 20 обращений с задержкой 50 мс снизилась с 1,058 до 0,372 с на трёх потоках. Для 5000 коротких сдач AST три процесса с запуском через `spawn` заняли 0,517 с против 0,458 с последовательно. Время включает запуск пула и передачу данных. Для коротких проверок и ожидания я оставил потоки, процессы использовал в отдельном эксперименте. При повторении сравниваю хеши входа и результата и число ошибок. Время зависит от загрузки машины.

## ЛР 3. Этап Б

Выполняю команды в одном терминале из корня проекта после локальной установки из раздела [установки](#установка-и-проверка). Каждый вызов `school-lab` запускает новый процесс. Для чистого прогона создаю отдельный каталог. В нём остаются локальная база, её файл блокировки и два JSON для сверки.

```sh
mkdir -p build/lab3
demo_dir=$(mktemp -d build/lab3/demo.XXXXXX)
db="$demo_dir/history.sqlite3"
.venv/bin/school-lab submit examples/submissions.jsonl --db "$db"
.venv/bin/school-lab submit examples/submissions.jsonl --db "$db"
.venv/bin/school-lab analyze sub-001 --analyzer length --key demo-1 \
  --assignments examples/assignments.json --db "$db" > "$demo_dir/job.json"
cat "$demo_dir/job.json"
job_id=$(.venv/bin/python -c 'import json,sys; print(json.load(sys.stdin)["job_id"])' < "$demo_dir/job.json")
.venv/bin/school-lab status "$job_id" --db "$db"
.venv/bin/school-lab report "$job_id" --db "$db" > "$demo_dir/report.json"
.venv/bin/python -m json.tool --no-ensure-ascii "$demo_dir/report.json"
.venv/bin/school-lab report "$job_id" --db "$db" | cmp - "$demo_dir/report.json"
.venv/bin/school-lab analyze sub-001 --analyzer length --key demo-1 \
  --assignments examples/assignments.json --db "$db" | cmp - "$demo_dir/job.json"
.venv/bin/school-lab analyze sub-001 --analyzer template --key demo-1 \
  --assignments examples/assignments.json --db "$db" || test $? = 1
.venv/bin/school-lab analyze --batch examples/lab3/requests.jsonl \
  --assignments examples/assignments.json --db "$db"
```

В первом выводе нахожу два ID в `accepted`, во втором те же ID в `duplicate`. У `demo-1` вижу `attempt_no=1` и `succeeded`. В отчёте сверяю `submission_hash`, `config_hash` и строки кода 1, 3, 4. Обе команды с `cmp` при совпадении ничего не печатают. При замене `length` на `template` под прежним ключом ожидаю `conflict` и код выхода 1. В [пакете](examples/lab3/requests.jsonl) ключи новые. Первая строка создаёт попытку 2 для прежней тройки, вторая — попытку 1 для другой.

У одиночного запуска получаю объект задания или ошибку. Для пакета получаю `jobs` и `errors`. При неуспехе попытки или отказе в постановке код выхода равен 1. Для `status` и `report` неизвестный ID даёт `job_not_found` в stderr, для существующего задания без отчёта `report` выдаёт `report_unavailable`. Ошибка доступа к базе даёт `storage_error` и код 2. Сохранённое задание с ошибкой можно прочитать через `status`.

### Проверки для защиты

```sh
# Пик 3 на 20 заданиях и явный отказ при переполнении
.venv/bin/python -m unittest -v tests.test_runner.RunnerTests.test_twenty_with_three_slots tests.test_runner.RunnerTests.test_overflow
# Отмена в очереди и во время работы, тайм-аут, сбой адаптера, остановка
.venv/bin/python -m unittest -v tests.test_runner
.venv/bin/python examples/lab3/demo.py
# Один контракт для памяти и SQLite, ключи, история и откат
.venv/bin/python -m unittest -v tests.test_job_store
.venv/bin/python -m unittest -v tests.test_job_store.SQLiteTests.test_rollback
.venv/bin/python -m unittest -v tests.test_lab3_cli
```

На защите я сначала запускаю `demo.py`, затем выполняю команды этапа Б. Для показа отката открываю [test_rollback](tests/test_job_store.py) и запускаю его отдельно. В [тестах CLI](tests/test_lab3_cli.py) показываю чтение работающего задания и обработку прерванной попытки. [Измерения и команда повторного запуска](#лр-3-этап-а) охватывают оба вида нагрузки.

## ЛР 4. Этап А

### Временные отказы и диагностика

Обычный `school-lab analyze` делает одну попытку. В [демонстрационном запуске](examples/lab4/analyze.py) я передаю тому же CLI дополнительные доверенные плагины. Входной JSONL не управляет импортом модулей. Для эксперимента использую новую базу.

```sh
mkdir -p build/lab4
run_dir=$(mktemp -d build/lab4/demo.XXXXXX)
db="$run_dir/history.sqlite3"
.venv/bin/school-lab submit examples/submissions.jsonl --db "$db"
.venv/bin/python examples/lab4/analyze.py analyze --batch examples/lab4/requests.jsonl \
  --assignments examples/assignments.json --db "$db" --max-attempts 3 \
  --log-file "$run_dir/events.jsonl" || test $? = 1
.venv/bin/school-lab diagnostics --db "$db"
.venv/bin/python examples/lab4/analyze.py analyze --batch examples/lab4/requests.jsonl \
  --assignments examples/assignments.json --db "$db" --resume || test $? = 1
.venv/bin/school-lab diagnostics --db "$db"
```

В [пакете](examples/lab4/requests.jsonl) работают две штатные проверки, `flaky` отвечает с третьего раза, а `offline` недоступен постоянно. Код 1 ожидаем из-за последнего отказа. Я вижу четыре задания, восемь попыток, четыре повтора, три успеха и один отказ. После восстановления счётчики остаются теми же. По `correlation_id` в журнале нахожу все попытки одной проверки, по `job_id` читаю её состояние. Сводка остаётся доступной без файла событий.

`--max-attempts N` включает первоначальный вызов и задаёт лимит только для новых цепочек. При явном временном отказе `dependency_unavailable` я выбираю случайную задержку от 0 до 0,5 с, затем до 1, 2, 4 и максимум 5 с. Ожидание учитывается в очереди и освобождает рабочий поток. При переполнении вижу `queue_full`, номер новой попытки не расходуется. Ошибки схемы, неподходящий для AST код, неверный результат и неизвестное исключение не повторяю. Отмена и тайм-аут окончательны.

### Две аварии и восстановление

```sh
.venv/bin/python -m unittest -v tests.test_lab4_cli.Lab4CLI.test_before tests.test_lab4_cli.Lab4CLI.test_after
.venv/bin/python -m unittest -v tests.test_retry tests.test_chains tests.test_lab4_cli
.venv/bin/python examples/lab4/benchmark.py --output build/lab4/measurements.json
```

В [испытательном процессе](examples/lab4/crash.py) я прерываю работу до записи (код 71) или после commit до подтверждения (72). Тесты запускают его в новом каталоге и проверяют реальные вызовы по списку ID вычисленных отчётов. Для продолжения подаю `--resume` вместе с `--batch`, `--assignments` и `--db`. Нужны исходный пакет и конфигурация. Повторно читаю все строки, включая ранее не прочитанные. Ключи и SQLite определяют, что уже завершено. Изменение нагрузки либо версии плагина при продолжении приводит к конфликту.

До commit остаётся прерванная попытка без отчёта. Если при первом запуске был заложен запас попыток, продолжение создаст новую. После commit читаю сохранённый результат. Новый лимит при восстановлении не увеличивает старый, поэтому при исходном лимите 1 для новой проверки потребуется новый ключ. Обычный повтор ключа без восстановления по-прежнему возвращает исходную попытку. В расширенном выводе нахожу её по `root_job_id`, последнюю по `job_id`, историю в `attempts`.

[Исходные измерения](results/lab4/measurements.json) содержат хеши входов, параметры, число вычислений, время и результаты. Скорость считаю по логическим заданиям за полное время прогона. `duration_ms` в сводке суммирует известные длительности попыток, `unknown_durations` показывает, сколько измерений отсутствует.

## ЛР 4. Этап Б

[Проверка установленного wheel](#проверка-wheel-вне-репозитория) · [Контракт плагина](examples/lab4/README.md#контракт-плагина)

### Два решения, один отчёт

Из корня репозитория выполняю команды в новом каталоге для каждого прогона.

```sh
mkdir -p build/lab4
review=$(mktemp -d build/lab4/review.XXXXXX)
.venv/bin/python examples/lab4/demo.py --db "$review/history.db"
.venv/bin/school-lab backup --db "$review/history.db" --output "$review/copy.db"
.venv/bin/school-lab restore --input "$review/copy.db" --db "$review/restored.db"
.venv/bin/school-lab diagnostics --db "$review/restored.db"
.venv/bin/python examples/lab4/test_plugins.py -v
.venv/bin/python -m unittest -v tests.test_review_similarity tests.test_decisions tests.test_backup tests.test_lab4_cli
```

[Демонстрация](examples/lab4/demo.py) сравнивает две принятые работы до первого решения. В выводе `report` видны одна непустая строка текста и пять строк кода. У проверки длины `score=null`. Оценки сходства находятся в ответе `similarity`.

| Поле | Результат для `sub-002` и `sub-001` |
| --- | --- |
| `token.top_k[0]` | 3 общие тройки из 30 уникальных в объединении, 10,00%. Совпадает начало `def solve(` в строках 1 и 3 соответственно |
| `ast.top_k[0]` | 34 общие тройки из 116, 29,31%. Сравнивается структура после нормализации имён |
| `right.template` внутри пары | `[[1, 1]]` — импорт в первой строке `sub-001` исключён |
| `decisions` | Сначала пустой список, затем `needs_clarification` и `no_issue` |
| `feedback` | Индивидуальный отчёт, `no_issue` и «Вопросов больше нет.» |

### Ручной разбор по шагам

Для самостоятельного запуска создайте новую базу. Команда `report` принимает `job_id`, а `similarity` и команды преподавателя получают `report_id`.

```sh
mkdir -p build/lab4
review=$(mktemp -d build/lab4/manual.XXXXXX)
cli=.venv/bin/school-lab
db="$review/history.db"
"$cli" submit examples/submissions.jsonl --db "$db"
job=$("$cli" analyze sub-002 --db "$db" --key review-example --analyzer length --assignments examples/assignments.json | .venv/bin/python -c 'import json,sys; print(json.load(sys.stdin)["job_id"])')
rid=$("$cli" report "$job" --db "$db" | .venv/bin/python -c 'import json,sys; print(json.load(sys.stdin)["report_id"])')
"$cli" similarity "$rid" --db "$db" --assignments examples/assignments.json | .venv/bin/python -m json.tool --no-ensure-ascii
"$cli" similarity "$rid" --db "$db" -k 1
"$cli" decisions "$rid" --db "$db"
"$cli" decide "$rid" --db "$db" --teacher-id t1 --outcome needs_clarification --rationale "Уточнить логику цикла" --public-comment "Объясните цикл."
"$cli" decide "$rid" --db "$db" --teacher-id t1 --outcome no_issue --rationale "Студент объяснил накопление суммы" --public-comment "Вопросов больше нет."
"$cli" decisions "$rid" --db "$db"
"$cli" feedback "$rid" --db "$db" --student-id student-002
"$cli" feedback "$rid" --db "$db" --student-id student-001 || test $? = 1
"$cli" backup --db "$db" --output "$review/copy.db"
"$cli" restore --input "$review/copy.db" --db "$review/restored.db"
"$cli" similarity "$rid" --db "$review/restored.db" -k 1
```

Первый вызов с `--assignments` сохраняет сравнения со всеми версиями других студентов по этому заданию. Без файла команда читает прежние результаты. До первого расчёта чтение вернёт `similarity_not_found`. Для учёта новых сдач запустите `analyze` с новым ключом и передайте новый `report_id` в `similarity` с файлом заданий.

Положительное `-k` ограничивает число результатов каждого метода, по умолчанию до трёх. Пары с неопределённым коэффициентом находятся в `unscored` с причиной. При отсутствии кандидатов оба списка пусты, в ответе есть `explanation`.

Допустимы `no_issue`, `needs_clarification` и `policy_violation`. Для последнего требуется непустой `--rationale`. Отсутствие публичного текста оставляет пустой комментарий даже при наличии закрытого обоснования. При отсутствии решений оба поля отзыва равны null. В учебной модели владелец базы управляет доступом к файлам и терминалу. Аргументы команд видны локальной системе, поэтому в примерах нет личных данных.

## Защита ЛР 4

[План показа и ответы](DEFENSE.md#лр-4). Команды для демонстрации смены шаблона, двух аварий и измерений приведены ниже.

```sh
mkdir -p build/lab4
.venv/bin/python examples/lab2/template_demo.py --template examples/lab2/extended.txt
.venv/bin/python -m unittest -v tests.test_template_demo
.venv/bin/python -m unittest -v tests.test_lab4_cli.Lab4CLI.test_before tests.test_lab4_cli.Lab4CLI.test_after
.venv/bin/python examples/lab4/benchmark.py --output build/lab4/measurements.json
```

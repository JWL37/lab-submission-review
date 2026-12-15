# Приём лабораторных работ

ЛР 1, основной уровень Python Core. Для запуска нужен Python 3.13. Сторонних зависимостей времени выполнения нет. Сборка использует `setuptools>=75`.

## Установка и проверка

Из корня проекта в macOS или Linux выполните

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install --no-deps "setuptools>=75"
.venv/bin/python -m pip install --no-build-isolation --no-deps --no-index .
.venv/bin/python -m unittest discover -s tests -v
```

Для установки без сети на втором шаге передайте локальный wheel setuptools вместо имени пакета и добавьте `--no-index`. После правок исходников повторите установку проекта и тесты.

## Импорт JSONL

Все данные в `examples/` синтетические. В `assignments.json` описано задание `sum`, в `submissions.jsonl` две сдачи. Смешанный файл `invalid_submissions.jsonl` проверяет частичный успех.

```sh
.venv/bin/school-lab import examples/submissions.jsonl
.venv/bin/school-lab import examples/invalid_submissions.jsonl
echo $?
```

Первая команда вернёт 0. Вторая вернёт 1, примет две работы и обнаружит один повтор. В JSON появятся три ошибки — повреждённая строка 2, конфликт на строке 4 и пустой идентификатор студента на строке 5. Каждая команда начинает с пустым хранилищем в памяти. При недоступном файле или неверной кодировке CLI выводит диагностику в stderr и возвращает 2.

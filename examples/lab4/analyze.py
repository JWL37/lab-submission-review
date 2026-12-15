"""CLI с дополнительными доверенными плагинами для демонстрации."""

from plugins import PLUGINS
from school_lab.cli import main

if __name__ == "__main__":
    raise SystemExit(main(plugins=PLUGINS))

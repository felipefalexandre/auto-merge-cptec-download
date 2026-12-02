#!/usr/bin/env python3
"""Atalho para executar a CLI sem instalar o pacote.

Uso:
    python merge_cptec.py --help
    python merge_cptec.py --date 2026-12-01 --output-dir ./dados/merge
"""

from mergecptec.cli import main

if __name__ == "__main__":
    raise SystemExit(main())

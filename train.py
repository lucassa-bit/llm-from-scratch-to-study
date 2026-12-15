"""Reproduz um dos oito treinos da série. Exemplo: python train.py --experiment vanilla"""
from time import perf_counter

INICIO = perf_counter()

if __name__ == "__main__":
    import sys

    from llm_train.cli import main

    sys.exit(main(inicio=INICIO))

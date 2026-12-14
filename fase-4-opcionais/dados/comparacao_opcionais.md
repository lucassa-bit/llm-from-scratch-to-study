| Modelo | Parâmetros totais | BPB ↓ | Loss¹ | PPL¹ | Tokens/s² | Pico GPU MiB |
|---|---:|---:|---:|---:|---:|---:|
| Vanilla 16k | 11414016 | 1.3213 | 4.5836 | 97.87 | 137800 | 717.3 |
| MLA conjunta | 11086336 | 1.3357 | 4.6337 | 102.89 | 175824 | 599.8 |
| MTP linear | 19606016 | 1.3620 | 4.7249 | 112.72 | 94876 | 1459.3 |
| Vocabulário 8k | 7318016 | 1.3700 | 4.3165 | 74.93 | 173693 | 395.1 |
| Vocabulário 32k | 19606016 | 1.2905 | 4.7575 | 116.46 | 124776 | 1017.1 |

¹ Loss por token e PPL não são diretamente comparáveis entre 8k, 16k e 32k.

² Tokens/s não representam a mesma quantidade de texto por segundo entre tokenizadores. O baseline de desempenho foi transcrito com o arredondamento da tabela de origem.

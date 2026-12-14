# Fase 3 — RMSNorm + SwiGLU (treino 4)

Este diretório contém o notebook completo do quarto treino, na estrutura **Funções → Classes → Implementação**. O modelo foi treinado do zero e comparado ao vanilla da fase 1. Os dois modelos MoE da fase 2 não são alterados.

**Situação desta entrega:** treino 4 concluído no WSL/CUDA, com uma época e 27.492.352 tokens processados. Testes GPU, avaliação final, comparação e gerações executados. A versão de consulta foi reexecutada sem erros, com treino, benchmark, verificações GPU e teste desativados. Não é necessário repetir o treinamento para consultar os resultados.


## Resultados finais registrados

| Métrica | Vanilla | RMSNorm + SwiGLU |
|---|---:|---:|
| Parâmetros totais/ativos | 11.414.016 | 11.414.104 |
| Tokens de treino | 27.492.352 | 27.492.352 |
| Loss de validação | 4,583599 | 4,572197 |
| Perplexidade de validação | 97,865957 | 96,756473 |
| BPB de validação | 1,321300 | 1,318014 |
| Tokens/s de treino | 137.799,57 | 147.921,75 |
| Pico alocado — MiB | 717,29 | 667,64 |
| Tempo de treino — s | 199,51 | 185,86 |
| Tempo de parede do ciclo — s | 331,26 | 273,64 |
| Atualizações ignoradas pelo AMP | 3 | 3 |

O melhor checkpoint ocorreu no passo **13.424**. A validação avaliou **1.578.445 tokens**, com denominador de **7.899.671 bytes UTF-8** para BPB.

Nesta execução, a variante apresentou **7,35% mais tokens/s**, **6,92% menos memória alocada** e **1,13% de redução na perplexidade** em relação ao vanilla. A diferença de qualidade é pequena e há uma execução por configuração: não se afirma significância estatística nem superioridade geral. O efeito é da combinação RMSNorm + SwiGLU; não foi isolada a contribuição de cada componente.

O throughput foi obtido no loop completo, não em um novo benchmark de regime estável. Compilação, aquecimento, instrumentação e retomadas podem afetar os tempos. A economia de memória se refere ao pico alocado do PyTorch no treino, não à VRAM total do processo.

As gerações dos três prompts foram produzidas com os melhores checkpoints do vanilla e da variante. Os dois modelos continuam apresentando repetição, frases genéricas e perda de continuidade temática, sobretudo na geração gulosa. A pequena melhora de perplexidade não eliminou essas limitações. Referências e afirmações geradas não foram avaliadas quanto à factualidade.

### Hashes dos checkpoints desta fase

Os valores abaixo foram registrados no `resumo.json` e aparecem nas saídas finais conferidas:

| Checkpoint | SHA-256 |
|---|---|
| `gpt_rmsnorm_swiglu.pt` | `4e30ccb3b39044044d9aaf86ddfc13cd773a802654cf846e2550c8c83ae75038` |
| `gpt_rmsnorm_swiglu_melhor.pt` | `fea50549839602ea98b0023756e012df06d1cbf86f0047f0841335e81c7e1fe8` |

O checkpoint vanilla de referência foi identificado por `0d3cf770df8388343d10ef1299f6c25cb99071a7c02b13e04bb2aa1b8603cc0c`. A assinatura do tokenizador foi `37c5e992abbbd79d3aa320207b90a41bb3d8f7aeee74d434e5255a9ced8ba7d2`.

## 1. Colocar os arquivos no projeto

Extraia a pasta `fase-3` ao lado de `data`, `fase-2` e dos resultados do vanilla. Mantenha o nome `gpt_rmsnorm_swiglu_fase3.ipynb`: o notebook usa o próprio arquivo para registrar a assinatura do código.

O notebook procura `data/tokenizer.json`, `train.txt`, `val.txt` e o cache `tokens_cache_fase1.pt`. Aceita o resultado vanilla na raiz (`resultados_fase1_wsl_flash`) ou em `fase 1`, `fase-1` ou `fase1`. Para outro local, informe `PASTA_VANILLA_MANUAL` na configuração central.

São necessários `resumo.json` e `gpt_corpus.pt` do vanilla para conferir a referência; `gpt_corpus_melhor.pt` é utilizado nas gerações comparativas finais. O modelo do treino 4 não carrega pesos treinados do vanilla: apenas dados, orçamento, ordem das janelas e configuração do scheduler são reutilizados.

## 2. Ambiente

Abra o notebook na janela VS Code conectada ao Ubuntu/WSL2. Use o kernel **LLM - WSL CUDA**, associado a `/home/lucas/ambientes/llm/bin/python`, já utilizado nos treinos anteriores. Ambiente utilizado: PyTorch 2.14.1+cu130 e RTX 5060 de 8 GB. Dependências: torch, tokenizers, numpy, matplotlib, ipykernel/IPython.

Não é necessário reinstalar o ambiente que já funciona. O código imprime dispositivo, versão e disponibilidade compilada de FlashAttention. O teste CUDA força esse backend em forward/backward.

## 3. Consultar a execução concluída

Mantenha estes controles na cópia de consulta:

```python
EXECUTAR_TREINO = False
EXECUTAR_BENCHMARK = False
EXECUTAR_VERIFICACOES_GPU = False
GERAR_AMOSTRAS = True
GERAR_EXEMPLOS_EXTRAS = False
AVALIAR_TESTE = False
use_contexto = True
```

Salve, reinicie o kernel e execute em ordem. O notebook carrega a execução concluída e:

1. Confere o hash do checkpoint vanilla, o tokenizador e os hashes dos textos.
2. Carrega o cache ou tokeniza os arquivos verificados se o cache não for compatível.
3. Reutiliza exatamente a ordem das janelas do vanilla e verifica o orçamento.
4. Instancia o novo modelo e confere os parâmetros reais.
5. Demonstra os componentes e testa causalidade e RMSNorm contra a função do PyTorch.
6. Pode repetir o teste isolado de três passos se `EXECUTAR_VERIFICACOES_GPU=True`; esse teste já passou no ambiente utilizado.
7. Mantém o treinamento desativado, reavalia o melhor checkpoint e reproduz a comparação e as gerações a partir dos pesos salvos.

A primeira compilação pode demorar. Os testes GPU preservam o RNG da sessão e não atualizam o modelo oficial. Eles aquecem o compilador/cache; o custo desses testes não é contado no tempo do treino. Para comparação computacional de regime estável, o benchmark opcional usa aquecimento e 200 passos medidos, seguindo o protocolo da fase 1. Execute esse benchmark, se desejado, antes do treino; preserve as medições em pasta própria.

Mensagens já verificadas na preparação (o teste GPU só reaparece quando habilitado):

```text
Dimensão interna SwiGLU: 683
Parâmetros reais: 11414104
RMSNorm confere com a implementação funcional do PyTorch.
FP16 + GradScaler + FlashAttention + AdamW fused + compile: OK
Dados, ordem das janelas e orçamento: iguais ao vanilla.
```

As mensagens são impressas em células diferentes. Se ocorrer erro no teste CUDA, envie o traceback e não habilite o treino até corrigir. Não há fallback silencioso para outra atenção no treino oficial.

## 4. Procedimento de treino e retomada

Esta seção documenta como a execução foi feita. Ela não é necessária para consultar o resultado concluído. Para uma reprodução do zero, use uma nova pasta de saída, preservando os checkpoints existentes, e habilite:

```python
EXECUTAR_TREINO = True
```

Mantenha `EXECUTAR_VERIFICACOES_GPU=False` se os testes sintéticos já passaram no ambiente. Salve, reinicie o kernel e execute o notebook em ordem. O orçamento da execução de referência é de **13.424 passos × 2.048 tokens = 27.492.352 tokens**.

O loop registra validação inicial e a cada 10% do treino, salva checkpoints a cada 500 passos, usa warmup/cosine iguais ao vanilla e gradient clipping de norma 1,0. O scheduler avança por lote consumido, inclusive em um update ignorado pelo GradScaler, como nos experimentos anteriores. A loss auxiliar dos MoEs não existe neste modelo denso.

Checkpoint e retomada incluem pesos, AdamW, scheduler, GradScaler, RNGs, ordem das janelas e próximo passo. Se interromper, mantenha `use_contexto=True` e a mesma pasta para carregar o último checkpoint concluído. Não altere dados, arquitetura, lote, contexto ou código durante uma retomada. O notebook bloqueia mudanças de configuração, versão do PyTorch e assinatura do código; controles de execução ficam fora dessa assinatura. Alterações no código após começar um treino exigem preservar a execução anterior e preparar um novo experimento explicitamente.

Ao atingir o orçamento, repetir a célula não acrescenta uma época. Para consulta posterior, volte `EXECUTAR_TREINO=False`.

## 5. O que foi modificado

### RMSNorm

Substitui as duas LayerNorms de cada bloco e a normalização final: **nove camadas**. Calcula:

`RMSNorm(x) = escala * x / sqrt(media(x²) + epsilon)`

Não subtrai a média e não possui vetor de deslocamento. Quadrado e média são calculados em FP32 para estabilidade sob AMP. Foi mantido `epsilon=1e-5`, como no vanilla, evitando mudar também o epsilon.

### SwiGLU

Substitui os quatro MLPs com GELU:

`SwiGLU(x) = projecao_saida(expansao(x) * SiLU(porta(x)))`

Usa três projeções lineares, com biases. A dimensão interna é reduzida de 1.024 para 683 para aproximar o total do vanilla. Preservar biases é uma escolha explícita em relação ao MLP original; não é uma reprodução integral da FFN sem biases de Llama ou dos experimentos do artigo GLU.

| Modelo | Dimensão interna | Parâmetros totais/ativos |
|---|---:|---:|
| Vanilla | 1.024 | 11.414.016 |
| RMSNorm + SwiGLU | 683 | 11.414.104 |

A remoção dos biases das nove normalizações reduz 2.304 parâmetros. Os novos MLPs acrescentam 2.392 em relação aos anteriores. Diferença líquida: **+88 parâmetros (+0,000771%)**, conferida pela contagem real. Ambos são modelos densos; a convenção de ativos é a mesma do vanilla, incluindo todos os parâmetros.

Atenção causal, embeddings posicionais aprendidos, número de blocos/cabeças, dimensão do modelo, dropout e cabeça de saída permanecem no desenho do vanilla. Não foram adicionados RoPE, GQA, MoE ou weight tying.

## 6. Protocolo e hipóteses

Registre a hipótese antes do treino: a modificação conjunta pode alterar loss, perplexidade e desempenho computacional sob o mesmo orçamento e com contagem aproximada de parâmetros. O sentido e o tamanho do efeito serão observados; resultado negativo é válido.

São fixos: corpus e partições, tokenizador de 16k, semente 42, lote 8, contexto 256, ordem das janelas, 27.492.352 tokens, scheduler e otimizador com a mesma separação de weight decay. O modelo é inicializado do zero. A comparação principal é com o vanilla; os MoEs podem aparecer na discussão geral sem substituir o baseline.

Este treino estima o efeito de **RMSNorm + SwiGLU juntos**. Não permite atribuir um ganho isoladamente a uma das duas técnicas. Há uma execução por configuração; diferenças pequenas não provam significância estatística. Quantidade semelhante de parâmetros não garante o mesmo tempo ou consumo de memória. Tempos de parede e throughput dependem também de compilação, aquecimento, instrumentação e retomadas.

## 7. Arquivos da execução concluída

Preserve a pasta `resultados_treino_4_rmsnorm_swiglu`, com os arquivos produzidos pelo notebook:

| Arquivo | Conteúdo |
|---|---|
| `gpt_rmsnorm_swiglu.pt` | Último checkpoint e estado de retomada |
| `gpt_rmsnorm_swiglu_melhor.pt` | Melhor checkpoint de validação |
| `performance.csv` | Progresso, loss acumulada, tokens/s e memória |
| `validacao.csv` | Loss, perplexidade, BPB, tokens e NLL por avaliação |
| `historico.png` | Curvas da execução |
| `verificacao_pipeline.json` | Teste sintético de três passos, se ativado |
| `resumo.json` | Configuração, orçamento concluído, métricas e hashes |
| `comparacao_vanilla.csv` e `.md` | Tabela baseada nos resumos reais |
| `curvas_comparativas.png` | Vanilla e variante no eixo de tokens consumidos |
| `amostras_comparativas.json` e `.txt` | Três prompts × dois modos × dois melhores modelos |

O resumo final só é salvo depois de completar o orçamento e avaliar o melhor checkpoint. Não contém resultados antecipados. A memória usa pico alocado em MiB, e o CSV do benchmark opcional também informa memória reservada.

Os prompts são «Nos últimos anos,», «Este trabalho tem como objetivo» e «No contexto brasileiro,». A comparação gera 60 novos tokens em FP32, com sementes explícitas por prompt/modo; amostragem com temperatura 0,9, top-k 20 e top-p 0,9. As novas amostras conjuntas não substituem as saídas antigas do vanilla. O protocolo de geração não é o benchmark de treinamento.

Após a execução, salve o notebook com as saídas, mantenha os hashes registrados e envie o HTML/notebook e o resumo para conferência. Registre repetição, coerência e resultados negativos nas amostras, sem escolher apenas continuações favoráveis.

## 8. Verificações feitas na preparação

Em CPU, com PyTorch 2.15.0+cpu no ambiente de preparação:

- Sintaxe e formato do notebook.
- Contagem de 11.414.104 parâmetros, nove RMSNorms e quatro SwiGLUs.
- RMSNorm contra a implementação funcional e estabilidade com entrada FP16 de grande magnitude.
- Forward/backward com gradientes finitos e teste de causalidade no modelo.
- Treino pequeno contínuo versus pausa/carregamento/retomada: pesos finais idênticos.
- Cauda da validação e exclusão dos alvos de padding.
- Todas as células do notebook com controles padrão, usando uma referência sintética temporária: nenhum treino oficial nem resumo final criado.
- Exportação de 12 amostras com modelos pequenos e preservação dos hashes dos checkpoints de teste.

Os testes com fixtures não são resultados da disciplina. Posteriormente, os testes CUDA com FP16/GradScaler, FlashAttention, AdamW fused e compile passaram no WSL com PyTorch 2.14.1+cu130. O treino oficial concluiu o orçamento, e a cópia de consulta carregou os checkpoints e reproduziu a avaliação e as gerações sem erros nas saídas conferidas.

## 9. Próximos entregáveis gerais

Depois dos quatro treinos, ainda organizar a reprodução por um comando por experimento, `evaluate.py` para BPB no teste, o artigo SBC e a apresentação/oral. A avaliação do teste permanece desativada até a liberação pelo professor. Este notebook não declara que a interface de linha de comando ou o artigo já estejam concluídos.

## Referências

- Zhang e Sennrich. *Root Mean Square Layer Normalization*. https://arxiv.org/abs/1910.07467
- Shazeer. *GLU Variants Improve Transformer*. https://arxiv.org/abs/2002.05202 — SwiGLU e redução de largura para controlar parâmetros.
- Raschka. *Converting GPT to Llama*, material bônus de *Build a Large Language Model (From Scratch)*. https://github.com/rasbt/LLMs-from-scratch/tree/main/ch05/07_gpt_to_llama

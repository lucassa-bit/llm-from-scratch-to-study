# Fase 3 — RMSNorm + SwiGLU

## Objetivo e conclusões da fase

Investigar se a combinação RMSNorm + SwiGLU altera a qualidade e o desempenho em relação ao vanilla, mantendo o orçamento de tokens e o total de parâmetros próximo ao baseline.

**Conclusões desta rodada:** com **11.414.104 parâmetros**, apenas 88 acima do vanilla, a combinação alcançou BPB **1,318003** e perplexidade **96,7527**. As reduções foram aproximadamente **0,25% em BPB** e **1,14% em perplexidade**. O throughput ficou ligeiramente menor e o pico de memória próximo ao da referência. A execução conjunta não permite separar o efeito de cada alteração.

## Organização dos arquivos

| Caminho relativo a `fase-3/` | Conteúdo |
|---|---|
| `gpt_rmsnorm_swiglu_fase3.ipynb` | Implementação, verificações e execução |
| `resultados_treino_4_rmsnorm_swiglu/gpt_rmsnorm_swiglu.pt` | Checkpoint final e estados para retomada |
| `resultados_treino_4_rmsnorm_swiglu/gpt_rmsnorm_swiglu_melhor.pt` | Melhor checkpoint selecionado por validação |
| `resultados_treino_4_rmsnorm_swiglu/resumo.json` | Configuração, métricas finais e hashes |
| `resultados_treino_4_rmsnorm_swiglu/performance.csv` | Loss de treino, LR, tempos, throughput e memória |
| `resultados_treino_4_rmsnorm_swiglu/validacao.csv` | Avaliações inicial e periódicas |
| `resultados_treino_4_rmsnorm_swiglu/verificacao_pipeline.json` | Três passos sintéticos do pipeline otimizado |
| `resultados_treino_4_rmsnorm_swiglu/historico.png` | Histórico de treino e validação da variante |
| `resultados_treino_4_rmsnorm_swiglu/comparacao_vanilla.csv` e `.md` | Tabela comparativa com o vanilla |
| `resultados_treino_4_rmsnorm_swiglu/curvas_comparativas.png` | Curvas dos dois modelos |
| `resultados_treino_4_rmsnorm_swiglu/amostras_comparativas.json` e `.txt` | Gerações gulosas e amostradas dos prompts fixos |

Os checkpoints e arquivos complementares ignorados pelo Git são distribuídos na [pasta do Google Drive](https://drive.google.com/drive/folders/1reauX7LgtiufapgeYf9qsxkKj0AQcMZj). Restaure os caminhos relativos na raiz do projeto e confira os hashes desta rodada.

## Dados, tokenizador e referência

A referência é `fase-1/resultados_fase1_wsl_flash/`, com o checkpoint final vanilla identificado pelo SHA-256:

```text
73390ec0bf18f7ce12265c4fe736ab472f9eb8872c6eb7203a67c646cf48435e
```

A fase 3 confere o hash e herda configuração base, semente, lote, permutação de janelas, orçamento e configuração do scheduler. **Os pesos do vanilla não são transferidos:** a variante é inicializada e treinada do zero.

Arquivos necessários:

- `data/tokenizer.json`, BPE de referência de 16k;
- `data/train.txt` e `data/val.txt`, preservando bytes, ordem e separadores;
- `fase-1/resultados_fase1_wsl_flash/resumo.json` e os checkpoints vanilla final e melhor;
- `performance.csv` e `validacao.csv` do vanilla para as curvas comparativas.

O cache `data/tokens_cache_fase1.pt` é reutilizado se sua chave for compatível. O caminho alternativo tokeniza os textos completos e pode demandar bastante RAM. A validação possui 1.578.446 tokens, dos quais 1.578.445 são alvos de próximo token; seu texto contém 7.899.671 bytes UTF-8.

## Modelo e alterações de arquitetura

### RMSNorm

Todas as LayerNorms do modelo, incluindo a normalização final, são substituídas por RMSNorm. A operação divide cada vetor pela raiz da média dos quadrados e aplica uma escala aprendida, sem centralização e sem deslocamento aprendido.

A acumulação ocorre em FP32, com `epsilon = 1e-5`, e a saída retorna ao dtype de entrada. A implementação foi comparada à operação funcional de RMSNorm do PyTorch em uma verificação de componentes.

### SwiGLU

O FFN GELU é substituído por dois ramos de projeção: um de valores e outro com SiLU. As saídas são multiplicadas e projetadas de volta à dimensão do modelo. As três projeções lineares mantêm biases, como opção explícita desta adaptação.

O planejamento ajusta a dimensão interna para aproximar o total de parâmetros ao vanilla:

| Item | Valor |
|---|---:|
| Dimensão interna do SwiGLU | 683 |
| Parâmetros vanilla | 11.414.016 |
| Parâmetros da variante | 11.414.104 |
| Diferença absoluta | +88 |
| Diferença percentual | +0,000771% |
| Camadas RMSNorm | 9 |
| FFNs SwiGLU | 4 |

Atenção causal, embeddings de token e de posição aprendida, conexões residuais, dropout e cabeça de logits mantêm a estrutura do vanilla. Não há alteração para RoPE; extrapolação de contexto 512/1024 não faz parte desta configuração.

## Protocolo experimental

| Item | Configuração |
|---|---:|
| Vocabulário | 16.000 |
| Contexto | 256 tokens |
| Dimensão do modelo | 256 |
| Blocos Transformer | 4 |
| Cabeças por bloco | 4 |
| Dropout | 0,1 |
| Lote | 8 sequências |
| Tokens por passo | 2.048 |
| Passos concluídos | 13.424 |
| Tokens processados | 27.492.352 |
| Épocas concluídas | 1 |
| Semente | 42 |
| Warmup | 1.342 passos |
| LR inicial / máximo / mínimo | 3e-5 / 3e-4 / 3e-5 |
| Gradient clipping | Norma 1,0 |
| Weight decay | 0,1 em matrizes; zero em vetores |
| Checkpoint periódico | A cada 500 passos |
| Validação | Inicial e aproximadamente a cada 10% |

O scheduler é reconstruído a partir da configuração salva no vanilla e avança por lote consumido. O orçamento conta os lotes mesmo quando o GradScaler ignora uma atualização; foram registradas três atualizações ignoradas pelo AMP nesta execução.

## Ambiente e verificações do pipeline

A série foi executada em Ubuntu via WSL2, com PyTorch `2.14.1+cu130` e GPU NVIDIA GeForce RTX 5060 de 8 GB. Utilize o ambiente preparado para a fase 1. As versões auxiliares não estão integralmente fixadas neste pacote.

O treino utiliza FP16 com GradScaler, SDPA com backend FlashAttention obrigatório, AdamW fused e `torch.compile(fullgraph=True)`. O contexto de FlashAttention envolve o treino e sua validação periódica; a avaliação final também usa esse backend na GPU.

### Verificações anteriores ao treino

Foram conferidos os pares entrada/alvo, formatos de tensores, causalidade, RMSNorm funcional, parâmetros reais, ordem das janelas, orçamento e scheduler. Um modelo separado executou três passos sintéticos com o pipeline otimizado:

| Passo do teste | Loss | Update ignorado |
|---|---:|---|
| 1 | 9,830280 | Não |
| 2 | 9,735996 | Não |
| 3 | 9,647064 | Não |

Esses passos não treinam o modelo oficial e não entram em seu orçamento. O resultado está em `verificacao_pipeline.json`. O teste exige FlashAttention e compilação, mas não é um benchmark de desempenho.

### Benchmark opcional

A comparação antes/depois das quatro otimizações exigida pela atividade já foi realizada no vanilla da fase 1. **Não é necessário repetir essa ablação na fase 3.** Os dados de eficiência desta variante vêm do treino completo.

O notebook permite um benchmark adicional da variante com `EXECUTAR_BENCHMARK=True`, em uma pasta `benchmark_fase3` livre para nova medição. Essa opção permaneceu desativada nesta rodada e não é uma pendência do treino 4.

## Como consultar, executar e retomar

### Avaliação independente pelo terminal

O avaliador da raiz foi conferido na validação completa em CUDA/FP16/FlashAttention. Todas as configurações desta fase passaram na comparação com os resumos, dentro da tolerância absoluta de `1e-4` BPB, sem retreino.

Execute a partir da raiz do projeto:

```bash
python evaluate.py --model rmsnorm-swiglu --split val --device cuda --check-reference
```

A avaliação usa o tokenizador correspondente a cada checkpoint. O teste reservado permanece separado e não foi avaliado.

Consulte a [conferência geral](../tests/README.md) e as [evidências em JSON](../avaliacoes/val_20261215T080824_084156Z/resultados.json). Os valores das tabelas desta fase continuam sendo os resumos congelados.

### Treino pelo terminal

A partir da raiz do projeto, no ambiente CUDA com FlashAttention:

```bash
python train.py --experiment rmsnorm-swiglu --dry-run
python train.py --experiment rmsnorm-swiglu                    # novo treino em execucoes/rmsnorm-swiglu/
python train.py --experiment rmsnorm-swiglu --output-dir execucoes/rms-rep2
python train.py --experiment rmsnorm-swiglu --max-steps-session 1000
python train.py --experiment rmsnorm-swiglu --resume
```

Além dos dados da fase 1, são necessários os seguintes arquivos de `fase-1/resultados_fase1_wsl_flash/`: `resumo.json`, `gpt_corpus.pt`, `gpt_corpus_melhor.pt`, `performance.csv` e `validacao.csv`.

O comando segue as células de treino desta fase:

- herda do vanilla a semente, o lote, o plano, a ordem das janelas e o scheduler, mas não os pesos;
- calcula a dimensão interna que aproxima os parâmetros;
- treina com FlashAttention obrigatório e `torch.compile(fullgraph=True)`;
- ao concluir, grava `resumo.json`, a comparação com o vanilla e as gerações comparativas com os três prompts fixos.

As verificações sintéticas de GPU e o benchmark opcional não são executados. A retomada pelo terminal confere a assinatura do código do `train.py`; um checkpoint incompleto do notebook não é retomado por ele. Demais regras no [README geral](../README.md#treino-pelo-terminal).

### Notebook

Salve o notebook com o nome exato `gpt_rmsnorm_swiglu_fase3.ipynb`, pois o código utiliza esse caminho na assinatura. Confira a localização da fase, dos dados e da pasta vanilla na inicialização. `PASTA_VANILLA_MANUAL` permite apontar para a referência quando ela não for encontrada automaticamente.

### Consultar os resultados concluídos

Para recarregar a execução sem adicionar passos ou repetir as verificações sintéticas:

```python
EXECUTAR_TREINO = False
EXECUTAR_BENCHMARK = False
EXECUTAR_VERIFICACOES_GPU = False
AVALIAR_TESTE = False
use_contexto = True
```

`GERAR_AMOSTRAS=False` evita refazer as gerações oficiais. Executar as células de avaliação e comparação pode atualizar os arquivos derivados, mesmo com o treino desativado. Preserve o pacote congelado como registro original.

### Verificar o pipeline antes de um novo treino

Em uma cópia independente, sem checkpoint anterior na pasta de saída:

```python
EXECUTAR_TREINO = False
EXECUTAR_BENCHMARK = False
EXECUTAR_VERIFICACOES_GPU = True
```

Depois de conferir as verificações, habilite o treino e desative os testes sintéticos:

```python
EXECUTAR_TREINO = True
EXECUTAR_BENCHMARK = False
EXECUTAR_VERIFICACOES_GPU = False
```

Reinicie o kernel e execute em ordem. O treino inicializa a variante do zero; não acrescente uma época para compensar resultados e não altere o orçamento em relação ao vanilla.

### Retomada de execução interrompida

Mantenha a mesma pasta, código, dados e configuração, com `use_contexto=True`. O checkpoint restaura pesos, otimizador, scheduler, scaler, RNGs, ordem das janelas, históricos e próximo passo. O loop recusa ultrapassar o orçamento já concluído.

O código confere a configuração e a assinatura da execução. Para modificar funções/classes ou fazer uma repetição independente, preserve os resultados atuais e utilize outra saída ou uma cópia isolada do projeto. Alterar controles não é equivalente a modificar as funções assinadas.

## Resultados de qualidade

As métricas abaixo são as registradas em `resumo.json` e `comparacao_vanilla.csv`, sobre os melhores checkpoints. O melhor registro periódico da variante ocorreu no passo final, 13.424.

| Modelo | Parâmetros totais e ativos | Loss | PPL | BPB |
|---|---:|---:|---:|---:|
| Vanilla | 11.414.016 | 4,583627 | 97,8687 | 1,321309 |
| RMSNorm + SwiGLU | 11.414.104 | 4,572158 | 96,7527 | 1,318003 |

A perplexidade ficou aproximadamente **1,14% menor**, e o BPB **0,25% menor** que o vanilla. São diferenças descritivas de uma semente, sem teste de significância nem atribuição individual a RMSNorm ou SwiGLU.

A avaliação final recarrega o melhor checkpoint e mede novamente a validação. Há diferenças numéricas muito pequenas em relação à linha periódica do CSV; para a tabela final, usa-se a reavaliação consolidada no resumo.

### Histórico da variante

![Histórico de treino e validação de RMSNorm mais SwiGLU](resultados_treino_4_rmsnorm_swiglu/historico.png)

**Leitura:** o gráfico registra as avaliações ao longo do orçamento, com eixo em tokens processados. A loss de treino é a média acumulada; a validação é calculada na partição preservada. O ponto inicial de treino não tem média definida, pois nenhum token foi consumido.

### Comparação com o vanilla

![Curvas de loss do vanilla e de RMSNorm mais SwiGLU](resultados_treino_4_rmsnorm_swiglu/curvas_comparativas.png)

**Leitura:** os painéis mostram treino e validação contra milhões de tokens processados. As fontes são `performance.csv` e `validacao.csv` dos dois modelos. A tabela final deve ser consultada para quantificar as pequenas diferenças visuais.

## Resultados de eficiência

| Modelo | Tokens/s de treino | Pico alocado MiB | Tempo do ciclo s |
|---|---:|---:|---:|
| Vanilla | 158.296 | 605,25 | 311,93 |
| RMSNorm + SwiGLU | 155.263 | 604,27 | 364,05 |

O tempo acumulado de treino da variante foi **177,07 s**. Seu throughput foi ligeiramente menor, enquanto o pico de memória ficou próximo ao do vanilla. O maior tempo do ciclo não deve ser atribuído apenas ao cálculo do modelo: inclui validação, persistência e efeitos da sessão.

O tempo do ciclo exclui a preparação completa dos dados e as análises posteriores. O contador é atualizado antes da gravação de checkpoint, portanto não cobre integralmente o custo da última gravação. Compilação, instrumentação e retomadas também limitam comparações temporais.

Tokens/s é o total de tokens dividido pelo tempo de treino registrado. O pico é memória GPU alocada pelo PyTorch, não memória reservada, tamanho de checkpoint ou RAM do sistema. Compare estes números com o treino completo vanilla, não com uma etapa isolada do benchmark curto.

## Análises específicas da fase

### Efeito conjunto e comparação com o vanilla

O ajuste da dimensão interna do SwiGLU para 683 aproximou o total de parâmetros ao vanilla. Com o mesmo orçamento de tokens, houve pequena melhora nas métricas de validação e nenhum ganho observado de throughput.

As curvas e tabelas das seções anteriores sustentam essa comparação. Como RMSNorm e SwiGLU foram aplicados juntos, não há ablação individual para atribuir a melhora a apenas um componente. O total de parâmetros próximo também não garante FLOPs iguais.

A verificação de três passos comprova a execução do pipeline nas condições testadas; suas losses não são resultados do treino oficial nem medições de desempenho.

## Amostras de geração

Foram produzidas **12 continuações**: três prompts × dois modos × dois modelos, usando os melhores checkpoints de validação.

- `Nos últimos anos,`
- `Este trabalho tem como objetivo`
- `No contexto brasileiro,`

A geração gulosa usa top-k 1. A amostragem usa temperatura 0,9, top-k 20 e top-p 0,9. Cada saída contém 60 novos tokens; os registros incluem semente, configurações e hash do checkpoint.

Consulte [as continuações em texto](resultados_treino_4_rmsnorm_swiglu/amostras_comparativas.txt) e [os registros estruturados](resultados_treino_4_rmsnorm_swiglu/amostras_comparativas.json). As métricas de linguagem não comprovam factualidade ou capacidade de seguir instruções; repetição e continuidade temática exigem inspeção qualitativa.

Os exemplos adicionais são controlados por `GERAR_EXEMPLOS_EXTRAS` e permaneceram desativados. Eles não são necessários para cumprir os três prompts da disciplina.

## Integridade e checkpoints

Os dois pesos recebidos foram conferidos por SHA-256 e correspondem ao resumo:

| Arquivo em `resultados_treino_4_rmsnorm_swiglu/` | SHA-256 |
|---|---|
| `gpt_rmsnorm_swiglu.pt` | `161af93b3f4fa259eabf49eff18ab0850a8c466c3f1a19d0be31563b81c1d866` |
| `gpt_rmsnorm_swiglu_melhor.pt` | `b3afbb3898f1cb623c4711c05bb4fce7d6ce2c2c37a0aa0a5901d2de548e5414` |

Os dois checkpoints registram uma época, próximo passo 13.424, 27.492.352 tokens e a referência vanilla correta. A assinatura das **32 células marcadas com a tag `implementacao`** foi recalculada a partir do notebook recebido e coincide com a assinatura armazenada nos pesos:

```text
3debac73224a2c1b4fd9022d2286e95cd028e70d77fb76cc4fad5d2fcb18c418
```

Essa assinatura cobre as fontes das células marcadas, não o arquivo inteiro nem todo código sem a tag.

Para conferir o melhor checkpoint baixado, execute a partir de `fase-3/`:

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath "resultados_treino_4_rmsnorm_swiglu/gpt_rmsnorm_swiglu_melhor.pt"
```

No Ubuntu/WSL:

```bash
sha256sum resultados_treino_4_rmsnorm_swiglu/gpt_rmsnorm_swiglu_melhor.pt
```

Compare os 64 caracteres, desconsiderando maiúsculas/minúsculas. As rotinas de comparação também conferem a referência vanilla e os hashes dos pesos antes de usar os resultados.

## Limitações e situação da entrega

Uma semente não permite medir variabilidade ou significância. Os achados são locais ao corpus acadêmico, à escala pequena e ao contexto 256. O total de parâmetros foi aproximado, mas isso não iguala FLOPs ou custo computacional; o efeito das duas alterações não foi isolado por ablações.

**Situação:** a nova série contém os quatro treinos obrigatórios concluídos: vanilla, MoE-A, MoE-T e RMSNorm + SwiGLU. Os quatro experimentos opcionais da fase 4 também foram concluídos. O README geral, o artigo e a distribuição de pesos devem refletir os números e hashes desta série.

O avaliador `evaluate.py` está implementado e conferido em CUDA. O alinhamento do artigo e da apresentação e uma eventual interface de treino por comando permanecem no fechamento da entrega. O conjunto de teste não foi avaliado; após sua liberação, os checkpoints registrados devem ser avaliados sem retreino ou seleção pelo teste, com inclusão do BPB no prazo da atividade.

## Referências

- Sebastian Raschka. *Build a Large Language Model (From Scratch)* — [código e materiais](https://github.com/rasbt/LLMs-from-scratch).
- Zhang e Sennrich. *Root Mean Square Layer Normalization* — [artigo](https://arxiv.org/abs/1910.07467).
- Shazeer. *GLU Variants Improve Transformer* — [artigo](https://arxiv.org/abs/2002.05202).
- Enunciado da Atividade 1: configuração base, orçamento, métricas e opção RMSNorm + SwiGLU da trilha de pós-graduação.

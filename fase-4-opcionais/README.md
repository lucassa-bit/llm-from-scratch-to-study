# Fase 4 — MLA, MTP e vocabulários BPE

## Objetivo e conclusões da fase

Investigar compressão de cache, previsão de múltiplos tokens e tamanhos alternativos de vocabulário, comparando cada extensão com o vanilla congelado.

| Experimento | Pergunta | Modificação | Resposta observada nesta rodada |
|---|---|---|---|
| MLA | Quanto cache é economizado e qual o efeito em qualidade e decode? | Compressão conjunta de K/V em dimensão latente 64 |  Reduziu o cache K/V em **87,5%**, mas o decode ficou aproximadamente **5,9% mais lento**. O BPB piorou de **1,3213 para 1,3357**. |
| MTP | A supervisão de alvos futuros melhora a previsão principal? | Duas cabeças auxiliares para t+2 e t+3 |A supervisão auxiliar **não melhorou a previsão principal**: BPB de **1,3620**, com maior custo de treino e memória. | 
| BPE 8k | Qual o efeito de reduzir o vocabulário sobre BPB e custo? | BPE de 8.000 entradas treinado somente no treino | Reduziu parâmetros e memória e aumentou tokens/s, mas piorou o BPB para **1,3700**. |
| BPE 32k | Qual o efeito de ampliar o vocabulário sobre BPB e custo? | BPE de 32.000 entradas treinado somente no treino | Apresentou o menor BPB, **1,2905**, com mais parâmetros, memória e tempo de treino. |

As extensões são opcionais no enunciado. Tokens principais iguais não significam FLOPs, supervisão, quantidade de texto ou tempo iguais.

Os quatro treinos foram concluídos, com 13.424 passos e 27.492.352 tokens principais por configuração. Os oito checkpoints conferem com os hashes dos resumos; as assinaturas das células marcadas conferem com os quatro notebooks executados. Este documento reúne os resultados da nova série, sem reutilizar números das execuções anteriores.

As respostas são locais a esta rodada. Nos vocabulários, parâmetros e exposição ao corpus também variam, como detalhado nas análises específicas.

## Organização dos arquivos

| Notebook | Experimento | Pasta de resultados |
|---|---|---|
| `gpt_mla_fase4.ipynb` | MLA | `resultados_mla/` |
| `gpt_mtp_fase4.ipynb` | MTP | `resultados_mtp/` |
| `gpt_vocab_8k_fase4.ipynb` | BPE 8k | `resultados_vocab_8k/` |
| `gpt_vocab_32k_fase4.ipynb` | BPE 32k | `resultados_vocab_32k/` |

Cada pasta de resultados contém `modelo.pt`, `modelo_melhor.pt`, `resumo.json`, `performance.csv`, `validacao.csv`, `verificacao_pipeline.json`, `treino.png`, `validacao.png`, `amostras_oficiais.json` e a comparação individual com o vanilla em CSV/Markdown. A MLA acrescenta `cache_bytes.csv` e `cache_latencia.csv`.

Os BPEs e caches específicos ficam em `dados_preparados/vocab_8k/` e `dados_preparados/vocab_32k/`. Cada pasta contém `tokenizer.json`, `tokenizer_meta.json` e `tokens_cache.pt`.

A consolidação deste README acrescenta:

- `dados/comparacao_opcionais.csv` e `.json`: tabela dos quatro opcionais com o vanilla;
- `dados/checkpoints_sha256.csv`: hashes dos oito pesos;
- `dados/tokenizadores_sha256.csv`: hashes dos arquivos BPE e assinaturas dos tokenizadores;
- `figuras/`: gráficos consolidados, derivados dos resumos e CSVs desta rodada.

Os pesos, caches e arquivos complementares ignorados pelo Git são distribuídos pela [pasta do Google Drive](https://drive.google.com/drive/folders/1reauX7LgtiufapgeYf9qsxkKj0AQcMZj). Preserve os caminhos relativos ao restaurar a entrega.

## Dados, tokenizador e referência

A referência é `fase-1/resultados_fase1_wsl_flash/`. O SHA-256 de `gpt_corpus.pt`, usado para herdar o protocolo, é:

```text
73390ec0bf18f7ce12265c4fe736ab472f9eb8872c6eb7203a67c646cf48435e
```

O melhor checkpoint vanilla, utilizado no diagnóstico de cache, é `gpt_corpus_melhor.pt`:

```text
0b927a4084ead457c25d142710cf30c52f735af0be0e14e3021e1259b73db539
```

São necessários `data/train.txt`, `data/val.txt`, `data/tokenizer.json`, o resumo e os checkpoints vanilla. O código compara as assinaturas dos textos e do BPE de referência antes da preparação dos dados. Os pesos dos opcionais são inicializados do zero, sem transferência dos pesos treinados do vanilla.

A tokenização usa cache compatível ou processamento por documentos, preservando a fronteira do token especial `<|endoftext|>` e a ordem original. Os novos tokenizadores são treinados somente em `train.txt`; validação não é usada para ajustá-los.

## Modelo e alterações de arquitetura

### MLA — compressão KV conjunta

A adaptação comprime os estados usados para K/V em dimensão 64 e reconstrói as projeções para a atenção. Mantém posições aprendidas, sem RoPE desacoplado; não reproduz toda a arquitetura DeepSeek-V2.

No treino, a atenção usa K/V reconstruídos. No decode, o cache persistente mantém o latente. A equivalência entre forward completo e cache incremental foi testada nos componentes e no teste GPU da MLA, dentro das tolerâncias numéricas utilizadas.

### MTP — cabeças auxiliares

O modelo mantém o tronco e a cabeça principal e acrescenta duas cabeças lineares auxiliares. O objetivo de treino é a média das cross-entropies de t+1, t+2 e t+3. Os alvos auxiliares respeitam o deslocamento e usam `-100` quando não há token válido. Avaliação e geração usam somente a cabeça principal.

### Vocabulários BPE

Os dois BPEs foram treinados exclusivamente no treino, com o processamento da referência e seus tokens especiais. O tamanho do embedding de entrada e da cabeça de logits acompanha o vocabulário; o tronco Transformer mantém a configuração base.

Os arquivos `tokenizer.json` foram conferidos contra `tokenizer_meta.json`, e os tamanhos de 8.000 e 32.000 entradas foram verificados. Os hashes físicos e as assinaturas registradas na execução estão em `dados/tokenizadores_sha256.csv`; são conceitos diferentes, pois a assinatura usa a serialização do tokenizador.

## Protocolo experimental

| Item | Configuração |
|---|---:|
| Blocos Transformer | 4 |
| Cabeças por bloco | 4 |
| Dimensão do modelo | 256 |
| Contexto | 256 tokens |
| Dropout | 0,1 |
| Lote | 8 sequências |
| Tokens principais por passo | 2.048 |
| Passos por experimento | 13.424 |
| Tokens principais por experimento | 27.492.352 |
| Semente | 42 |
| Warmup | 1.342 passos |
| LR inicial / máximo / mínimo | 3e-5 / 3e-4 / 3e-5 |
| Gradient clipping | Norma 1,0 |
| Weight decay | 0,1 em matrizes; zero em vetores |
| Validação | Inicial e aproximadamente a cada 10% |
| Checkpoints | A cada 500 passos e ao encerrar a sessão |

O scheduler e o orçamento são herdados do vanilla. Os passos contam por lote consumido, inclusive quando AMP ignora uma atualização. Foram registrados dois updates ignorados em MLA, dois em BPE 8k, dois em BPE 32k e um em MTP.

Foram conferidos 11 registros de validação e a conclusão no passo 13.424 em cada experimento. Todos os melhores registros ocorreram no final do orçamento. Loss, perplexidade e BPB avaliam somente a previsão principal t+1.

## Ambiente e verificações do pipeline

As execuções usam o ambiente WSL/CUDA da série, com PyTorch `2.14.1+cu130` e RTX 5060 de 8 GB. O treino utiliza FP16/GradScaler, FlashAttention via SDPA, AdamW fused e `torch.compile(fullgraph=True)`. Os limites de threads de tokenização e compilação são definidos antes das importações para reduzir pressão sobre RAM.

Os testes de componentes verificam causalidade, shapes e alvos/cache aplicáveis. Os testes GPU executam três passos com o pipeline otimizado em modelos separados, exigindo ao menos um update aplicado. Os arquivos `verificacao_pipeline.json` estão presentes nos quatro resultados; seus passos não entram no orçamento oficial.

## Como consultar, executar e retomar

### Avaliação independente pelo terminal

O avaliador da raiz foi conferido na validação completa em CUDA/FP16/FlashAttention. Todas as configurações desta fase passaram na comparação com os resumos, dentro da tolerância absoluta de `1e-4` BPB, sem retreino.

Execute a partir da raiz do projeto:

```bash
python evaluate.py --model mla --split val --device cuda --check-reference
python evaluate.py --model mtp --split val --device cuda --check-reference
python evaluate.py --model vocab-8k --split val --device cuda --check-reference
python evaluate.py --model vocab-32k --split val --device cuda --check-reference
```

A avaliação usa o tokenizador correspondente a cada checkpoint. O teste reservado permanece separado e não foi avaliado.

Consulte a [conferência geral](../tests/README.md) e as [evidências em JSON](../avaliacoes/val_20261215T080824_084156Z/resultados.json). Os valores das tabelas desta fase continuam sendo os resumos congelados.

### Treino pelo terminal

A partir da raiz do projeto, no ambiente CUDA com FlashAttention, execute um experimento por vez:

```bash
python train.py --experiment mla
python train.py --experiment mtp
python train.py --experiment vocab-8k
python train.py --experiment vocab-32k
python train.py --experiment vocab-32k --dry-run
python train.py --experiment mtp --output-dir execucoes/mtp-rep2
python train.py --experiment mla --max-steps-session 1000      # equivale a PASSOS_NESTA_SESSAO
python train.py --experiment mla --resume
```

Além dos dados da fase 1, são necessários `resumo.json`, `gpt_corpus.pt` e `gpt_corpus_melhor.pt` de `fase-1/resultados_fase1_wsl_flash/`. MLA e MTP usam o tokenizador 16k e a mesma ordem de janelas do vanilla.

Os vocabulários usam `fase-4-opcionais/dados_preparados/vocab_{8k,32k}/`. O tokenizador é reutilizado se `tokenizer_meta.json` conferir; se não existir, é treinado somente em `train.txt`. As janelas são sorteadas com a semente da referência, e a repetição necessária para completar o orçamento fica registrada em `especificacao.exposicao`, com `ADMITIR_REPETICAO_VOCAB=True`, como nos notebooks.

O comando executa a preparação, `criar_execucao_opcional`, `treinar_opcional` e `finalizar_opcional`. Depois grava os gráficos, a medição de cache da MLA, as gerações com os três prompts fixos e a comparação com o vanilla. Os testes de componentes e de pipeline GPU (`verificacao_pipeline.json`) não são executados. Seus passos não entravam no orçamento e usavam `fork_rng`.

A especificação v2 já registrava `assinatura_codigo`. Pelo terminal, ela é a assinatura dos módulos do `train.py`; por isso, um checkpoint incompleto de notebook não é retomado pelo comando. Em checkout Windows com `core.autocrlf=true`, os `tokenizer.json` preparados ficam com CRLF e deixam de conferir com os metadados. O `--dry-run` indica a restauração. Demais regras no [README geral](../README.md#treino-pelo-terminal).

### Notebooks

Coloque os quatro notebooks na pasta `fase-4-opcionais/` e preserve os nomes da tabela de organização. A inicialização localiza o arquivo, os dados e a referência vanilla; `PASTA_VANILLA_MANUAL` permite apontar diretamente para o baseline quando necessário.

### Consultar a rodada concluída

Use os arquivos desta série e os controles:

```python
EXECUTAR_TREINO = False
EXECUTAR_VERIFICACOES_GPU = False
GERAR_DIAGNOSTICOS_FINAIS = False
```

O notebook recarrega checkpoints compatíveis. `finalizar_opcional` exige orçamento completo para declarar o resultado. Reexecutar avaliação, comparação ou gráficos pode atualizar arquivos derivados; preserve os pacotes congelados como registro original.

### Novo treino independente

Preserve as pastas anteriores antes de usar uma saída nova. Na primeira passagem:

```python
EXECUTAR_TREINO = False
EXECUTAR_VERIFICACOES_GPU = True
```

Após os testes, salve, reinicie o kernel e execute em ordem com:

```python
EXECUTAR_TREINO = True
EXECUTAR_VERIFICACOES_GPU = False
GERAR_DIAGNOSTICOS_FINAIS = True
PASSOS_NESTA_SESSAO = None
```

`None` executa até o orçamento. Um inteiro positivo limita os novos passos da sessão, salvando o checkpoint. Esses passos pertencem ao mesmo orçamento. Cada extensão deve usar kernel próprio; execute uma por vez na GPU. Os quatro arquivos separados não iniciam automaticamente uma fila.

### Retomada

O checkpoint guarda modelo, otimizador, scheduler, GradScaler, RNGs, ordem das janelas, contadores e históricos. A especificação confere experimento, configuração, dados, tokenizador, exposição, assinatura de código e referência vanilla. Um orçamento já completo não recebe novos passos.

Uma alteração de funções assinadas pode tornar o checkpoint incompatível. Para novos experimentos, use outra saída ou cópia isolada, sem remover as verificações. A avaliação por comando está disponível em `evaluate.py`, na raiz, e sua conferência em CUDA foi aprovada. Treino e retomada estão disponíveis nos notebooks e em `train.py` (seção anterior).

## Resultados de qualidade

| Modelo | Parâmetros totais | Ativos treino / inferência | Loss/token | PPL | BPB ↓ |
|---|---:|---:|---:|---:|---:|
| Vanilla 16k | 11.414.016 | 11.414.016 / 11.414.016 | 4,583627 | 97,8687 | 1,321309 |
| MLA | 11.086.336 | 11.086.336 / 11.086.336 | 4,633679 | 102,8919 | 1,335737 |
| MTP | 19.606.016 | 19.606.016 / 11.414.016 | 4,724912 | 112,7206 | 1,362036 |
| BPE 8k | 7.318.016 | 7.318.016 / 7.318.016 | 4,316520 | 74,9274 | 1,369982 |
| BPE 32k | 19.606.016 | 19.606.016 / 19.606.016 | 4,757537 | 116,4587 | 1,290524 |

**Loss por token e perplexidade são comparáveis somente com o mesmo tokenizador. Entre 8k, 16k e 32k, use BPB.** O denominador é o mesmo texto de validação, com 7.899.671 bytes UTF-8; todos os alvos após o primeiro token são cobertos, incluindo a cauda.

![BPB dos quatro opcionais e do vanilla](figuras/comparacao_bpb.png)

**Leitura:** menor BPB representa menor perda por byte. O 32k apresentou o menor BPB observado, aproximadamente 2,33% abaixo do vanilla. Isso não isola um efeito causal do tamanho do vocabulário, pois capacidade e exposição também mudam.

![Evolução do BPB na validação dos opcionais](figuras/curvas_validacao_bpb.png)

**Leitura:** o eixo horizontal mede tokens principais de treino. A linha horizontal tracejada é apenas o **BPB final do vanilla**, não sua curva ao longo do treinamento. As curvas dos opcionais vêm de seus `validacao.csv`.

## Resultados de eficiência

| Modelo | Tokens/s | Pico GPU alocado MiB | Tempo de treino s | Tempo do ciclo s |
|---|---:|---:|---:|---:|
| Vanilla 16k | 158.296 | 605,25 | 173,68 | 311,93 |
| MLA | 151.933 | 599,83 | 180,95 | 338,27 |
| MTP | 92.705 | 1.154,79 | 296,56 | 506,59 |
| BPE 8k | 201.695 | 394,77 | 136,31 | 221,26 |
| BPE 32k | 123.014 | 1.016,27 | 223,49 | 421,74 |

![Throughput, memória e tempo do ciclo dos opcionais](figuras/eficiencia_opcionais.png)

**Leitura:** throughput é tokens principais divididos pelo tempo de treino registrado. Entre vocabulários, tokens/s não equivale a bytes/s iguais. MTP acrescenta cabeças e supervisão; seus tokens principais não contabilizam todos os rótulos auxiliares como unidades independentes do orçamento.

O tempo do ciclo inclui validação, persistência e efeitos da sessão, mas não toda a preparação dos dados nem as análises finais. Como o contador é atualizado antes do salvamento, o custo da última gravação não fica integralmente coberto. Compilação, aquecimento e retomadas limitam comparações temporais. Pico alocado não é memória reservada, tamanho de cache ou RAM do sistema.

## Análises específicas da fase

### MLA — cache e decode

![Memória do cache e decode medido da MLA](figuras/cache_mla.png)

#### Cache persistente

Com quatro blocos, lote 1, contexto de 256 tokens e FP16:

| Modelo | Cache persistente |
|---|---:|
| Vanilla | 1.048.576 bytes (1.024 KiB) |
| MLA conjunta | 131.072 bytes (128 KiB) |

A redução medida é **87,5%**. Isso se refere aos tensores persistentes do cache, não a uma redução equivalente de toda a VRAM. Os tamanhos para 32, 64, 128 e 256 tokens estão em `resultados_mla/cache_bytes.csv`.

#### Velocidade de decode

Foram medidos prefill de 32 tokens e 64 passos incrementais sobre tokens fixos da validação, com uma rodada inicial de aquecimento e três repetições medidas. Não é um teste de geração livre ponta a ponta.

| Modelo | Decode mediano tokens/s | Pico incremental MiB |
|---|---:|---:|
| Vanilla | 303,12 | 15,09 |
| MLA conjunta | 285,16 | 14,08 |

A MLA foi aproximadamente **5,92% mais lenta** no decode mediano desta rodada. As hastes da figura representam mínimo e máximo observados, não intervalos de confiança. O BPB piorou em relação ao vanilla: a compressão economizou cache sem demonstrar ganho de qualidade ou velocidade nesta configuração.

![Loss de treino principal da MLA](resultados_mla/treino.png)

![Validação da MLA](resultados_mla/validacao.png)

### MTP — supervisão e resultado

Cada horizonte auxiliar recebeu **27.492.352 rótulos válidos** nesta execução. Portanto, o total de tokens principais iguala o orçamento declarado, mas não iguala supervisão nem custo computacional ao vanilla. São 19.606.016 parâmetros no modelo treinado e 11.414.016 ativos na inferência principal, segundo a convenção do resumo.

O MTP apresentou BPB 1,362036, pior que o vanilla. Isso não refuta MTP em geral: as cabeças são lineares, o orçamento é curto e a ponderação é a média simples; não há blocos auxiliares próprios nem decode especulativo.

![Loss principal t+1 do treino MTP](resultados_mtp/treino.png)

![Validação principal t+1 do MTP](resultados_mtp/validacao.png)

**Leitura:** o gráfico de treino representa a loss principal t+1, não a média total do objetivo MTP. As losses por horizonte são registradas em `performance.csv`.

### Vocabulários — exposição e resultado

#### Exposição ao corpus com orçamento fixo

| Configuração | Tokens disponíveis | Janelas consumidas | Janelas repetidas | Passagens equivalentes pelas janelas |
|---|---:|---:|---:|---:|
| MLA | 27.492.935 | 107.392 | 0 | 100,00% |
| MTP | 27.492.935 | 107.392 | 0 | 100,00% |
| BPE 8k | 30.287.431 | 107.392 | 0 | 90,77% |
| BPE 32k | 25.847.382 | 107.392 | 6.426 | 106,36% |

O 8k usa um prefixo de uma permutação das janelas disponíveis. O 32k precisa de outra permutação parcial para completar o orçamento, repetindo **6.426 janelas**. A repetição é permitida explicitamente e registrada. Não descreva esses dois treinos como uma passagem idêntica pelo mesmo texto.

#### BPE 8k

O BPB foi 1,369982. A memória e o número de parâmetros foram menores, mas a qualidade por byte ficou abaixo do vanilla. A perplexidade 74,9274 não demonstra superioridade sobre 16k/32k: a unidade de tokenização é diferente.

![Loss de treino com BPE 8k](resultados_vocab_8k/treino.png)

![Validação com BPE 8k](resultados_vocab_8k/validacao.png)

#### BPE 32k

O BPB foi 1,290524, o menor observado entre os vocabulários. Há mais parâmetros, mais texto por contexto em média e exposição distinta ao treino. Essas diferenças impedem isolar o tamanho do vocabulário como única causa do resultado.

![Loss de treino com BPE 32k](resultados_vocab_32k/treino.png)

![Validação com BPE 32k](resultados_vocab_32k/validacao.png)

**Leitura das curvas individuais:** elas mostram loss por token do respectivo experimento. Não compare as alturas das losses entre BPEs como medida direta de qualidade. A comparação entre tokenizadores está na figura de BPB.

## Amostras de geração

Cada experimento produziu seis continuações: três prompts × geração gulosa/amostrada. São **24 amostras dos opcionais**, sem contar as já produzidas pelo vanilla.

- `Nos últimos anos,`
- `Este trabalho tem como objetivo`
- `No contexto brasileiro,`

A geração usa 60 novos tokens, top-k 1 no modo guloso e temperatura 0,9, top-k 20, top-p 0,9 na amostragem. As saídas estão em `amostras_oficiais.json` de cada pasta. São diagnósticos qualitativos, sem comprovação de factualidade ou qualidade equivalente à de modelos de conversação.

## Integridade e checkpoints

Os hashes abaixo foram calculados sobre os oito arquivos binários enviados e conferem com os resumos:

| Caminho relativo a `fase-4-opcionais/` | SHA-256 |
|---|---|
| `resultados_mla/modelo.pt` | `451af67c8bd9999fe3c3927b0f75bf97bd4d5da1cc4d02fd1ee24e68e63bbd86` |
| `resultados_mla/modelo_melhor.pt` | `23a59b704f5bc5d05f9e222b19053113952e4b778bfdc07239a5ff351731f601` |
| `resultados_mtp/modelo.pt` | `b9c84316b194c6f78978c57f87957a4cc0b8f052e9d3564335e7b0a846f97ab0` |
| `resultados_mtp/modelo_melhor.pt` | `58c4d53f79ccc77dd926930a0e05bf8876d8ea180fe5b4a1bb79d5950941c5a6` |
| `resultados_vocab_8k/modelo.pt` | `ebd73ede2491e2cc113a5856a85c49453b221d6a5437930719bfccaa5664d268` |
| `resultados_vocab_8k/modelo_melhor.pt` | `54f6dcfaa37c42e03311998a16b73097e5de403a1a31412430bc0e4830b72951` |
| `resultados_vocab_32k/modelo.pt` | `38c936e7f9c29b8c0685a12c5849a26bb763e9a0b6220be319f8e342995b0e09` |
| `resultados_vocab_32k/modelo_melhor.pt` | `a64dba04e7a6439231163b6e3a677153fc8ebb95017c13b78f36ad52849d02ea` |

As células com a tag `implementacao` dos quatro notebooks executados têm a assinatura comum:

```text
74646901ecd9bf07bd62b3bf4898e2325c7efa90c846fb85e8e30a11c0c34d44
```

As funções/classes comuns são as mesmas; o experimento fica distinguido pela configuração e especificação. Essa assinatura cobre as fontes marcadas, não o arquivo completo nem as saídas das células.

Para conferir um peso baixado, execute a partir de `fase-4-opcionais/`:

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath "resultados_mla/modelo_melhor.pt"
```

No Ubuntu/WSL:

```bash
sha256sum resultados_mla/modelo_melhor.pt
```

Compare os 64 caracteres, desconsiderando maiúsculas/minúsculas. Para avaliação, associe cada modelo ao seu próprio tokenizador. Não use BPE 16k com pesos 8k/32k.

## Limitações e situação da entrega

Os resultados têm uma semente, escala pequena e corpus acadêmico específico. MLA e MTP são adaptações explicitadas, não reproduções completas das arquiteturas de referência. Ativos, FLOPs, supervisão, exposição a bytes e custo de execução não foram igualados em todas as extensões. As diferenças pequenas não sustentam significância estatística ou superioridade geral.

Com esta fase, a nova série contém os quatro treinos obrigatórios e quatro opcionais concluídos. Não é necessário repetir os treinos com base na conferência dos arquivos. O README geral já registra esta série e a conferência do avaliador. O artigo, a apresentação e a distribuição dos pesos devem permanecer alinhados aos resultados e hashes congelados.

O teste reservado ainda não foi avaliado. Quando liberado, deverá ser executado nos checkpoints previamente registrados, sem retreino ou seleção pelo teste, com inclusão do BPB no prazo previsto pela atividade.

## Referências

- Sebastian Raschka. *Build a Large Language Model (From Scratch)* — [código e materiais](https://github.com/rasbt/LLMs-from-scratch).
- DeepSeek-AI. *DeepSeek-V2* — [artigo](https://arxiv.org/abs/2405.04434).
- Gloeckle et al. *Better & Faster Large Language Models via Multi-token Prediction* — [artigo](https://arxiv.org/abs/2404.19737).
- Sennrich et al. *Neural Machine Translation of Rare Words with Subword Units* — [artigo](https://aclanthology.org/P16-1162/).
- Enunciado da Atividade 1: orçamento, métricas e extensões opcionais da pós-graduação.

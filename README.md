# GPT em português: vanilla, Mixture of Experts e extensões

Projeto da disciplina de Modelos de Linguagem do Mestrado em Ciência da Computação da UFCG.

**Autor:** Lucas Santos Andrade.

Implementação e estudo experimental de um Transformer decoder-only treinado do zero em introduções de trabalhos acadêmicos da UFCG. O projeto compara um vanilla reduzido com duas variantes Mixture of Experts (MoE), uma modificação conjunta RMSNorm + SwiGLU e extensões opcionais: MLA, multi-token prediction e vocabulários BPE de 8k e 32k.

Os notebooks mantêm a organização **Funções → Classes → Implementação**. Cada experimento tem seus próprios checkpoints e logs. As comparações usam orçamento fixo de tokens principais, contexto e semente; diferenças de parâmetros, supervisão e exposição ao texto são declaradas.

## Status

| Etapa | Situação das execuções |
|---|---|
| Treino 1: vanilla otimizado e benchmark das otimizações | Concluído |
| Treinos 2 e 3: MoE por orçamento de ativos/totais | Concluídos |
| Utilização dos especialistas, categorias, centros e áreas | Análises realizadas |
| Treino 4: RMSNorm + SwiGLU | Concluído |
| Extensões: MLA, MTP, vocabulário 8k e 32k | Quatro treinos adicionais concluídos |
| Avaliação no teste reservado | Aguardando disponibilização do conjunto pelo professor |

Os resultados abaixo são de **validação**. Não representam avaliação no conjunto de teste. As execuções concluídas não garantem, por si só, que todos os artefatos já estejam versionados no repositório; confira o checklist de entrega ao final.

## Organização do projeto

Caminhos utilizados na execução local. `fase 1`, `fase1` e `fase-1` são aceitos por alguns notebooks como localização do vanilla; neste README, a forma padronizada é `fase-1`.

| Caminho | Conteúdo |
|---|---|
| `data/train.txt` e `data/val.txt` | Textos originais de treino e validação |
| `data/train.parquet` e `data/val.parquet` | Documentos e metadados para as análises MoE |
| `data/tokenizer.json` | BPE de referência com vocabulário de 16k |
| `data/tokens_cache_fase1.pt` | Cache 16k, quando disponível e compatível |
| `fase-1/gpt_vanilla_fase1.ipynb` | Vanilla e benchmark de desempenho |
| `fase-1/resultados_fase1_wsl_flash/` | Resultados e checkpoints vanilla |
| `fase-2/gpt_moe_fase2.ipynb` | Notebook de referência da fase MoE; use o nome efetivamente salvo no projeto |
| `fase-2/resultados_treino_2_ativos/` | MoE com ativos aproximados aos do vanilla |
| `fase-2/resultados_treino_3_totais/` | MoE com totais aproximados aos do vanilla |
| `fase-2/analise_moe/` | Manifestos, roteamento, CSVs, gráficos e gerações |
| `fase-3/gpt_rmsnorm_swiglu_fase3.ipynb` | Modificação conjunta RMSNorm + SwiGLU |
| `fase-3/resultados_treino_4_rmsnorm_swiglu/` | Resultados do treino 4 |
| `fase-4-opcionais/gpt_opcionais_fase4.ipynb` | Seleção e execução das extensões opcionais |
| `fase-4-opcionais/dados_preparados/` | Tokenizadores e caches de 8k/32k |
| `fase-4-opcionais/resultados_mla/` | Resultados MLA e medições de cache/decode |
| `fase-4-opcionais/resultados_mtp/` | Resultados MTP |
| `fase-4-opcionais/resultados_vocab_8k/` | Resultados com BPE 8k |
| `fase-4-opcionais/resultados_vocab_32k/` | Resultados com BPE 32k |
| `fase-4-consolidada/` | README dos opcionais, relatório, tabelas, gráficos, resumos e evidências |

Os pacotes anteriores podem ter usado `fase-4`; a execução final ocorreu em `fase-4-opcionais`. Não renomeie pastas de uma execução ativa sem conferir os caminhos do notebook. A pasta consolidada documenta as execuções e não substitui as pastas de resultados.

## Ambiente

As execuções reportadas usaram Ubuntu via WSL2, Python 3.12.3, PyTorch **2.14.1+cu130** e GPU **NVIDIA GeForce RTX 5060 de 8 GB**. Os números não foram medidos numa T4.

O ambiente Python utilizado está em `/home/lucas/ambientes/llm`, com o kernel **LLM - WSL CUDA**. O suporte ao backend FlashAttention foi verificado no WSL. A instalação Windows utilizada anteriormente não possuía esse backend compilado.

### Ambiente já existente

No terminal Ubuntu/WSL:

```bash
cd /mnt/d/llm-from-scratch
source /home/lucas/ambientes/llm/bin/activate
```

Confira a instalação:

```bash
python - <<'PY'
import sys
import torch

print('Python:', sys.executable)
print('PyTorch:', torch.__version__)
print('CUDA disponível:', torch.cuda.is_available())
print('FlashAttention compilado:', torch.backends.cuda.is_flash_attention_available())
if torch.cuda.is_available():
    print('GPU:', torch.cuda.get_device_name(0))
PY
```

Para os treinos oficiais, os indicadores CUDA e FlashAttention devem ser `True`. Disponibilidade compilada, isoladamente, não comprova que todo formato de entrada utiliza o backend; os testes de execução dos notebooks também devem passar.

### Preparar um ambiente novo

Execute somente se precisar criar um ambiente, usando um Python compatível com o pacote observado. Não é necessário reinstalar o ambiente que já executou os treinos.

```bash
python3 -m venv /home/lucas/ambientes/llm
source /home/lucas/ambientes/llm/bin/activate
python -m pip install --upgrade pip
python -m pip install torch==2.14.1 --index-url https://download.pytorch.org/whl/cu130
python -m pip install tokenizers numpy matplotlib pandas pyarrow jupyterlab ipykernel nbconvert
python -m ipykernel install --user --name llm-wsl-cuda --display-name "LLM - WSL CUDA"
```

Essas instruções especificam a versão observada do PyTorch; a compatibilidade com a GPU também depende do driver do host. As demais dependências acima não estão fixadas por versão. Para registrar o ambiente completo efetivamente utilizado:

```bash
python -m pip freeze > requirements-wsl.txt
```

O arquivo gerado deve ser conferido e versionado. Este comando registra o ambiente atual, não recupera automaticamente as versões históricas caso elas tenham mudado após os treinos.

Abra o projeto no VS Code conectado ao WSL e selecione o kernel **LLM - WSL CUDA**. Como alternativa, inicie JupyterLab a partir do ambiente ativado:

```bash
python -m jupyterlab
```

## Dados

O corpus contém introduções de trabalhos acadêmicos da UFCG. O treino possui **20.722 documentos**, a validação **1.152**, distribuídos por 11 centros. Os Parquets conservam metadados, incluindo `sigla_centro`, usados na análise de roteamento.

O tokenizador de referência gera **27.492.935 tokens de treino** e **1.578.446 de validação**. A avaliação 16k contabiliza 1.578.445 alvos de próximo token. O texto de validação tem **7.899.671 bytes UTF-8**.

Os textos utilizam o separador `\n<|endoftext|>\n` entre documentos, preservando o formato do corpus de referência. Não recrie `train.txt`/`val.txt` a partir dos Parquets com outra ordem, limpeza ou separação para avaliar os checkpoints existentes: os hashes dos dados precisam coincidir.

Os BPEs 8k e 32k foram treinados somente em `train.txt`. Validação e teste não são usados para ajustar tokenizadores. O 16k é o tokenizador de referência pedido no item específico da trilha de pós-graduação.

## Protocolo experimental

| Item | Configuração |
|---|---:|
| Blocos Transformer | 4 |
| Cabeças de atenção | 4 |
| Dimensão do modelo | 256 |
| Contexto | 256 tokens |
| Dropout | 0,1 |
| Tamanho do lote | 8 |
| Tokens principais por passo | 2.048 |
| Passos por configuração | 13.424 |
| Tokens principais por configuração | 27.492.352 |
| Semente | 42 |
| Warmup | 1.342 passos |
| Learning rate inicial / máximo / mínimo | 3e-5 / 3e-4 / 3e-5 |
| Decaimento após warmup | Cosine |
| Gradient clipping | Norma 1,0 |

As quatro otimizações são FP16 com GradScaler, FlashAttention via `scaled_dot_product_attention`, AdamW fused e `torch.compile`. Não houve busca diferenciada de learning rate para favorecer uma variante. Loss, perplexidade e BPB de validação excluem a loss auxiliar MoE e os horizontes auxiliares MTP.

O orçamento é calculado por lote × contexto × passos consumidos. O scheduler avança por lote, inclusive quando o GradScaler ignora um update. Cada configuração roda com uma única semente; não foram estimados intervalos de confiança ou significância estatística.

O número de parâmetros ativos é uma convenção de comparação que inclui as matrizes compartilhadas e os especialistas/cabeças utilizados. Não equivale a FLOPs iguais nem a igual velocidade de execução.

## Como executar

### Antes de começar

1. Disponibilize os dados nos caminhos da seção de organização.
2. Abra o notebook da fase no ambiente WSL com CUDA/FlashAttention.
3. Preserve o nome esperado do notebook: alguns arquivos usam o próprio código para calcular uma assinatura de execução.
4. Execute as células em ordem: **Funções → Classes → Implementação**.
5. Para uma execução independente, use uma cópia isolada do projeto ou das pastas de saída, com os mesmos dados e protocolo. Não sobrescreva os resultados de referência.

Os diretórios com checkpoints existentes são tratados como retomada, não como um novo treino. As configurações, dados e assinaturas precisam coincidir para continuar de onde parou.

### Fase 1 — vanilla e otimizações

Abra `fase-1/gpt_vanilla_fase1.ipynb`.

Para conferir os dados e consultar uma execução concluída, mantenha:

```python
MODO_DEMONSTRACAO = False
EXECUTAR_TREINO = False
EXECUTAR_BENCHMARK = False
```

Para uma reprodução em saída isolada, habilite `EXECUTAR_BENCHMARK=True` para as rodadas curtas antes/depois das otimizações. Confira o resultado e depois habilite `EXECUTAR_TREINO=True` para o orçamento oficial. O benchmark é separado do resultado de throughput do treino completo; não some seus passos ao orçamento oficial.

Preserve `gpt_corpus.pt`, `gpt_corpus_melhor.pt`, `resumo.json`, CSVs, resultados do benchmark e amostras. Execute a fase 1 antes das demais se os arquivos de referência ainda não estiverem disponíveis.

### Fase 2 — MoE

Abra o notebook da fase 2, execute as definições e as verificações de forward/backward, parâmetros, loteamento e pipeline otimizado. A fase contém duas execuções:

| Identificador | Especialistas | Top-k | Dimensão interna | Objetivo de comparação |
|---|---:|---:|---:|---|
| `treino_2_ativos` | 8 | 2 | 510 | Aproximar os parâmetros ativos do vanilla |
| `treino_3_totais` | 8 | 2 | 127 | Aproximar os parâmetros totais do vanilla |

Execute a seção correspondente a cada experimento, mantendo suas pastas separadas. A loss de treino é `loss_linguagem + 0.01 * loss_balanceamento`, com redução auxiliar pela média dos quatro blocos. A loss reportada de validação é somente de linguagem.

Depois dos dois treinos, execute as células de comparação e análise em `analise_moe`: utilização ao longo do tempo, amostra fixa de roteamento, categorias de tokens, centros, áreas e gerações. A amostra contém 352 janelas, 90.112 tokens de entrada e 282 documentos. Reutilize o mesmo manifesto para ambos os modelos.

A contagem de ativos do treino 2 difere do vanilla em +0,008831%; a contagem total do treino 3 difere em −0,009252%. Os desvios decorrem de dimensões inteiras, biases e roteador. Não descreva essas igualdades aproximadas como FLOPs ou custo temporal idênticos.

### Fase 3 — RMSNorm + SwiGLU

Abra `fase-3/gpt_rmsnorm_swiglu_fase3.ipynb`.

Para verificar uma configuração nova antes de treinar:

```python
EXECUTAR_TREINO = False
EXECUTAR_BENCHMARK = False
EXECUTAR_VERIFICACOES_GPU = True
```

Após os testes, utilize `EXECUTAR_TREINO=True` e `EXECUTAR_VERIFICACOES_GPU=False`. Salve, reinicie o kernel e execute em ordem. Para apenas consultar a execução já concluída, mantenha os três controles desativados.

A variante substitui LayerNorm por RMSNorm e o MLP GELU por SwiGLU de dimensão interna 683. São 11.414.104 parâmetros, apenas 88 acima do vanilla. A modificação é avaliada como conjunto permitido pelo enunciado; não se atribui o efeito individualmente a RMSNorm ou SwiGLU. Não utiliza RoPE, portanto extrapolação de contexto 512/1024 não se aplica.

### Fase 4 — opcionais

O notebook de trabalho é `fase-4-opcionais/gpt_opcionais_fase4.ipynb`. Selecione uma opção por execução:

```python
EXPERIMENTO = 'vocab_32k'  # 'mla', 'mtp', 'vocab_8k', 'vocab_32k'
EXECUTAR_TREINO = False
EXECUTAR_VERIFICACOES_GPU = True
GERAR_DIAGNOSTICOS_FINAIS = True
PASSOS_NESTA_SESSAO = None
ADMITIR_REPETICAO_VOCAB = True
PASTA_VANILLA_MANUAL = None
```

Se o vanilla estiver fora dos locais detectados automaticamente, informe `PASTA_VANILLA_MANUAL`. Execute os testes; em seguida, para treinar uma configuração ainda não concluída ou retomar seu checkpoint compatível:

```python
EXECUTAR_TREINO = True
EXECUTAR_VERIFICACOES_GPU = False
```

Salve, reinicie o kernel e execute todas as células. Para uma pausa controlada, um inteiro em `PASSOS_NESTA_SESSAO` limita os novos passos da sessão e salva o estado. Esses passos fazem parte do orçamento; não são um ensaio descartável.

| Opção | Alteração |
|---|---|
| `mla` | Compressão KV conjunta de dimensão 64, com cache latente na inferência |
| `mtp` | Duas cabeças lineares auxiliares para prever t+2/t+3 |
| `vocab_8k` | Tronco denso e BPE novo de 8k |
| `vocab_32k` | Tronco denso e BPE novo de 32k |

MLA/MTP foram concluídos antes da correção de memória. Os vocabulários foram concluídos com preparação por documento e limites de paralelismo. A assinatura de código é diferente entre essas versões; preserve o notebook correspondente a cada execução para consultar ou retomar seus checkpoints. Os notebooks em `fase-4-consolidada/evidencias` são registros executados, não um local de trabalho para novos treinos.

A preparação corrigida preserva as fronteiras do token especial e a ordem dos documentos. Ela evita manter uma codificação gigante do corpus inteiro em memória. O cache é reutilizado nas execuções seguintes, após conferência das assinaturas.

### Consulta depois de um treino concluído

Desative `EXECUTAR_TREINO` e os testes sintéticos quando não forem necessários. Executar novamente o notebook pode refazer análises, mas não deve acrescentar outra época ao orçamento já completo. Não altere as funções/classes para contornar uma incompatibilidade de assinatura.

A execução atual é organizada por notebooks. Uma interface CLI única por experimento e um `evaluate.py` geral não são declarados como disponíveis neste README; precisam ser incluídos e testados antes de documentar comandos desse tipo.

## Checkpoint e retomada

Os checkpoints de treino preservam modelo, otimizador, scheduler, GradScaler, RNGs e posição/ordem dos lotes, conforme o formato de cada fase. As assinaturas dos dados e da configuração protegem contra retomadas incompatíveis.

Para retomar, selecione o mesmo experimento e diretório de resultados, mantenha configuração e dados, reinicie o kernel e execute o notebook com treino habilitado. Não use asserts de posição absoluta de testes pequenos, como «o passo deve ser 20», depois de já ter avançado além desse ponto; confira a consistência entre próximo passo, tokens e scheduler.

Os arquivos terminados em `_melhor.pt` correspondem aos checkpoints selecionados por validação. O teste reservado não deve selecionar outro checkpoint nem orientar ajustes.

## Resultados de validação

Todos os modelos abaixo consumiram 27.492.352 tokens principais. Parâmetros ativos MTP são apresentados como treino/inferência; nos demais, usa-se a convenção da fase.

| Modelo | Parâmetros totais | Ativos por token | Loss | PPL | BPB ↓ | Tokens/s | Pico GPU MiB | Parede do ciclo s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Vanilla 16k | 11.414.016 | 11.414.016 | 4,5836 | 97,87 | 1,3213 | 137.800 | 717,3 | 331,26 |
| MoE: ativos aproximados | 17.700.288 | 11.415.024 | 4,4854 | 88,71 | 1,2930 | 63.402 | 767,9 | 648,87 |
| MoE: totais aproximados | 11.412.960 | 9.843.192 | 4,6850 | 108,31 | 1,3505 | 55.451 | 657,9 | 683,52 |
| RMSNorm + SwiGLU | 11.414.104 | 11.414.104 | 4,5722 | 96,76 | 1,3180 | 147.922 | 667,6 | 273,64 |
| MLA conjunta | 11.086.336 | 11.086.336 | 4,6337 | 102,89 | 1,3357 | 175.824 | 599,8 | 296,65 |
| MTP linear | 19.606.016 | 19.606.016 / 11.414.016 | 4,7249 | 112,72 | 1,3620 | 94.876 | 1.459,3 | 564,91 |
| Vocabulário 8k | 7.318.016 | 7.318.016 | 4,3165 | 74,93 | 1,3700 | 173.693 | 395,1 | 215,54 |
| Vocabulário 32k | 19.606.016 | 19.606.016 | 4,7575 | 116,46 | 1,2905 | 124.776 | 1.017,1 | 374,77 |

Loss por token e perplexidade são diretamente comparáveis apenas com o mesmo tokenizador. Entre 8k, 16k e 32k, compare **BPB**. Throughput em tokens/s também não corresponde a bytes/s iguais entre tokenizadores.

Tempo de parede é o contador do ciclo registrado por cada treino, que pode incluir validação, checkpoints e efeitos de sessão/compilação. Não é a duração integral desde o treinamento do tokenizador até as análises. Consulte o código e os logs para o escopo de cada contador. O pico GPU é memória alocada reportada pelo PyTorch, não RAM do sistema nem o tamanho isolado do cache KV.

### Benchmark do pipeline vanilla

Medianas registradas em três rodadas de 200 passos por configuração. Esta tabela é um benchmark curto separado da tabela dos treinos completos.

| Configuração acumulativa | Tokens/s | Pico GPU MiB |
|---|---:|---:|
| FP32, atenção manual | 54.722 | 990,6 |
| + FP16/GradScaler | 51.787 | 811,3 |
| + FlashAttention | 60.234 | 755,4 |
| + AdamW fused | 80.336 | 755,4 |
| + torch.compile | 133.900 | 710,3 |

O pipeline completo obteve cerca de 2,45 vezes o throughput e reduziu o pico em 28,3% em relação à configuração inicial. A precisão mista isolada não acelerou esse benchmark; os ganhos não devem ser presumidos para todas as etapas.

### Vocabulários: exposição diferente com tokens fixos

| Vocabulário | Tokens disponíveis no treino | Janelas consumidas | Janelas repetidas | Passagens equivalentes pelas janelas |
|---|---:|---:|---:|---:|
| 8k | 30.287.431 | 107.392 | 0 | 0,907717 |
| 16k | 27.492.935 | 107.392 | 0 | 0,999981 |
| 32k | 25.847.382 | 107.392 | 6.426 | 1,063645 |

O 8k usa um prefixo de uma permutação das janelas; o 32k continua com outra permutação para completar o orçamento. Não descrever os três como exatamente uma época. O número de parâmetros e a quantidade de texto por contexto também mudam. O menor BPB observado foi o do 32k, mas não se isolou o tamanho do vocabulário de todos esses fatores.

## Análise dos especialistas

O MoE usa oito especialistas por bloco e roteamento top-2. O referencial uniforme é 12,5% dos encaminhamentos por especialista, equivalente a receber 25% dos tokens no top-2.

As curvas mostram oscilações iniciais e estabilização com cargas diferentes entre especialistas. Não foi observado abandono persistente evidente depois do início, mas contagens acumuladas não descartam concentrações temporárias. As preferências por categorias textuais foram mais fortes que as associações por centro ou área.

Foram analisadas palavras funcionais, números, pontuação e citações. As categorias são heurísticas sobre tokens BPE e podem se sobrepor. A análise por centro utiliza `sigla_centro`; a análise por grandes áreas utiliza regras explícitas sobre cursos, mantendo o centro identificado. Esse agrupamento é operacional, não uma taxonomia oficial da UFCG. A amostra por área é desigual, especialmente em Direito.

Resultados detalhados, regras e limitações estão no README da fase 2 e em `analise_moe/`.

## Extensões: interpretação

- **MLA:** adaptação didática de compressão KV conjunta, mantendo posições aprendidas. Não reproduz toda a arquitetura DeepSeek-V2. O decode observado foi 291,14 tokens/s no vanilla e 255,29 na MLA. A economia calculada de payload de cache é 87,5%, mas deve ser distinguida da medição dos tensores, da latência e da memória GPU total. Preserve `cache_bytes.csv` e `cache_latencia.csv` para comprovar os diagnósticos medidos; eles não vieram nos anexos usados para montar a consolidação.
- **MTP:** cabeças lineares auxiliares, não blocos Transformer próprios por horizonte. O objetivo é a média das três cross-entropies; a avaliação usa t+1. Cada horizonte auxiliar adicionou 27.492.352 rótulos válidos. O custo de supervisão e computação não é igual ao do vanilla. Não houve melhoria de validação nesta configuração.
- **Vocabulários:** o menor BPB observado foi 1,2905 com 32k, cerca de 2,33% abaixo do 16k. Há mais parâmetros e exposição distinta ao texto. Uma semente não demonstra superioridade geral.

## Amostras de geração

Os três prompts fixos da disciplina são:

- `Nos últimos anos,`
- `Este trabalho tem como objetivo`
- `No contexto brasileiro,`

Foram produzidas continuações gulosas e por amostragem. Preserve as saídas completas e o protocolo de cada fase. As gerações ainda apresentam repetição, mistura de assuntos e inconsistências; a melhora de uma métrica não demonstra factualidade, validade de referências bibliográficas ou capacidade de seguir instruções.

## Avaliação no teste reservado

O conjunto de teste ainda não foi disponibilizado. Quando ele for liberado:

1. Utilize os checkpoints já registrados e escolhidos por validação, preservando seus hashes.
2. Carregue o tokenizador correspondente: referência 16k nas arquiteturas e BPE específico em 8k/32k.
3. Calcule NLL e BPB no mesmo texto de teste e registre o número de bytes UTF-8.
4. Salve logs, configuração, hash do teste e hash do checkpoint avaliado.
5. Acrescente a coluna BPB de teste às tabelas, sem retreinar, ajustar hiperparâmetros ou selecionar checkpoints pelo teste.

O script geral `evaluate.py` ainda precisa ser disponibilizado e validado; não há um comando de teste fictício neste README. Não use outra divisão como substituta silenciosa do teste do professor.

A definição utilizada é `BPB = NLL_em_nats / (ln(2) × bytes_UTF8_do_texto)`. Preserve o protocolo de contexto e cobertura de alvos; uma avaliação com contexto diferente não é diretamente a mesma medição.

## Logs, integridade e versionamento

Os números devem ser sustentados pelos artefatos originais, não somente por uma tabela digitada neste README. Preserve e versione, conforme cada fase:

- `resumo.json`, configurações e assinaturas de execução;
- CSVs de treino, validação, desempenho e benchmark;
- CSVs e manifestos da análise MoE e dos diagnósticos de cache;
- amostras geradas e gráficos;
- hashes dos checkpoints, dados, tokenizadores e notebooks.

As nomenclaturas variam entre fases: por exemplo, `performance.csv`, `validacao.csv` e arquivos específicos do benchmark/análise. Confirme os nomes reais antes de organizar o repositório. Os resumos da fase 4 incluem `sha256_checkpoints`, `especificacao` e `validacao_melhor`; as fases anteriores possuem seus próprios formatos.

Versione também os tokenizadores usados. Dados, caches e pesos podem exigir armazenamento externo ou Git LFS, conforme o tamanho e as regras da entrega. Se ficarem fora do Git, documente sua localização, como obtê-los e os hashes esperados. Um caminho local do autor não é um link de reprodução acessível ao avaliador.

Os notebooks e arquivos em `fase-4-consolidada` foram extraídos das execuções enviadas. O manifesto dessa pasta verifica a integridade do pacote; não comprova que os checkpoints binários foram enviados nem que os logs já foram commitados no repositório.

## Problemas conhecidos

### Kernel encerra durante a preparação dos vocabulários

Foi confirmado esgotamento de RAM/swap no WSL na tokenização integral do corpus. Use a versão corrigida que imprime:

```text
Tokenizando por documentos, com memoria limitada: train.txt
```

Ela preserva os separadores especiais e reduz o consumo da preparação. Aumentar swap pode evitar encerramentos, mas pode tornar o processamento muito lento. Para diagnosticar no terminal WSL:

```bash
free -h
vmstat 2 5
sudo dmesg -T | tail -n 80
```

A linha `Out of memory: Killed process ... (python)` confirma encerramento por falta de RAM. O aviso do ipykernel sobre TCP sem criptografia, isoladamente, não explica a queda.

### VS Code perde o kernel

Salve o notebook, recarregue a janela e selecione novamente o interpretador `/home/lucas/ambientes/llm/bin/python` e o kernel correspondente. Não troque para o Python Windows para executar os treinos reportados no WSL.

### Incompatibilidade de checkpoint

Confira experimento, dados, tokenizador, configuração e versão do código. Não remova as validações de assinatura. Utilize a cópia de código da execução ou crie uma repetição independente em saída separada.

## Checklist de entrega

- [ ] Conferir que todos os CSVs originais e resumos estão versionados no repositório.
- [ ] Preservar configurações, tokenizadores, checkpoints e hashes, com acesso documentado para o avaliador.
- [ ] Incluir os dois CSVs brutos de cache MLA na consolidação.
- [ ] Conferir dependências e registrar o ambiente efetivamente utilizado.
- [ ] Disponibilizar e testar uma execução por comando para cada experimento, conforme a exigência de reprodutibilidade.
- [ ] Disponibilizar e validar o avaliador para o teste reservado.
- [ ] Finalizar artigo SBC, com até oito páginas, e apresentação/oral.
- [ ] Preencher BPB no teste quando o professor disponibilizar os dados.

Os itens acima não são declarados concluídos apenas porque os treinos terminaram. Este README organiza as execuções e explicita as pendências restantes.

## Limitações

As conclusões se limitam a uma escala reduzida, uma semente por configuração e um corpus acadêmico específico. Comparações temporais podem ser afetadas por compilação, aquecimento, instrumentação e retomadas. Os estudos opcionais variam capacidade e/ou supervisão; custos iguais de tokens não significam FLOPs, bytes ou tempo iguais. A modificação RMSNorm + SwiGLU foi conjunta. As versões de MLA e MTP são simplificações explicitadas. Não foram avaliadas generalização no teste reservado nem confiabilidade factual.

## Referências

- Sebastian Raschka. [Build a Large Language Model (From Scratch) — código e materiais](https://github.com/rasbt/LLMs-from-scratch).
- Fedus et al. [Switch Transformers](https://arxiv.org/abs/2101.03961).
- [Qwen3 Technical Report](https://arxiv.org/abs/2505.09388).
- DeepSeek-AI. [DeepSeek-V2](https://arxiv.org/abs/2405.04434).
- Gloeckle et al. [Better & Faster Large Language Models via Multi-token Prediction](https://arxiv.org/abs/2404.19737).
- Zhang e Sennrich. [Root Mean Square Layer Normalization](https://arxiv.org/abs/1910.07467).
- Shazeer. [GLU Variants Improve Transformer](https://arxiv.org/abs/2002.05202).
- Enunciado da Atividade 1 da disciplina: protocolo, orçamento, métricas e requisitos de entrega.

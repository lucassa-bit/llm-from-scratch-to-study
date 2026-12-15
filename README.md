# LLM do zero — estudo de arquiteturas e otimizações

Implementação e avaliação de um GPT reduzido treinado do zero sobre um corpus acadêmico da UFCG, desenvolvido para a atividade de LLMs da pós-graduação em Computação da UFCG.

O projeto compara um modelo vanilla, duas configurações Mixture of Experts (MoE), uma variante com RMSNorm + SwiGLU e quatro extensões opcionais: MLA, MTP e vocabulários BPE de 8k e 32k. A configuração base tem quatro blocos, dimensão 256 e contexto de 256 tokens. Não utiliza pesos pré-treinados e não corresponde ao GPT-2 de 124 milhões de parâmetros.

**Situação da série:** os oito treinos foram concluídos, com **27.492.352 tokens principais por modelo**. O benchmark das quatro otimizações foi realizado na fase 1. O avaliador independente também foi conferido nos oito checkpoints em CUDA, com todas as referências aprovadas. Os resultados abaixo são de validação; o teste reservado ainda não foi avaliado.

## Acesso rápido

- [Organização do projeto](#organização-do-projeto)
- [Dados e checkpoints](#dados-tokenizadores-e-checkpoints)
- [Protocolo experimental](#protocolo-experimental)
- [Resultados de qualidade](#resultados-de-qualidade)
- [Resultados de eficiência](#resultados-de-eficiência)
- [Avaliação pelo terminal](#avaliação-pelo-terminal)
- [Treino pelo terminal](#treino-pelo-terminal)
- [Como consultar os notebooks e retomar](#como-consultar-executar-e-retomar)
- [Situação da entrega](#limitações-e-situação-da-entrega)

## Objetivos e principais conclusões

| Questão | Resultado observado nesta série |
|---|---|
| As quatro otimizações melhoram a execução do vanilla? | O pipeline completo alcançou **2,32×** o throughput do baseline do benchmark, com **25,1% menos pico de memória alocada**. |
| MoE melhora a qualidade com ativos ou totais próximos ao vanilla? | O MoE com ativos aproximados melhorou o BPB, com mais parâmetros totais e menor throughput. O MoE com totais aproximados apresentou pior BPB. |
| RMSNorm + SwiGLU melhora o resultado com parâmetros próximos? | Houve pequena redução de BPB, de **1,321309 para 1,318003**, sem ganho de throughput. |
| MLA economiza cache e acelera o decode? | O cache persistente diminuiu **87,5%**, mas o decode mediano ficou aproximadamente **5,92% mais lento** no teste realizado. |
| MTP melhora a previsão principal? | A adaptação com duas cabeças auxiliares apresentou pior BPB e maior custo de treino. |
| Alterar o vocabulário melhora a relação entre qualidade e custo? | BPE 8k reduziu parâmetros e memória, com pior BPB. BPE 32k apresentou o menor BPB observado, com maior capacidade e exposição distinta ao corpus. |

Esses achados descrevem uma semente, um corpus e uma configuração pequena. Não demonstram superioridade geral das arquiteturas. O orçamento de tokens principais é igual, mas FLOPs, supervisão auxiliar, parâmetros e exposição a bytes não são iguais em todos os experimentos.

## Organização do projeto

| Caminho                                                                                             | Conteúdo                                                                    |
| --------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| [`fase-1/`](fase-1/README.md)                                                                       | GPT vanilla, benchmark cumulativo das otimizações e referência congelada    |
| [`fase-2/`](fase-2/README.md)                                                                       | Dois MoEs e análises de utilização e roteamento dos especialistas           |
| [`fase-3/`](fase-3/README.md)                                                                       | Comparação conjunta RMSNorm + SwiGLU com o vanilla                          |
| [`fase-4-opcionais/`](fase-4-opcionais/README.md)                                                   | MLA, MTP, BPE 8k e BPE 32k                                                  |
| `data/`                                                                                             | Tokenizador de referência, textos, Parquets e caches usados pelos notebooks |
| [`evaluate.py`](evaluate.py)                                                                        | Entrada de avaliação por comando para os oito modelos                       |
| [`llm_eval/`](llm_eval/)                                                                            | Arquiteturas e implementação do avaliador, sem executar notebooks           |
| [`train.py`](train.py)                                                                              | Entrada de treino por comando, um experimento por execução                  |
| [`llm_train/`](llm_train/)                                                                          | Funções de treino extraídas dos notebooks e regras de saída/retomada        |
| [`requirements.txt`](requirements.txt)                                                              | Dependências da série, com PyTorch 2.14.1 do índice CUDA 13.0               |
| [`tests/test_evaluate.py`](tests/test_evaluate.py)                                                  | Testes do avaliador com modelos pequenos e dados temporários                |
| [`tests/test_train.py`](tests/test_train.py)                                                        | Fidelidade aos notebooks e treinos em miniatura do `train.py`               |
| [`tests/README.md`](tests/README.md)                                                  | Verificações realizadas e limites da validação local                        |
| [`avaliacoes/val_20261215T080824_084156Z/`](avaliacoes/val_20261215T080824_084156Z/resultados.json) | Conferência completa dos oito modelos em CUDA, com JSON e CSV versionáveis  |

Cada fase possui um README com o mesmo conjunto de tópicos: objetivos e conclusões, arquivos, dados, arquitetura, protocolo, ambiente, execução, qualidade, eficiência, análises específicas, gerações, integridade, limitações e referências.

| Fase | Notebook | Pasta dos resultados oficiais |
|---|---|---|
| 1 | [`gpt_vanilla_fase1.ipynb`](fase-1/gpt_vanilla_fase1.ipynb) | `fase-1/resultados_fase1_wsl_flash/` |
| 2 | [`gpt_moe_fase2.ipynb`](fase-2/gpt_moe_fase2.ipynb) | `fase-2/resultados_treino_2_ativos/` e `resultados_treino_3_totais/` |
| 3 | [`gpt_rmsnorm_swiglu_fase3.ipynb`](fase-3/gpt_rmsnorm_swiglu_fase3.ipynb) | `fase-3/resultados_treino_4_rmsnorm_swiglu/` |
| 4 | [`gpt_mla_fase4.ipynb`](fase-4-opcionais/gpt_mla_fase4.ipynb) | `fase-4-opcionais/resultados_mla/` |
| 4 | [`gpt_mtp_fase4.ipynb`](fase-4-opcionais/gpt_mtp_fase4.ipynb) | `fase-4-opcionais/resultados_mtp/` |
| 4 | [`gpt_vocab_8k_fase4.ipynb`](fase-4-opcionais/gpt_vocab_8k_fase4.ipynb) | `fase-4-opcionais/resultados_vocab_8k/` |
| 4 | [`gpt_vocab_32k_fase4.ipynb`](fase-4-opcionais/gpt_vocab_32k_fase4.ipynb) | `fase-4-opcionais/resultados_vocab_32k/` |

Os notebooks organizam as definições e a execução em **Funções → Classes → Implementação**, com explicações em Markdown antes dos blocos de código.

## Dados, tokenizadores e checkpoints

O corpus contém **20.722 documentos de treino** e **1.152 de validação**, distribuídos por 11 centros. O BPE de referência possui 16.000 entradas e produz 27.492.935 tokens no treino e 1.578.446 na validação.

- `data/train.txt` e `data/val.txt`: textos completos, preservando bytes, ordem e separadores da série.
- `data/tokenizer.json`: BPE 16k usado no vanilla, nos MoEs, em RMSNorm + SwiGLU, MLA e MTP.
- `data/train.parquet` e `data/val.parquet`: documentos e metadados necessários às análises da fase 2.
- `data/tokens_cache_fase1.pt`: cache intermediário, reutilizado somente quando compatível com os dados e o tokenizador.
- `fase-4-opcionais/dados_preparados/vocab_8k/` e `vocab_32k/`: tokenizadores, metadados e caches específicos dos novos vocabulários.

Os BPEs 8k e 32k foram treinados exclusivamente no conjunto de treino. Cada checkpoint precisa ser associado ao seu próprio tokenizador; o BPE 16k não é compatível com os pesos 8k ou 32k.

Os dados de treino também são disponibilizados no [Hugging Face](https://huggingface.co/datasets/lucassa-bit/train-llm-from-scratch). Para reproduzir esta série, preserve a preparação e as assinaturas registradas nos experimentos; baixar o dataset isoladamente não garante textos com bytes e separadores idênticos.

### Checkpoints e arquivos de dados

Os checkpoints e arquivos complementares são distribuídos no [Google Drive](https://drive.google.com/drive/folders/1reauX7LgtiufapgeYf9qsxkKj0AQcMZj).

A estrutura de pastas corresponde à do repositório. Após baixar, copie os arquivos para os caminhos correspondentes, a partir da raiz do projeto. Confira se os pesos são os desta série: o conteúdo atual da pasta remota não foi verificado diretamente na preparação deste README.

Os hashes SHA-256 esperados estão em `sha256_checkpoints`, nos arquivos `resumo.json` de cada experimento, e nas tabelas de integridade dos READMEs das fases. Arquivos `.pt`, `.pth`, `.zip` e os dados abrangidos pelo `.gitignore` são distribuídos separadamente do Git. Arquivos de ambiente com credenciais, como `.env`, devem permanecer privados.

## Protocolo experimental

| Item | Configuração comum |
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
| Validação | Inicial e aproximadamente a cada 10% do orçamento |
| Checkpoints periódicos | A cada 500 passos |

Cada modelo foi inicializado do zero. O vanilla fornece a referência experimental, o plano e a ordem das janelas para as variantes; seus pesos treinados não são transferidos para inicializá-las.

Os melhores checkpoints são selecionados pela loss de validação da previsão principal. Os passos e tokens contabilizam lotes consumidos, inclusive quando o GradScaler ignora uma atualização. Esses eventos estão registrados nos resumos e discutidos nos READMEs de cada fase.

No vocabulário de referência, o orçamento corresponde a uma época planejada com janelas de contexto sem sobreposição e lotes completos. Com tokenizadores diferentes, o mesmo orçamento não corresponde à mesma passagem pelo texto: o BPE 8k consumiu **90,77%** das janelas disponíveis; o BPE 32k consumiu **106,36%**, com **6.426 janelas repetidas** para completar os tokens planejados.

## Ambiente e otimizações

| Componente | Ambiente registrado na série |
|---|---|
| Sistema | Ubuntu 24.04 via WSL2 no Windows |
| Python | 3.12.3 |
| PyTorch | 2.14.1+cu130 |
| CUDA do PyTorch | 13.0 |
| GPU | NVIDIA GeForce RTX 5060, 8 GB |
| Kernel Jupyter | LLM - WSL CUDA |

O pipeline utiliza **FP16 com GradScaler**, **FlashAttention via SDPA**, **AdamW fused** e `torch.compile`. Na fase 1, o profiler observou operadores FlashAttention no forward e no backward, incluindo a etapa compilada do benchmark. As variantes incluem verificações de componentes e do pipeline antes do treino.

As versões acima descrevem o ambiente da execução registrada. A instalação detalhada está no [README da fase 1](fase-1/README.md); a fase 2 também utiliza `pyarrow` para os metadados. As dependências auxiliares não estão integralmente fixadas em um ambiente reproduzível neste pacote.

### Benchmark das quatro otimizações

O benchmark cumulativo do vanilla mediu 200 passos por etapa, com aquecimento configurado de 10 passos e três repetições em ordem alternada. A sondagem com profiler ficou fora da região medida. Foi utilizado o mesmo lote residente na GPU; tokenização e leitura de arquivos ficaram fora da medição.

| Configuração cumulativa | Tokens/s medianos | Pico alocado MiB |
|---|---:|---:|
| FP32, atenção manual | 64.543 | 864,63 |
| + FP16 com GradScaler | 54.776 | 748,88 |
| + FlashAttention via SDPA | 62.269 | 692,82 |
| + AdamW fused | 83.949 | 692,85 |
| + torch.compile | 149.973 | 647,85 |

O resultado completo foi **2,32×** o throughput inicial, com redução de **25,1%** no pico alocado. FP16 isoladamente reduziu a memória, mas foi mais lento neste benchmark. As 15 medições terminaram com `status=ok`; as nove medições com SDPA registraram FlashAttention.

Os registros estão em [`benchmark.csv`](fase-1/benchmark_fase1_wsl_flash/benchmark.csv) e [`ambiente_benchmark.json`](fase-1/benchmark_fase1_wsl_flash/ambiente_benchmark.json). A ablação foi realizada na fase 1; os números de eficiência das variantes vêm dos treinos completos.

## Resultados de qualidade

Métricas dos melhores checkpoints na validação. **Menor BPB é melhor.**

| Modelo | Parâmetros totais | Ativos por token na inferência principal | Loss/token | PPL | BPB |
|---|---:|---:|---:|---:|---:|
| Vanilla 16k | 11.414.016 | 11.414.016 | 4,583627 | 97,8687 | 1,321309 |
| MoE-A — ativos aproximados | 17.700.288 | 11.415.024 | 4,483899 | 88,5794 | 1,292560 |
| MoE-T — totais aproximados | 11.412.960 | 9.843.192 | 4,685620 | 108,3775 | 1,350710 |
| RMSNorm + SwiGLU | 11.414.104 | 11.414.104 | 4,572158 | 96,7527 | 1,318003 |
| MLA | 11.086.336 | 11.086.336 | 4,633679 | 102,8919 | 1,335737 |
| MTP | 19.606.016 | 11.414.016 | 4,724912 | 112,7206 | 1,362036 |
| BPE 8k | 7.318.016 | 7.318.016 | 4,316520 | 74,9274 | 1,369982 |
| BPE 32k | 19.606.016 | 19.606.016 | 4,757537 | 116,4587 | 1,290524 |

Loss por token e perplexidade são comparáveis somente entre modelos com o mesmo tokenizador. Para comparar 8k, 16k e 32k, utilize **BPB**, calculado sobre o mesmo texto de validação, com **7.899.671 bytes UTF-8**. A menor perplexidade do BPE 8k não representa, por si só, melhor qualidade que os demais vocabulários.

A contagem de ativos dos MoEs inclui parâmetros compartilhados, roteadores e especialistas selecionados. No MTP, as cabeças auxiliares são usadas no treino e não participam da inferência principal. Esses valores não igualam FLOPs ou latência entre arquiteturas.

Entre os quatro treinos obrigatórios, o MoE-A obteve o menor BPB. Entre todas as configurações, o BPE 32k obteve o menor valor observado. As diferenças de capacidade, supervisão e exposição impedem interpretar essa tabela como uma comparação de arquiteturas com custo idêntico.

### Curvas e comparações

Na fase 2, a comparação usa o mesmo tokenizador, partição de validação e orçamento para o vanilla e os dois MoEs.

![Curvas de treino e validação do vanilla e dos dois MoEs](fase-2/analise_moe/curvas_comparativas.png)

**Leitura:** o eixo horizontal mede tokens processados. A loss de treino é a média acumulada de linguagem, sem a parcela auxiliar do balanceamento MoE.

Na fase 3, a alteração conjunta RMSNorm + SwiGLU foi comparada ao mesmo vanilla, com total de parâmetros próximo.

![Curvas do vanilla e da variante RMSNorm mais SwiGLU](fase-3/resultados_treino_4_rmsnorm_swiglu/curvas_comparativas.png)

**Leitura:** a diferença final de BPB foi pequena, aproximadamente 0,25%, e não foi avaliada em múltiplas sementes.

Para os opcionais, a figura abaixo usa BPB para permitir a comparação entre tokenizadores.

![BPB dos opcionais e do vanilla](fase-4-opcionais/figuras/comparacao_bpb.png)

**Leitura:** o menor BPB do BPE 32k foi acompanhado de mais parâmetros e exposição distinta ao treino. Consulte o protocolo e as limitações antes de atribuir a diferença apenas ao vocabulário.

## Resultados de eficiência

| Modelo | Tokens/s de treino | Pico GPU alocado MiB | Tempo do ciclo s |
|---|---:|---:|---:|
| Vanilla 16k | 158.296 | 605,25 | 311,93 |
| MoE-A | 58.430 | 705,75 | 753,90 |
| MoE-T | 58.265 | 594,42 | 632,54 |
| RMSNorm + SwiGLU | 155.263 | 604,27 | 364,05 |
| MLA | 151.933 | 599,83 | 338,27 |
| MTP | 92.705 | 1.154,79 | 506,59 |
| BPE 8k | 201.695 | 394,77 | 221,26 |
| BPE 32k | 123.014 | 1.016,27 | 421,74 |

Throughput é o número de tokens principais dividido pelo tempo de treino registrado. Tokens/s não equivale a bytes/s iguais entre vocabulários. O tempo do ciclo inclui validação, persistência e efeitos da sessão, mas exclui a preparação completa dos dados e as análises posteriores; o custo da última gravação não fica integralmente coberto pelo contador.

O pico é memória GPU **alocada** pelo PyTorch, não memória reservada, RAM do sistema ou tamanho do checkpoint. Compilação, instrumentação, aquecimento e retomadas limitam comparações temporais. Os MoEs registram roteamento durante o treino; MTP acrescenta supervisão e cabeças auxiliares.

Não compare diretamente esses números com as etapas do benchmark curto como se tivessem o mesmo escopo.

## Análises específicas

### MoE: utilização e roteamento

Os dois modelos usam oito especialistas por bloco e roteamento top-2. O MoE-A aproxima ativos por token; o MoE-T aproxima parâmetros totais. O objetivo inclui loss de linguagem e balanceamento com peso 0,01; as métricas de validação excluem a parcela auxiliar.

A análise comum usa **352 janelas**, **90.112 tokens de entrada**, **11 centros** e **282 documentos distintos**. As associações foram mais fortes por categorias textuais do que por centro ou grande área. As categorias são heurísticas e os agrupamentos de áreas são operacionais; não demonstram especialização temática ampla. Gráficos de utilização, categorias, centros, áreas e suporte estão no [README da fase 2](fase-2/README.md).

### RMSNorm + SwiGLU: alteração conjunta

Foram substituídas as normalizações e os FFNs do vanilla. A dimensão interna 683 aproxima o total de parâmetros: **11.414.104**, contra **11.414.016** do vanilla. A pequena melhora de validação não pode ser atribuída individualmente a RMSNorm ou SwiGLU, pois não houve ablação separada. Detalhes no [README da fase 3](fase-3/README.md).

### MLA: cache persistente e decode

A adaptação comprime K/V em dimensão latente 64 e mantém posições aprendidas. Não reproduz toda a arquitetura DeepSeek-V2.

Com quatro blocos, lote 1, FP16 e cache de 256 tokens, o tamanho persistente passou de **1.048.576 bytes para 131.072 bytes**, redução de **87,5%**. Isso não equivale a reduzir toda a VRAM nessa proporção.

O decode mediano foi **303,12 tokens/s** no vanilla e **285,16 tokens/s** na MLA. Foram usados prefill de 32 tokens e 64 passos incrementais sobre tokens fixos, uma rodada de aquecimento e três repetições medidas.

![Cache persistente e decode da MLA](fase-4-opcionais/figuras/cache_mla.png)

**Leitura:** a economia de cache não produziu aceleração nesta medição; as hastes representam mínimo e máximo observados, não intervalos de confiança. O teste não mede geração livre ponta a ponta.

### MTP e vocabulários

O MTP acrescenta duas cabeças lineares para t+2 e t+3 e treina pela média das losses de t+1, t+2 e t+3. Cada horizonte auxiliar recebeu 27.492.352 rótulos válidos. Avaliação e geração usam somente t+1; o orçamento principal igual não implica supervisão igual.

Os BPEs alteram embeddings e cabeça de saída, além da relação entre tokens e texto. O 8k apresentou menor custo e pior BPB; o 32k apresentou melhor BPB, mais parâmetros e repetição parcial de janelas para completar o orçamento. Os detalhes e as curvas individuais estão no [README da fase 4](fase-4-opcionais/README.md).

## Amostras de geração

As comparações utilizam os prompts fixos:

- `Nos últimos anos,`
- `Este trabalho tem como objetivo`
- `No contexto brasileiro,`

Os arquivos oficiais estão nas pastas de resultados e análises de cada fase. As fases 2 e 3 incluem comparações com o vanilla; a fase 4 registra seis continuações por experimento, combinando três prompts e dois modos.

Os protocolos detalhados estão nos READMEs das fases e nos JSONs. As comparações documentadas das fases 2 a 4 usam 60 novos tokens, geração gulosa e amostragem com temperatura 0,9, top-k 20 e top-p 0,9.

As saídas reproduzem padrões acadêmicos, com repetição e problemas de continuidade. As métricas não demonstram factualidade, validade de referências ou capacidade de seguir instruções.

## Avaliação pelo terminal

O avaliador carrega os pesos existentes, reconstrói a arquitetura e calcula **loss, perplexidade e BPB**, sem treinar e sem executar células dos notebooks. Funciona independentemente dos arquivos `.ipynb`; mantenha `evaluate.py` e `llm_eval/` juntos na raiz do projeto.

### Preparação

Use o ambiente PyTorch/CUDA da fase 1. Em um ambiente novo, as dependências da série estão em `requirements.txt`:

```bash
python -m pip install -r requirements.txt
python evaluate.py --help
```

`requirements.txt` fixa `torch==2.14.1` do índice CUDA 13.0, como no ambiente registrado. Para outra versão de CUDA, instale antes o PyTorch adequado e depois as demais dependências. O avaliador também funciona em CPU com FP32, com possível diferença numérica em relação à referência CUDA/FP16. Ele não utiliza `torch.compile` nem depende de AdamW para avaliar.

Restaure os checkpoints, seus `resumo.json`, `data/val.txt` e os tokenizadores. Não é necessário carregar `train.txt`, Parquets ou caches de treino para calcular as métricas. Nos opcionais, o tokenizador embutido no checkpoint é utilizado se o arquivo externo não existir; sua assinatura também é conferida.

### Conferir os oito modelos na validação

No ambiente CUDA da série, execute:

```bash
python evaluate.py --all --split val --device cuda --check-reference
```

Os oito melhores checkpoints são avaliados **sequencialmente**, com liberação do modelo entre avaliações. O script não inicia treino. São verificadas as assinaturas dos checkpoints, tokenizadores e do texto completo de validação. `--check-reference` compara o BPB recalculado com `validacao_melhor` do resumo, usando tolerância absoluta padrão de **0,0001 BPB**. Diferenças fora da tolerância são registradas e fazem o comando retornar erro; não alteram nem substituem o resultado congelado.

**Conferência CUDA concluída em 15/12/2026:** oito melhores checkpoints avaliados, nenhum erro e todas as referências aprovadas. A maior diferença absoluta foi **0,000001114 BPB**, abaixo da tolerância de **0,0001 BPB**.

| Modelo | BPB congelado | BPB reavaliado | Diferença absoluta | Conferência |
|---|---:|---:|---:|---|
| Vanilla 16k | 1,321308591 | 1,321308591 | 0,000000000 | Aprovada |
| MoE-A | 1,292560291 | 1,292561405 | 0,000001114 | Aprovada |
| MoE-T | 1,350709846 | 1,350710942 | 0,000001096 | Aprovada |
| RMSNorm + SwiGLU | 1,318002534 | 1,318002534 | 0,000000000 | Aprovada |
| MLA | 1,335737018 | 1,335736705 | 0,000000312 | Aprovada |
| MTP | 1,362036444 | 1,362036140 | 0,000000304 | Aprovada |
| BPE 8k | 1,369981764 | 1,369982060 | 0,000000296 | Aprovada |
| BPE 32k | 1,290523671 | 1,290523468 | 0,000000202 | Aprovada |

Evidências: [resultados completos em JSON](avaliacoes/val_20261215T080824_084156Z/resultados.json) e [tabela em CSV](avaliacoes/val_20261215T080824_084156Z/resultados.csv). O ambiente registrado usa CUDA, FP16, FlashAttention, PyTorch `2.14.1+cu130` e tokenizers `0.23.3`. Detalhes em [tests/README.md](tests/README.md). As tabelas principais preservam as métricas congeladas dos resumos; esta tabela documenta a reavaliação independente.

### Avaliar apenas um modelo

```bash
python evaluate.py --model vanilla --split val --device cuda
python evaluate.py --model moe-ativos --split val --device cuda
python evaluate.py --model vocab-32k --split val --device cuda
```

| Valor de `--model` | Experimento |
|---|---|
| `vanilla` | GPT vanilla 16k |
| `moe-ativos` | MoE-A, ativos aproximados |
| `moe-totais` | MoE-T, totais aproximados |
| `rmsnorm-swiglu` | RMSNorm + SwiGLU |
| `mla` | Compressão latente K/V |
| `mtp` | Previsão principal do modelo com cabeças auxiliares |
| `vocab-8k` | GPT com BPE 8k |
| `vocab-32k` | GPT com BPE 32k |

Esses nomes apontam para os melhores checkpoints nos caminhos da tabela de organização. Para avaliar outro arquivo diretamente:

```bash
python evaluate.py --checkpoint fase-1/resultados_fase1_wsl_flash/gpt_corpus_melhor.pt --split val
```

O caminho relativo de `--checkpoint` é resolvido a partir de `--root`. A raiz padrão é a pasta de `evaluate.py`. Use `--root /caminho/do/projeto` para trabalhar com outra localização.

### Saídas e conferência

Cada execução cria uma pasta nova em `avaliacoes/val_DATA_UTC/` ou `avaliacoes/test_DATA_UTC/`, contendo:

- `resultados.json`: métricas, configuração, caminhos, hashes, versões, precisão, backend e eventuais erros;
- `resultados.csv`: tabela resumida para comparação e inclusão no relatório.

O script registra `tokens_avaliados`, NLL em nats, bytes UTF-8, loss, perplexidade e BPB. Quando aplicável, também registra a referência de validação, o delta de BPB e o resultado da conferência. As saídas não sobrescrevem os resumos, pesos ou logs das fases.

Para escolher a pasta:

```bash
python evaluate.py --model vanilla --split val --output-dir avaliacoes/conferencia_vanilla
```

A pasta precisa estar vazia ou ainda não existir. Em `--all`, um modelo ausente ou incompatível é registrado como erro, os demais são tentados e o processo termina com código 1. Código 0 indica avaliação concluída sem erros e, quando solicitada, conferência de referência aprovada.

### Precisão, backend e memória

O padrão automático usa CUDA/FP16/FlashAttention quando há CUDA; em CPU, utiliza FP32 e backend matemático. O backend Flash é exigido quando selecionado: não há fallback silencioso. Falhas de compatibilidade ficam no relatório.

```bash
python evaluate.py --model vanilla --device cpu --precision fp32 --backend math
python evaluate.py --model vanilla --device cuda --precision fp32 --backend math
python evaluate.py --model vanilla --device cuda --batch-size 4
```

O lote padrão vem do checkpoint, normalmente 8. Reduzi-lo pode ajudar em caso de falta de memória e pode introduzir pequenas diferenças numéricas. Não altere tolerâncias apenas para ocultar divergências; confira dados, tokenizador, precisão e backend.

A tokenização automática divide o texto somente nas fronteiras especiais reconhecidas pelo BPE da série, preservando separadores e quebras de linha. Para um tokenizador sem essas condições, usa a leitura integral. `--tokenization full` força a leitura integral; `--tokenization documents` exige as condições seguras e limita a memória intermediária por documento.

### Regras das métricas

A avaliação usa janelas sem sobreposição, contexto do checkpoint e padding com alvo `-100` na cauda. Todos os alvos após o primeiro token são cobertos exatamente uma vez. A NLL é agregada por número de alvos válidos, respeitando a redução utilizada por cada formato dos notebooks.

No MoE, o balanceamento não entra na loss reportada. No MTP, avalia-se somente t+1. O BPB usa a NLL total dividida por `bytes_utf8 * ln(2)`. Entre tokenizadores diferentes, compare BPB, não perplexidade.

Os pesos são carregados com `weights_only=True`, após a conferência do SHA-256 com o resumo adjacente. `--summary` permite indicar outro resumo e `--expected-sha256` informa um hash esperado quando não houver entrada no resumo. A ausência de um hash esperado impede o carregamento. `--tokenizer` permite apontar outro arquivo, mantendo a exigência da assinatura compatível.

### Teste reservado

Depois da liberação do conjunto de teste, restaure `data/test.txt` e execute:

```bash
python evaluate.py --all --split test --device cuda
```

Também é possível apontar o arquivo liberado com `--data /caminho/test.txt`. O script registra seu hash e usa os checkpoints congelados. Não verifica esse texto contra o hash de validação e não utiliza o teste para selecionar ou treinar modelos. `--check-reference` é exclusivo da validação.

### Testes do avaliador e do treino

```bash
python -m unittest discover -s tests -v
```

Os testes utilizam modelos pequenos e dados temporários; não requerem pesos oficiais nem GPU. Quando os checkpoints oficiais e o corpus estão presentes, alguns testes também os leem, sem alterá-los. A avaliação completa dos checkpoints congelados é uma verificação separada, feita pelo comando de conferência da validação.

## Treino pelo terminal

`train.py` reproduz **um experimento por comando**, seguindo o fluxo do notebook correspondente. Não executa os notebooks: as funções de treino foram extraídas para `llm_train/`, e as arquiteturas vêm de `llm_eval/models.py`. [`tests/test_train.py`](tests/test_train.py) compara essas definições, por AST, com as dos notebooks congelados. As únicas diferenças aceitas estão listadas no teste: variáveis globais das células recebidas por parâmetro, pastas de saída configuráveis e tabelas impressas em vez de `display`.

```bash
python train.py --experiment vanilla
python train.py --experiment moe-ativos
python train.py --experiment moe-totais
python train.py --experiment rmsnorm-swiglu
python train.py --experiment mla
python train.py --experiment mtp
python train.py --experiment vocab-8k
python train.py --experiment vocab-32k
```

O treino exige **CUDA com FlashAttention**, como na série (Ubuntu/WSL2, PyTorch `2.14.1+cu130`, FP16 com GradScaler, AdamW fused e `torch.compile`). Sem esses requisitos, o comando termina sem treinar. Uma execução em CPU ou com outro backend de atenção não reproduz o treino oficial.

Os valores do protocolo são os dos notebooks e resumos. Cada modelo começa do zero; o vanilla de referência fornece o plano, a ordem das janelas e o scheduler das variantes, nunca os pesos. Benchmarks, verificações sintéticas e análises de roteamento não fazem parte do comando; nos notebooks, elas restauravam a aleatoriedade e não alteravam o treino.

### Arquivos necessários

| Experimento | Notebook de origem | Arquivos lidos, a partir da raiz |
|---|---|---|
| `vanilla` | `fase-1/gpt_vanilla_fase1.ipynb` | `data/tokenizer.json`, `data/train.txt`, `data/val.txt` |
| `moe-ativos`, `moe-totais` | `fase-2/gpt_moe_fase2.ipynb` | Dados acima; `resumo.json` e `gpt_corpus.pt` de `fase-1/resultados_fase1_wsl_flash/` |
| `rmsnorm-swiglu` | `fase-3/gpt_rmsnorm_swiglu_fase3.ipynb` | Dados acima; `resumo.json`, `gpt_corpus.pt`, `gpt_corpus_melhor.pt`, `performance.csv` e `validacao.csv` do vanilla |
| `mla`, `mtp` | `fase-4-opcionais/gpt_{mla,mtp}_fase4.ipynb` | Dados acima; `resumo.json`, `gpt_corpus.pt` e `gpt_corpus_melhor.pt` do vanilla |
| `vocab-8k`, `vocab-32k` | `fase-4-opcionais/gpt_vocab_{8k,32k}_fase4.ipynb` | Os mesmos de `mla`; tokenizador em `fase-4-opcionais/dados_preparados/vocab_{8k,32k}/` |

Os hashes do vanilla, dos textos e do tokenizador são conferidos antes do treino. `data/tokens_cache_fase1.pt` é reutilizado quando a chave confere e, caso contrário, recriado a partir dos textos. Nos vocabulários, o tokenizador preparado é reutilizado somente se seus metadados conferirem. Se não existir, o BPE é treinado em `train.txt`. Cada checkpoint permanece associado ao seu tokenizador.

### Saída, novo treino e retomada

A saída padrão é `execucoes/<experimento>/`, separada das pastas oficiais. Um **novo treino** exige uma pasta inexistente ou vazia. Se a pasta já contiver resultados, o comando termina sem alterá-la e indica as duas alternativas:

```bash
python train.py --experiment mla --resume                         # continuar essa execução
python train.py --experiment mla --output-dir execucoes/mla-rep2  # novo treino independente
```

`--output-dir` aceita caminho relativo ao diretório atual ou absoluto. As pastas oficiais nunca recebem um novo treino.

Para **retomar**, use `--resume` com a mesma pasta. O comando confere a configuração, os dados, o tokenizador, a ordem das janelas e a referência vanilla. Também confere a assinatura do código de treino (`llm_train/` e `llm_eval/models.py`), a versão do PyTorch e as otimizações. Depois, restaura modelo, otimizador, scheduler, scaler, RNGs e posição. Qualquer divergência encerra o comando com a causa, sem alterar a pasta.

```bash
python train.py --experiment moe-ativos --output-dir execucoes/moe-a --max-steps-session 500
python train.py --experiment moe-ativos --output-dir execucoes/moe-a --resume --max-steps-session 500
python train.py --experiment moe-ativos --output-dir execucoes/moe-a --resume
```

`--max-steps-session N` limita somente os passos novos desta sessão. O plano de 13.424 passos, o scheduler e o orçamento total continuam os registrados no checkpoint. Ao fim de uma sessão parcial, o checkpoint é salvo e o comando informa como continuar. Os artefatos finais só são produzidos quando o orçamento é concluído.

Com o **orçamento completo**, `--resume` informa a situação e termina sem novos passos e sem regravar arquivos, inclusive sem GPU. Isso vale quando os dados e o tokenizador atuais conferem; caso contrário, a retomada é recusada. Se o checkpoint estiver completo mas os artefatos finais faltarem, porque a sessão foi interrompida depois do último passo, `--resume` executa apenas a finalização.

### Conferência sem treinar

```bash
python train.py --experiment vocab-32k --dry-run
python train.py --experiment rmsnorm-swiglu --output-dir execucoes/rms --resume --dry-run
```

`--dry-run` não cria nem altera arquivos. Nas variantes, calcula os hashes atuais de `train.txt`, `val.txt` e `tokenizer.json` e os confere com a referência vanilla, como o treino faria. No vanilla, que define a referência, os hashes são calculados e, numa retomada, comparados com os do checkpoint. Também mostra os arquivos necessários, a configuração, o lote, a semente, o orçamento, o ambiente e a situação da pasta (novo treino, retomada possível, orçamento completo ou recusa). Retorna 0 somente se o comando poderia executar neste ambiente.

### Artefatos

Cada fluxo grava na pasta de saída os mesmos tipos de arquivo da pasta oficial correspondente:

- checkpoint final e melhor checkpoint, selecionado pela loss de validação;
- logs de treino e validação em `performance.csv` e `validacao.csv`;
- gráficos, `resumo.json` com os hashes dos checkpoints e gerações com os três prompts fixos.

Há também artefatos específicos de cada fase. A fase 1 grava as gerações do notebook, a fase 2 grava `roteamento.csv` e a utilização dos especialistas, a fase 3 grava as comparações com o vanilla e a fase 4 grava a comparação com o vanilla e, na MLA, as medições de cache. As gerações do MoE cobrem o modelo treinado; as comparações entre os dois MoEs e as análises de roteamento continuam no notebook da fase 2.

O resumo e o checkpoint registram os tempos de treino e de parede do ciclo, como nos notebooks. A duração completa de cada comando, incluindo preparação, validações e finalização, fica separada em `sessoes_comando.csv`, uma linha por sessão. Os resultados congelados não recebem essa informação retroativamente.

Os checkpoints produzidos mantêm os formatos dos notebooks: formato 4 nas fases 1/3, `especificacao` v1 no MoE e v2 na fase 4. Portanto, podem ser avaliados por `evaluate.py`:

```bash
python evaluate.py --checkpoint execucoes/mla/modelo_melhor.pt --split val --check-reference
```

### Checkpoints dos notebooks

Os checkpoints oficiais foram produzidos pelos notebooks e registram a assinatura das células do notebook, ou nenhuma assinatura, no caso do MoE. O `train.py` executa o mesmo código extraído para módulos, portanto com outra assinatura. Como não há evidência de continuação bit a bit entre os dois, a retomada de um checkpoint de notebook incompleto é recusada com uma mensagem específica, e o caminho indicado é um novo treino em pasta independente.

Os oito treinos oficiais estão completos. Por isso, `--resume` nas pastas oficiais apenas informa que o orçamento está completo, sem gravar. Checkpoints criados pelo próprio `train.py` são retomados normalmente, desde que código e ambiente sejam os mesmos.

### Limitações da interface de treino

- Execução contínua e execução interrompida/retomada produziram estados idênticos nos oito fluxos, mas apenas em CPU, com modelos pequenos e sem `torch.compile`, FP16 ou FlashAttention.
- O comando exige FlashAttention compilado, mas não repete a sondagem de operadores pelo profiler feita na fase 1. As medições de cache e decode da MLA e o pico de memória CUDA só são exercitados em GPU.
- Em um checkout Windows com `core.autocrlf=true`, o git converte `fase-4-opcionais/dados_preparados/vocab_*/tokenizer.json` para CRLF. Os bytes deixam de conferir com `tokenizer_meta.json`, e o fluxo da fase 4 recusa o arquivo, como o notebook faria. O avaliador não é afetado. O `--dry-run` indica a restauração: `git -c core.autocrlf=false checkout -- <arquivo>`.

## Como consultar, executar e retomar

### Consultar os resultados existentes

1. Consulte as tabelas, gráficos, CSVs e resumos do repositório; isso não exige carregar os pesos.
2. Para avaliação ou geração, restaure os dados, tokenizadores e checkpoints nos caminhos indicados.
3. Confira os hashes e use o ambiente registrado.
4. Abra o notebook da fase e siga sua seção **Como consultar, executar e retomar**, mantendo os controles de treino desativados quando disponíveis.

As interfaces dos notebooks diferem: não há um único conjunto de flags válido para todas as fases. Na fase 2, as rotinas retomam checkpoints compatíveis e não acrescentam passos quando o orçamento está completo. Na fase 1, a verificação FlashAttention também executa ao consultar o notebook e requer CUDA. Reexecutar avaliações, gerações ou análises pode atualizar arquivos derivados, mesmo sem novo treino; preserve os registros congelados.

### Nova execução independente

Prepare a fase 1 primeiro, pois ela estabelece a referência. Depois, as variantes são comparadas ao mesmo vanilla. As fases 2, 3 e os quatro opcionais não devem ser encadeados como fine-tuning dos modelos anteriores.

Pelo terminal, use `train.py` com uma pasta de saída nova (veja [Treino pelo terminal](#treino-pelo-terminal)). Nos notebooks, use outra pasta de saída ou uma cópia isolada para uma repetição independente. Preserve dados, tokenizador e orçamento, execute as verificações e rode as células em ordem. Nos quatro opcionais, use kernel próprio e execute um notebook por vez na GPU. Os arquivos separados não iniciam automaticamente uma fila.

Os resultados desta série já estão completos e não exigem novo treino. Não acrescente épocas para compensar resultados.

### Retomada

Mantenha o mesmo código, dados, configuração e saída de uma execução interrompida. Os checkpoints preservam modelo, otimizador, scheduler, scaler, estados aleatórios, ordem das janelas, contadores e históricos conforme a implementação de cada fase.

As verificações de compatibilidade e assinatura variam entre fases. A fase 2 não possui proteção por assinatura do código MoE nesta versão; preserve o notebook correspondente à rodada. Nas demais fases, consulte o escopo das assinaturas documentadas antes de alterar funções ou classes.

A avaliação tem interface por comando em `evaluate.py`; o treino e a retomada, em `train.py`. O `train.py` não retoma checkpoints incompletos criados pelos notebooks: conclua-os no notebook de origem ou inicie um novo treino em pasta independente.

## Integridade da referência

A referência oficial é `fase-1/resultados_fase1_wsl_flash/`. Os pesos antigos em `data/` não identificam esta rodada.

| Arquivo | SHA-256 |
|---|---|
| `gpt_corpus.pt` | `73390ec0bf18f7ce12265c4fe736ab472f9eb8872c6eb7203a67c646cf48435e` |
| `gpt_corpus_melhor.pt` | `0b927a4084ead457c25d142710cf30c52f735af0be0e14e3021e1259b73db539` |

O checkpoint final identifica a referência usada para herdar o protocolo; o melhor checkpoint é selecionado por validação e utilizado nas comparações aplicáveis. Ambos alcançaram o passo 13.424 nesta rodada.

Para conferir um peso a partir da raiz do projeto, no Ubuntu/WSL:

```bash
sha256sum fase-1/resultados_fase1_wsl_flash/gpt_corpus_melhor.pt
```

No PowerShell:

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath "fase-1/resultados_fase1_wsl_flash/gpt_corpus_melhor.pt"
```

Compare os 64 caracteres com o valor esperado, desconsiderando maiúsculas/minúsculas. Os hashes dos outros 14 checkpoints estão nos READMEs das respectivas fases e nos resumos. Preserve notebooks, pesos, resumos e logs como registro conjunto.

## Limitações e situação da entrega

- Uma semente por configuração, corpus acadêmico específico e escala pequena; não há estimativa de variabilidade entre sementes nem teste de significância.
- O total de parâmetros aproximado e o orçamento de tokens igual não igualam FLOPs, supervisão, custo ou exposição ao texto.
- MLA e MTP são adaptações explicitadas; não são reproduções completas das arquiteturas de referência.
- As análises de roteamento são descritivas, com categorias heurísticas, suporte desigual e dependência entre janelas de um mesmo documento.
- As medições temporais refletem o ambiente e a instrumentação registrados.

| Item | Situação |
|---|---|
| Vanilla e benchmark das quatro otimizações | Concluídos |
| Dois MoEs e análises dos especialistas | Concluídos |
| RMSNorm + SwiGLU | Concluído |
| MLA, MTP, BPE 8k e BPE 32k | Concluídos |
| Conferência dos checkpoints enviados e resultados da série | Realizada; hashes documentados por fase |
| READMEs das fases | Padronizados |
| Artigo e apresentação | Alinhar aos resultados finais desta série |
| Distribuição no GitHub e Drive | Conferir publicação dos arquivos e pesos atualizados |
| `evaluate.py` e avaliação por comando | Implementados; 14 testes CPU e conferência dos oito checkpoints em CUDA concluídos |
| Verificações CUDA do `train.py` | Verificadas somente no MoE-A: sessão curta em GPU (passos 0→3) e retomada com `torch.compile`/FP16/FlashAttention (passos 3→4), registradas em [`execucoes_verificacao/moe-ativos/`](execucoes_verificacao/moe-ativos/sessoes_comando.csv). Os outros sete fluxos não foram exercitados em GPU pelo comando |
| Conferência completa do avaliador com validação oficial em CUDA | Concluída: oito referências aprovadas; nenhum erro |
| Treino por comando | `train.py` implementado para os oito experimentos; testes de lógica em CPU concluídos; nenhum treino completo executado pelo comando |
| Teste reservado | Aguardar liberação e avaliar checkpoints registrados |

Quando o teste for liberado, os checkpoints previamente registrados devem ser avaliados sem retreino ou seleção pelo teste. O BPB deverá ser acrescentado aos resultados no prazo da atividade.

## Referências

- Sebastian Raschka. *Build a Large Language Model (From Scratch)* — [código e materiais](https://github.com/rasbt/LLMs-from-scratch).
- Fedus et al. *Switch Transformers* — [artigo](https://arxiv.org/abs/2101.03961).
- Qwen Team. *Qwen3 Technical Report* — [artigo](https://arxiv.org/abs/2505.09388).
- Zhang e Sennrich. *Root Mean Square Layer Normalization* — [artigo](https://arxiv.org/abs/1910.07467).
- Shazeer. *GLU Variants Improve Transformer* — [artigo](https://arxiv.org/abs/2002.05202).
- DeepSeek-AI. *DeepSeek-V2* — [artigo](https://arxiv.org/abs/2405.04434).
- Gloeckle et al. *Better & Faster Large Language Models via Multi-token Prediction* — [artigo](https://arxiv.org/abs/2404.19737).
- Sennrich et al. *Neural Machine Translation of Rare Words with Subword Units* — [artigo](https://aclanthology.org/P16-1162/).
- Enunciado e materiais da Atividade 1 de LLMs da UFCG.

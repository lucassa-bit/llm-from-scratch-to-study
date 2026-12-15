# Fase 2 — GPT com Mixture of Experts

## Objetivo e conclusões da fase

- **MoE-A (`treino_2_ativos`):** aproximar os parâmetros ativos por token aos do vanilla, permitindo maior capacidade total.
- **MoE-T (`treino_3_totais`):** aproximar os parâmetros totais aos do vanilla, ativando menos parâmetros por token.

**Conclusões desta rodada:** o MoE-A alcançou BPB **1,292560** e perplexidade aproximadamente **9,49% menor** que o vanilla, com menor throughput e maior pico de memória. O MoE-T alcançou BPB **1,350710**, pior que a referência. As análises de roteamento mostram associações descritivas mais fortes com categorias textuais do que com centros ou grandes áreas.

## Organização dos arquivos

| Caminho | Conteúdo |
|---|---|
| `gpt_moe_fase2.ipynb` | Definições, verificações, treinos e análises |
| `resultados_treino_2_ativos/` | Checkpoints, resumo e logs do MoE-A |
| `resultados_treino_3_totais/` | Checkpoints, resumo e logs do MoE-T |
| `analise_moe/comparacao_final.csv` e `.md` | Comparação com o vanilla |
| `analise_moe/curvas_comparativas.png` | Loss de treino e validação |
| `analise_moe/amostra_roteamento.json` | Manifesto da amostra comum |
| `analise_moe/roteamento_*.pt` | Escolhas top-2 dos modelos na amostra |
| `analise_moe/categorias_tokens.pt` | Rótulos heurísticos e máscara de validade |
| `analise_moe/centros_*.csv` e `.png` | Preferências por centro |
| `analise_moe/categorias_*.csv` e `.png` | Preferências por categoria textual |
| `analise_moe/areas_*.csv` e `.png` | Preferências por grandes áreas |
| `analise_moe/mapeamento_areas.csv` e `suporte_areas.csv` | Regras de agrupamento e suporte da amostra |
| `analise_moe/regras_categorias.json` e `exemplos_categorias.json` | Regras e exemplos de anotação |
| `analise_moe/amostras_comparativas.json` e `.txt` | Gerações dos três modelos |

Os pesos e arquivos complementares ignorados pelo Git são distribuídos na [pasta do Google Drive](https://drive.google.com/drive/folders/1reauX7LgtiufapgeYf9qsxkKj0AQcMZj). Após baixar, preserve os caminhos relativos do projeto.

## Dados, tokenizador e referência

A partir da raiz do projeto, são necessários:

- `data/train.txt` e `data/val.txt`, com os mesmos bytes, ordem e separadores usados na fase 1;
- `data/train.parquet` e `data/val.parquet`, com documentos e metadados;
- `data/tokenizer.json`, o BPE de referência com 16.000 entradas;
- `fase-1/resultados_fase1_wsl_flash/resumo.json`;
- `fase-1/resultados_fase1_wsl_flash/gpt_corpus.pt` e `gpt_corpus_melhor.pt`;
- logs da fase 1 para a comparação das curvas.

`data/tokens_cache_fase1.pt` é reutilizado se sua chave for compatível. O código confere assinaturas do tokenizador e dos textos antes de usar os IDs. Sem cache compatível, a implementação lê e tokeniza os textos completos.

O corpus possui 20.722 documentos de treino e 1.152 de validação, distribuídos por 11 centros. O tokenizador gera 27.492.935 tokens no treino e 1.578.446 na validação. A avaliação cobre 1.578.445 alvos, e o denominador do BPB é 7.899.671 bytes UTF-8.

A fase 2 herda do checkpoint vanilla a ordem das janelas, o plano e a semente. **Os pesos vanilla não inicializam os MoEs:** cada modelo é treinado do zero.

## Modelo e alterações de arquitetura

A alteração arquitetural é a substituição dos FFNs densos pelos especialistas. Atenção, embeddings, contexto, normalização e conexões residuais mantêm a estrutura da referência. Parâmetros ativos não equivalem a FLOPs, tempo ou consumo de memória iguais.

Cada bloco utiliza oito especialistas e roteamento top-2. O roteador calcula probabilidades em FP32; os pesos dos dois selecionados são renormalizados e ponderam suas saídas. Cada especialista é um FFN com duas projeções lineares com bias e GELU.

O objetivo é `loss_linguagem + 0.01 * loss_balanceamento`. A loss auxiliar é a média dos quatro blocos. Em cada bloco, o balanceamento usa `E * soma(f_e * p_media_e)`, com a fração de encaminhamentos normalizada por `tokens * top_k`. Loss, perplexidade e BPB de validação excluem essa parcela auxiliar.

| Modelo | Dimensão interna por especialista | Especialistas / top-k | Desvio do alvo |
|---|---:|---:|---:|
| MoE-A | 510 | 8 / 2 | +0,008831% nos ativos |
| MoE-T | 127 | 8 / 2 | −0,009252% nos totais |

Os pequenos desvios decorrem das dimensões inteiras, dos biases e do roteador. A convenção de ativos inclui os parâmetros compartilhados, roteadores e especialistas selecionados.

## Protocolo experimental

| Item | Valor |
|---|---:|
| Vocabulário | 16.000 |
| Contexto | 256 tokens |
| Dimensão do modelo | 256 |
| Blocos / cabeças por bloco | 4 / 4 |
| Dropout | 0,1 |
| Lote | 8 sequências |
| Tokens principais por passo | 2.048 |
| Passos por modelo | 13.424 |
| Tokens processados por modelo | 27.492.352 |
| Semente | 42 |
| Warmup | 1.342 passos |
| LR inicial / máximo / mínimo | 3e-5 / 3e-4 / 3e-5 |
| Gradient clipping | Norma 1,0 |
| Weight decay | 0,1 em matrizes; zero em vetores |
| Validação | Inicial e a cada aproximadamente 10% |
| Checkpoint periódico | A cada 500 passos e no encerramento da sessão |

O scheduler avança por lote consumido, inclusive se o GradScaler ignorar uma atualização. Ambos os modelos registraram três atualizações ignoradas pelo AMP. Treino e validação usam FP16; a geração comparativa utiliza FP32 nos três modelos.

## Ambiente e verificações do pipeline

As execuções reportadas usaram Ubuntu via WSL2, Python 3.12.3, PyTorch `2.14.1+cu130`, CUDA runtime 13.0 e NVIDIA GeForce RTX 5060 de 8 GB. Além das bibliotecas da fase 1, a leitura dos metadados utiliza `pyarrow`.

No ambiente já preparado para a fase 1, confira a disponibilidade de `pyarrow` e, caso necessário, instale-o:

```bash
python -m pip install pyarrow
```

O notebook recebido define `pasta_projeto = Path("/mnt/d/llm-from-scratch")` na inicialização. Confira esse caminho ou use a detecção de raiz que tiver incorporado à sua cópia. Os caminhos finais devem resolver para `data/`, `fase-1/resultados_fase1_wsl_flash/` e `fase-2/` do mesmo projeto.

A execução requer CUDA e FlashAttention. As versões completas das dependências auxiliares não foram fixadas neste pacote. O ambiente registrado descreve a execução observada, não uma validação em outras GPUs ou sistemas.

### Verificações do pipeline otimizado

Os dois treinos usam FP16 com GradScaler, FlashAttention via SDPA, AdamW fused e `torch.compile(fullgraph=True)`. O contexto SDPA da fase 2 exige FlashAttention; não há fallback silencioso para outro backend. A captura de shapes dinâmicos é habilitada para o despacho variável dos especialistas.

Antes dos treinos, o notebook verifica:

1. Forward/backward da camada MoE, contagem de encaminhamentos e gradientes do roteador.
2. Integração no GPT e contagem real de parâmetros.
3. Três passos artificiais com FP16, GradScaler, FlashAttention e AdamW fused.
4. O mesmo pipeline com compilação.
5. Correspondência entre Parquets, textos, ordem e separadores.
6. Integridade do vanilla, cache, orçamento e permutação das janelas.
7. Pares entrada/alvo, posição de retomada e cobertura da validação.

Os testes artificiais usam instâncias separadas. O benchmark antes/depois das quatro otimizações pertence à fase 1; na fase 2, throughput e memória são registrados nos treinos completos.

## Como consultar, executar e retomar

### Avaliação independente pelo terminal

O avaliador da raiz foi conferido na validação completa em CUDA/FP16/FlashAttention. Todas as configurações desta fase passaram na comparação com os resumos, dentro da tolerância absoluta de `1e-4` BPB, sem retreino.

Execute a partir da raiz do projeto:

```bash
python evaluate.py --model moe-ativos --split val --device cuda --check-reference
python evaluate.py --model moe-totais --split val --device cuda --check-reference
```

A avaliação usa o tokenizador correspondente a cada checkpoint. O teste reservado permanece separado e não foi avaliado.

Consulte a [conferência geral](../tests/README.md) e as [evidências em JSON](../avaliacoes/val_20261215T080824_084156Z/resultados.json). Os valores das tabelas desta fase continuam sendo os resumos congelados.

### Treino pelo terminal

A partir da raiz do projeto, no ambiente CUDA com FlashAttention:

```bash
python train.py --experiment moe-ativos --dry-run
python train.py --experiment moe-ativos                       # novo treino em execucoes/moe-ativos/
python train.py --experiment moe-totais --output-dir execucoes/moe-t-rep2
python train.py --experiment moe-ativos --max-steps-session 20
python train.py --experiment moe-ativos --resume
```

São necessários os dados da fase 1 (`data/tokenizer.json`, `data/train.txt` e `data/val.txt`), além de `resumo.json` e `gpt_corpus.pt` de `fase-1/resultados_fase1_wsl_flash/`. O hash do vanilla é conferido. O plano, a ordem das janelas e o tamanho dos especialistas vêm dessa referência. O cache `data/tokens_cache_fase1.pt` é reutilizado quando compatível. Os Parquets não são necessários, pois servem apenas às análises de roteamento.

O comando reproduz as etapas de treino desta fase:

- `criar_execucao_moe`, `treinar_moe` e `finalizar_moe`;
- o gráfico de utilização dos especialistas;
- as gerações com os três prompts fixos para o modelo treinado, em `amostras_oficiais.json`.

As verificações artificiais e as análises entre modelos (curvas comparativas, roteamento por categorias, centros e áreas) continuam no notebook.

O checkpoint gerado pelo comando registra também `assinatura_codigo`, que o notebook não gravava. Com isso, a retomada pelo terminal recusa código diferente. Pelo mesmo motivo, um checkpoint incompleto do notebook não é retomado pelo `train.py`. As pastas oficiais estão completas e `--resume` nelas apenas informa isso. Demais regras no [README geral](../README.md#treino-pelo-terminal).

### Consultar a entrega pelo notebook

Para consultar uma entrega concluída, mantenha os checkpoints em suas pastas e execute as células necessárias. `criar_execucao_moe` retoma o estado compatível existente. Se o orçamento já estiver completo, `treinar_moe` informa a conclusão e não acrescenta passos. Reexecutar análises e gerações pode substituir seus arquivos de saída; preserve o pacote congelado como registro da rodada.

### Sessão curta e retomada

O MoE-A foi dividido inicialmente em uma sessão de até 20 passos, seguida de recarga do checkpoint e conclusão do orçamento. Esses passos integram os 13.424, sem acrescentar uma época extra.

```python
execucao_moe = criar_execucao_moe("treino_2_ativos")
treinar_moe(execucao_moe, limite_passos_sessao=20)
```

Após liberar a instância anterior, a retomada carrega o checkpoint e continua:

```python
execucao_moe = criar_execucao_moe("treino_2_ativos", retomar=True)
treinar_moe(execucao_moe)
resumo_treino_2 = finalizar_moe(execucao_moe)
```

Para o MoE-T, após liberar a instância anterior:

```python
execucao_moe = criar_execucao_moe("treino_3_totais", retomar=True)
treinar_moe(execucao_moe)
resumo_treino_3 = finalizar_moe(execucao_moe)
```

O checkpoint preserva modelo, otimizador, scheduler, scaler, RNGs, ordem dos dados, contadores e históricos. Configuração, dados e referência vanilla precisam ser compatíveis. No notebook, não existe proteção de retomada por assinatura do código MoE; preserve o notebook correspondente à execução e não altere sua lógica durante uma retomada. Pelo terminal, essa assinatura é registrada e conferida.

Para uma repetição independente do zero, preserve os resultados congelados e use uma saída sem checkpoints anteriores, mantendo o protocolo. Execute um modelo por vez e libere a instância anterior antes de carregar o próximo.

## Resultados de qualidade

Todos os modelos abaixo utilizaram o mesmo tokenizador e orçamento. Os melhores registros dos dois MoEs ocorreram no passo final, 13.424.

| Modelo | Parâmetros totais | Ativos/token | Loss | PPL | BPB |
|---|---:|---:|---:|---:|---:|
| Vanilla | 11.414.016 | 11.414.016 | 4,583627 | 97,8687 | 1,321309 |
| MoE ativos | 17.700.288 | 11.415.024 | 4,483899 | 88,5794 | 1,292560 |
| MoE totais | 11.412.960 | 9.843.192 | 4,685620 | 108,3775 | 1,350710 |

O MoE-A reduziu a perplexidade em aproximadamente **9,49%** em relação ao vanilla. O MoE-T apresentou perda de qualidade nesta configuração. Uma semente por modelo não permite concluir significância estatística ou superioridade geral.

### Curvas de treino e validação

![Loss de treino e validação dos três modelos](analise_moe/curvas_comparativas.png)

**Leitura:** a curva de treino usa a loss média acumulada de linguagem, sem a parcela auxiliar; a validação usa a mesma partição nos três modelos. O eixo horizontal mede tokens processados. As fontes são `performance.csv` e `validacao.csv` de cada modelo.

## Resultados de eficiência

| Modelo | Tokens/s | Pico alocado MiB | Tempo do ciclo s |
|---|---:|---:|---:|
| Vanilla | 158.296 | 605,25 | 311,93 |
| MoE ativos | 58.430 | 705,75 | 753,90 |
| MoE totais | 58.265 | 594,42 | 632,54 |

O tempo acumulado de treino foi 470,52 s no MoE-A e 471,85 s no MoE-T. O tempo do ciclo inclui validação e persistência, mas não representa todo o trabalho de preparação e análise. O contador é atualizado antes da gravação de cada checkpoint; o custo da última gravação não fica integralmente coberto.

Tokens/s é o total de tokens processados dividido pelo tempo de treino registrado. Os MoEs também registram contagens de roteamento durante o treino; instrumentação, compilação e retomadas limitam a interpretação dos tempos. O pico é memória GPU alocada pelo PyTorch, não a memória reservada nem a RAM do sistema.

Não compare estes valores com uma etapa isolada do benchmark curto da fase 1 como se fossem a mesma medição. O MoE-A teve melhor qualidade com menor throughput e maior pico que o vanilla. O MoE-T teve pico ligeiramente menor, mas pior qualidade.

## Análises específicas da fase

### Utilização dos especialistas ao longo do treino

#### MoE-A — ativos aproximados

![Utilização por especialista e bloco no MoE-A](resultados_treino_2_ativos/utilizacao_especialistas.png)

#### MoE-T — totais aproximados

![Utilização por especialista e bloco no MoE-T](resultados_treino_3_totais/utilizacao_especialistas.png)

**Leitura:** cada curva representa um especialista em um bloco, usando as frações de encaminhamentos por intervalo de registro. A referência uniforme é 12,5% dos encaminhamentos, correspondente a receber 25% dos tokens com top-2.

Há oscilações iniciais e estabilização com cargas diferentes entre especialistas. No último intervalo, a menor participação individual ficou em aproximadamente 5,62% nos dois modelos. A entropia normalizada final por bloco variou de 0,9725 a 0,9964 no MoE-A e de 0,9762 a 0,9994 no MoE-T, calculada dos CSVs de roteamento. Essas medidas não indicam abandono no intervalo final; não excluem concentração temporária nem demonstram causalmente o efeito do balanceamento.

### Amostra comum para análise do roteamento

A análise utiliza **352 janelas**, 32 por centro, com **90.112 tokens de entrada**, **11 centros** e **282 documentos distintos**. As janelas são completas, nas posições originais da validação, e ficam inteiramente dentro de um documento. O manifesto é compartilhado entre os dois MoEs.

Hooks no roteador registram o top-2 em modo de avaliação. As escolhas capturadas são conferidas contra as contagens devolvidas pelo próprio modelo. Os arquivos de roteamento e de categorias registram o hash do mesmo manifesto.

### Preferências por categorias textuais

![Preferências por categoria textual no MoE-A](analise_moe/categorias_treino_2_ativos.png)

![Preferências por categoria textual no MoE-T](analise_moe/categorias_treino_3_totais.png)

**Leitura:** os grupos são palavras funcionais, números, pontuação e citações. A razão compara a participação do especialista na categoria com sua participação geral entre os tokens válidos da amostra. Valor 1 indica a referência geral; valores maiores indicam enriquecimento relativo.

A escala de cor vai de 0 a 2 e satura em razões maiores ou iguais a 2. Consulte os CSVs para os valores exatos: os máximos foram aproximadamente 4,47 no MoE-A e 8,82 no MoE-T. Células com a mesma cor saturada não necessariamente têm razões iguais.

As categorias são heurísticas, podem se sobrepor e são atribuídas a tokens BPE. A lista de palavras funcionais é limitada; citações usam padrões autor/ano sujeitos a erros. As regras e exemplos estão nos respectivos JSONs. A análise considera suporte e exclui tokens sem trecho textual válido.

### Preferências por centro

![Preferências por centro no MoE-A](analise_moe/centros_treino_2_ativos.png)

![Preferências por centro no MoE-T](analise_moe/centros_treino_3_totais.png)

**Leitura:** o agrupamento usa `sigla_centro`. A razão é a participação condicional no centro dividida pela participação geral na amostra. Os maiores valores foram aproximadamente 1,34 e 1,46 para MoE-A e MoE-T, respectivamente. As associações foram mais fracas que as observadas por categoria textual.

Centros reúnem diferentes cursos e temas. Essa visão não deve ser interpretada como uma classificação temática exclusiva dos especialistas.

### Preferências por grandes áreas

![Preferências por grande área no MoE-A](analise_moe/areas_treino_2_ativos.png)

![Preferências por grande área no MoE-T](analise_moe/areas_treino_3_totais.png)

O agrupamento utiliza regras explícitas sobre o curso, preservando a identificação do centro. É operacional, não uma classificação oficial da UFCG. O arquivo `mapeamento_areas.csv` permite conferir os cursos incluídos em cada grupo.

| Área | Janelas | Tokens de entrada | Documentos |
|---|---:|---:|---:|
| Direito | 14 | 3.584 | 11 |
| Engenharias | 84 | 21.504 | 73 |
| Humanidades | 75 | 19.200 | 55 |
| Outras | 117 | 29.952 | 101 |
| Saúde humana | 62 | 15.872 | 42 |

Os maiores valores de preferência por área foram aproximadamente 1,21 no MoE-A e 1,15 no MoE-T. A amostra tem suporte desigual, especialmente em Direito, e múltiplas janelas podem pertencer ao mesmo documento. As associações não demonstram especialização temática ampla; `Outras` é um grupo heterogêneo.

## Amostras de geração

Há **18 continuações**: três prompts × dois modos × três modelos, usando os melhores checkpoints de validação.

- `Nos últimos anos,`
- `Este trabalho tem como objetivo`
- `No contexto brasileiro,`

A geração gulosa usa argmax. A amostragem usa temperatura 0,9, top-k 20 e top-p 0,9, com 60 novos tokens por exemplo. O JSON registra protocolo, semente e hash do checkpoint. Os três modelos usam inferência FP32 nessa comparação.

Consulte [as saídas completas em texto](analise_moe/amostras_comparativas.txt) e [o registro estruturado](analise_moe/amostras_comparativas.json). A melhora das métricas não demonstra factualidade, validade das referências ou capacidade de seguir instruções. Repetição e continuidade temática precisam ser discutidas qualitativamente.

## Integridade e checkpoints

Os quatro checkpoints enviados foram verificados por SHA-256 e conferem com seus resumos. Ambos os experimentos registram a mesma referência vanilla congelada. Os CSVs de treino, validação e roteamento foram conferidos quanto à conclusão e à consistência com os resumos.

| Modelo | Caminho relativo a `fase-2/` | SHA-256 |
|---|---|---|
| MoE-A | `resultados_treino_2_ativos/moe.pt` | `1504454d398c9fb56144e8181ad1ad464ad074202f2eb49880dcffc97589e556` |
| MoE-A | `resultados_treino_2_ativos/moe_melhor.pt` | `e3c4307d6adf82182e0e36bb5c20920b8e4d41d7abffb27790e02e3d14505d23` |
| MoE-T | `resultados_treino_3_totais/moe.pt` | `64ae2b478b1ed9d2062af0446d8c6f2ea64377322b5f06910677342c35c62b6a` |
| MoE-T | `resultados_treino_3_totais/moe_melhor.pt` | `12d725cd755176437f527dbe5763068bed6e0d445b94309e57def67a68fb6303` |

A referência vanilla final, em `fase-1/resultados_fase1_wsl_flash/gpt_corpus.pt`, tem hash:

```text
73390ec0bf18f7ce12265c4fe736ab472f9eb8872c6eb7203a67c646cf48435e
```

O melhor vanilla, usado nas gerações comparativas, tem hash:

```text
0b927a4084ead457c25d142710cf30c52f735af0be0e14e3021e1259b73db539
```

Para conferir um MoE baixado, execute a partir de `fase-2/`:

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath "resultados_treino_2_ativos/moe_melhor.pt"
```

No Ubuntu/WSL:

```bash
sha256sum resultados_treino_2_ativos/moe_melhor.pt
```

Compare os 64 caracteres, desconsiderando maiúsculas/minúsculas. Preserve este notebook, os quatro checkpoints, os resumos e logs como registro conjunto da rodada. Os hashes não substituem o registro da versão do código.

## Limitações e situação da entrega

Os resultados se restringem a uma semente, escala pequena, contexto de 256 tokens e corpus acadêmico específico. As adaptações do balanceamento para top-2 e a contagem de ativos estão explicitadas; não se pressupõem custos computacionais iguais. As análises de especialistas são descritivas, com categorias heurísticas e dependência entre janelas de um mesmo documento.

**Situação:** os dois MoEs e suas análises estão concluídos. A fase 3 registra a comparação RMSNorm + SwiGLU com o mesmo vanilla; a fase 4 reúne os quatro opcionais também concluídos. Não é necessário repetir estes treinos.

O avaliador `evaluate.py` está implementado e sua conferência em CUDA foi aprovada. O fechamento geral ainda inclui o alinhamento do artigo e da apresentação e a conferência da distribuição dos pesos; o treino continua disponível nos notebooks. O teste reservado permanece pendente de liberação e deve ser aplicado aos checkpoints registrados, sem retreino ou seleção pelo teste.

## Referências

- Sebastian Raschka. *Build a Large Language Model (From Scratch)* — [código e materiais](https://github.com/rasbt/LLMs-from-scratch).
- Fedus et al. *Switch Transformers* — [artigo](https://arxiv.org/abs/2101.03961).
- Qwen Team. *Qwen3 Technical Report* — [artigo](https://arxiv.org/abs/2505.09388).
- Enunciado da Atividade 1: configuração base, orçamento, métricas e requisitos da trilha de pós-graduação.

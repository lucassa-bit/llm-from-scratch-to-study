# Fase 2 — Mixture of Experts: treinos 2 e 3

Estudo experimental de duas variantes MoE em comparação com o vanilla da fase 1. O notebook mantém as seções **Funções → Classes → Implementação**. A fase 2 corresponde ao item «Mixture of Experts (treinos 2 e 3)» da trilha de pós-graduação.

## Implementação

O MLP/FFN de cada um dos quatro blocos foi substituído por oito especialistas. Cada token é encaminhado aos dois especialistas com maiores probabilidades do roteador. As probabilidades selecionadas são renormalizadas e ponderam a soma das saídas. O despacho processa em cada especialista somente os tokens selecionados, sem descarte por capacidade.

Cada especialista contém duas projeções lineares com biases e GELU aproximada por tanh. O roteador é uma projeção linear sem bias, cujos logits e probabilidades são calculados em FP32 mesmo durante o treino com precisão mista. Atenção, embeddings, normalizações e conexões residuais seguem o modelo vanilla.

A loss de treinamento é `loss_linguagem + 0.01 * loss_balanceamento`. Para cada bloco, a adaptação top-2 do balanceamento estilo Switch usa `E * soma(f_e * P_e)`, em que `E=8`, `f_e` é a fração dos encaminhamentos ao especialista (normalizada por tokens × 2), e `P_e` é a probabilidade média do roteador antes do top-k. A loss auxiliar final é a média entre os quatro blocos. Loss de validação, perplexidade e BPB usam somente a loss de linguagem.

## Orçamento e parâmetros

| Item | Valor comum |
|---|---:|
| Vocabulário | 16.000 |
| Contexto | 256 |
| Dimensão do modelo | 256 |
| Blocos | 4 |
| Cabeças por bloco | 4 |
| Dropout | 0,1 |
| Especialistas por bloco | 8 |
| Top-k | 2 |
| Lote | 8 sequências |
| Tokens por passo | 2.048 |
| Passos | 13.424 |
| Tokens processados por treino | 27.492.352 |
| Semente | 42 |
| Épocas | 1 |

O tokenizador, os hashes dos textos e a ordem das janelas foram conferidos contra o checkpoint do vanilla. Foram mantidos o mesmo cronograma de warmup/cosine e clipping de norma 1,0. O scheduler avança por lote consumido, inclusive quando o GradScaler ignora uma atualização, seguindo a convenção do vanilla.

| Modelo | Dimensão interna do especialista | Totais | Ativos por token |
|---|---:|---:|---:|
| Vanilla | MLP denso: 1.024 | 11.414.016 | 11.414.016 |
| Treino 2 — ativos aproximados | 510 | 17.700.288 | 11.415.024 |
| Treino 3 — totais aproximados | 127 | 11.412.960 | 9.843.192 |

A convenção de ativos inclui todos os parâmetros compartilhados — inclusive matrizes de embedding e de saída —, o roteador e os dois especialistas selecionados em cada bloco. Não é uma contagem de FLOPs. A igualdade não é exata: o treino 2 tem +1.008 parâmetros ativos (+0,008831%), e o treino 3 tem −1.056 parâmetros totais (−0,009252%) em relação ao alvo. Os desvios decorrem das dimensões inteiras, dos biases e do roteador e são reportados explicitamente.

## Ambiente e otimizações

- Ubuntu 24.04 via WSL2, GPU NVIDIA RTX 5060 de 8 GB.
- PyTorch 2.14.1+cu130; CUDA do pacote: 13.0.
- FP16 com `torch.autocast` e `torch.amp.GradScaler`.
- FlashAttention via `scaled_dot_product_attention`; backend Flash exclusivo nos testes e no loop MoE.
- AdamW fused; weight decay 0,1 em matrizes e zero em vetores.
- `torch.compile(..., fullgraph=True)`, com captura de operações de saída de tamanho dinâmico.

Os dois modelos passaram em testes de forward/backward, contagem real de parâmetros e execução conjunta das quatro otimizações. O teste de loteamento verificou a posição dos dados na retomada. Na execução do treino 2, o checkpoint recarregado no passo 60 apresentou scheduler, tokens e contagens de encaminhamento consistentes. Os checkpoints guardam modelo, otimizador, scheduler, GradScaler, RNGs, ordem das janelas, próximo passo, históricos e contagens acumuladas.

## Resultados finais

Valores dos resumos e logs enviados. Os melhores checkpoints dos três modelos ocorreram ao final do orçamento.

| Métrica | Vanilla | Treino 2 — MoE ativos | Treino 3 — MoE totais |
|---|---:|---:|---:|
| Loss de validação | 4,583599 | 4,485357 | 4,684997 |
| Perplexidade de validação | 97,865957 | 88,708604 | 108,309932 |
| BPB de validação | 1,321300 | 1,292981 | 1,350530 |
| Tokens/s de treino | 137.799,57 | 63.401,75 | 55.451,25 |
| Pico alocado — MiB | 717,29 | 767,93 | 657,92 |
| Tempo acumulado de treino — s | 199,51 | 433,62 | 495,79 |
| Tempo de parede do ciclo — s | 331,26 | 648,87 | 683,52 |
| Atualizações ignoradas pelo AMP | 3 | 3 | 3 |

Nesta execução, o MoE com ativos aproximados melhorou a qualidade de modelagem, com mais parâmetros totais e menor throughput. A variante com totais aproximados reduziu a memória, mas apresentou pior qualidade e menor throughput. Igualar aproximadamente os parâmetros ativos não igualou o tempo de execução. O roteamento e o despacho introduzem trabalho adicional; o presente experimento não isola o custo de cada operação.

As curvas de treino usam loss de linguagem média acumulada. As curvas de validação utilizam avaliações ao longo do orçamento e mostram redução nos três modelos. Tempos de parede incluem as sessões de treino/validação e checkpoints registradas; não são o tempo total de preparação do notebook. A variante 2 teve pausas e retomadas. Compilação, retomadas e instrumentação podem afetar a comparação temporal.

## Utilização dos especialistas ao longo do treino

Os CSVs registram contagens e frações dos encaminhamentos por bloco e por intervalo. O referencial uniforme é 12,5% dos encaminhamentos por especialista. Como o roteamento é top-2, isso corresponde a receber 25% dos tokens.

Os gráficos mostram oscilações iniciais, seguidas de estabilização em distribuições não uniformes. Não há evidência visual de abandono persistente de especialistas após a fase inicial. Os blocos profundos apresentam diferenças de carga maiores. No acumulado, as participações variaram entre 5,24% e 20,87% no treino 2 e entre 6,07% e 18,78% no treino 3, considerando todos os blocos. Contagens acumuladas, isoladamente, não descartam períodos temporários de concentração.

## Amostra diagnóstica e captura do roteamento

Foi utilizada uma amostra fixa da validação, com semente 42: 32 janelas completas por centro, totalizando 352 janelas, 90.112 tokens de entrada e 282 documentos. As janelas preservam as posições originais e não atravessam documentos. Os mesmos tokens e contextos foram apresentados aos dois melhores checkpoints em modo de avaliação, sem dropout.

Hooks nos roteadores registraram as escolhas top-2; suas contagens foram conferidas contra as saídas das camadas MoE. Os arquivos de coleta identificam os hashes do checkpoint e do manifesto da amostra.

A razão de preferência é a participação de um especialista em um grupo dividida por sua participação geral. Uma razão de 1 é a média do especialista; 2 corresponde ao dobro. Não significa exclusividade nem mede capacidade semântica. Os gráficos saturam em 2; os valores completos estão nos CSVs.

### Centros

A classificação por `sigla_centro` foi mantida. As maiores razões observadas por bloco foram discretas: até 1,36 no treino 2 (bloco 3, E7, CSTR) e 1,33 no treino 3 (bloco 3, E4, CSTR). São associações descritivas na amostra, não evidência de especialização temática forte.

### Categorias textuais

Dos 90.112 tokens, 88.034 têm trecho textual válido segundo as regras de anotação. Foram marcados 22.997 tokens de palavras funcionais, 1.747 contendo dígitos, 10.362 contendo pontuação e 4.213 em trechos identificados como citações.

As palavras funcionais usam uma lista explícita; números e pontuação usam propriedades dos caracteres; citações usam uma expressão regular para parênteses iniciados por maiúscula e contendo ano. Os critérios, exemplos e anotações foram salvos. As categorias se sobrepõem e contam tokens BPE, não palavras ou citações inteiras.

| Categoria | Treino 2: maior razão | Treino 3: maior razão |
|---|---|---|
| Palavras funcionais | Bloco 3, E0: 3,04 | Bloco 3, E6: 3,26 |
| Números | Bloco 2, E4: 5,29 | Bloco 3, E3: 11,06 |
| Pontuação | Bloco 3, E1: 4,72 | Bloco 2, E4: 5,30 |
| Citações | Bloco 3, E1: 5,25 | Bloco 3, E3: 3,31 |

As preferências por categoria foram mais fortes que as por centro. Isso é compatível com diferenciação funcional do roteamento. A sobreposição de citações, números e pontuação impede tratar essas associações como independentes. Não se estabelece causalidade entre a preferência de um especialista e a qualidade do modelo.

### Áreas: agrupamento operacional por curso

Centros multidisciplinares não receberam uma única área. O curso de cada documento foi agrupado com regras explícitas, mantendo `sigla_centro` no mapeamento exportado. O agrupamento não é uma classificação oficial da UFCG.

- **Saúde humana:** Enfermagem, Medicina, Psicologia, Farmácia, Nutrição e Odontologia.
- **Engenharias:** cursos cujo nome começa com «Engenharia ».
- **Direito:** curso Direito.
- **Humanidades:** Ciências Sociais, Ciência Política, Sociologia, História, Filosofia, Geografia, Letras, Pedagogia, Serviço Social, Educação, Educação do Campo, Educação de Jovens e Adultos, Docência do Ensino Superior, Formação Docente, Linguagem e Ensino e Relações Étnico-raciais.
- **Outras:** demais cursos, incluindo veterinária, áreas agrárias, ciências exatas, computação e administração que não correspondam às regras acima.

| Área | Janelas | Tokens de entrada | Documentos |
|---|---:|---:|---:|
| Direito | 14 | 3.584 | 11 |
| Engenharias | 84 | 21.504 | 73 |
| Humanidades | 75 | 19.200 | 55 |
| Outras | 117 | 29.952 | 101 |
| Saúde humana | 62 | 15.872 | 42 |
| **Total** | **352** | **90.112** | **282** |

Os gráficos por área permanecem próximos do referencial 1 em grande parte das células, com diferenças mais visíveis nos blocos profundos. Não há evidência descritiva clara de especialização forte pelas grandes áreas nesse recorte. Isso não demonstra ausência de especialização em outras amostras ou escalas. Direito tem suporte menor (11 documentos); as áreas não estão balanceadas, e múltiplas janelas podem vir do mesmo documento. A normalização da frequência não elimina a incerteza por esse suporte desigual. O grupo Outras é heterogêneo e não representa uma área única.

## Geração: três prompts fixos

Os melhores checkpoints dos três modelos foram usados com os prompts «Nos últimos anos,», «Este trabalho tem como objetivo» e «No contexto brasileiro,». Foram produzidas 18 continuações: três modelos × três prompts × geração gulosa/amostragem.

A geração comparativa usa inferência FP32, 60 tokens novos, contexto máximo 256 e sementes fixas por prompt/modo. Na amostragem: temperatura 0,9, top-k 20, top-p 0,9. Os três modelos compartilham o protocolo. As amostras antigas do vanilla foram preservadas; as novas amostras podem diferir das antigas devido ao checkpoint/protocolo/semente explícitos.

Os três modelos reproduzem marcas do gênero acadêmico, mas apresentam repetição, inconsistências e perda de continuidade. O MoE ativos produz alguns trechos mais contínuos, mas também repete e mistura ideias. A melhora de perplexidade não eliminou essas limitações. As amostras são qualitativas e não comprovam factualidade ou superioridade geral de um modelo.

## Arquivos da fase 2

| Item | Conteúdo |
|---|---|
| `gpt_moe_fase2.ipynb` | Notebook com código e saídas; usar o nome real se foi salvo com outro nome |
| `resultados_treino_2_ativos/` | `moe.pt`, `moe_melhor.pt`, `resumo.json`, CSVs e gráfico de utilização |
| `resultados_treino_3_totais/` | Mesmos artefatos para o treino 3 |
| `analise_moe/comparacao_final.csv` e `.md` | Tabela comparativa |
| `analise_moe/curvas_comparativas.png` | Curvas de treino e validação |
| `analise_moe/amostras_comparativas.json` e `.txt` | Gerações dos três modelos |
| `analise_moe/amostra_roteamento.json` | Manifesto da seleção fixa |
| `analise_moe/roteamento_*.pt` | Escolhas top-2 dos dois modelos |
| `analise_moe/centros_*.csv` e `.png` | Análises por centro |
| `analise_moe/categorias_*.csv` e `.png` | Análises por categoria |
| `analise_moe/categorias_tokens.pt` | Anotações dos tokens |
| `analise_moe/regras_categorias.json` e `exemplos_categorias.json` | Regras e exemplos |
| `analise_moe/mapeamento_areas.csv` | Cursos, centros e áreas atribuídas |
| `analise_moe/suporte_areas.csv` | Suporte por área |
| `analise_moe/areas_*.csv` e `.png` | Análises por área |

Os nomes com `*` correspondem aos sufixos `treino_2_ativos` e `treino_3_totais`. Preserve todos os arquivos, não apenas os gráficos.

## Consulta e reprodução

Abra o notebook no VS Code conectado ao WSL, kernel **LLM - WSL CUDA**. O ambiente requer PyTorch, tokenizers, pyarrow, numpy, matplotlib e ipykernel. Use o tokenizador e os dados originais em `data` na raiz do projeto. O notebook aponta para a pasta real dos resultados vanilla por `pasta_vanilla`.

Na cópia de consulta, mantenha `EXECUTAR_TREINOS = False` e condicione a esse controle **todas** as chamadas de `treinar_moe`, incluindo as sessões curtas de 20 passos. Apenas declarar a variável não desativa chamadas existentes. Não altere as definições das funções.

As funções finais utilizadas são `comparar_resultados_finais`, `plotar_curvas_finais`, `gerar_amostras_finais` e `analisar_areas_finais`. A tabela e as curvas leem os logs; as gerações e as análises leem os melhores checkpoints. Nenhuma exige novo treinamento. Os gráficos e as tabelas podem ser regenerados sem modificar os checkpoints.

Este README descreve o notebook atual. A interface de reprodução com um comando por experimento e o `evaluate.py` para o teste são pendências de empacotamento do projeto completo; não se afirma que já estejam implementados nesta pasta.

## Hashes registrados

Os hashes abaixo foram extraídos dos resumos enviados. A execução da tabela comparativa conferiu os arquivos contra esses hashes; as funções de coleta e geração também verificam o melhor checkpoint antes de carregar.

| Modelo | Checkpoint | SHA-256 |
|---|---|---|
| Vanilla | `gpt_corpus.pt` | `0d3cf770df8388343d10ef1299f6c25cb99071a7c02b13e04bb2aa1b8603cc0c` |
| Vanilla | `gpt_corpus_melhor.pt` | `c2e9fc93e007594ba53a073e43b13b38b53d7efd1e774538b5417bb6ea03ed67` |
| MoE ativos | `moe.pt` | `86d6ec2f5434da042f2ca2f7952bc79ca441fb09f84cde48e65d9ac869ed869c` |
| MoE ativos | `moe_melhor.pt` | `137beb6ffe2f58c2cb207439b9a93b59675a1e498d3a3a9602ad34b6ae8cad14` |
| MoE totais | `moe.pt` | `4b38339953af4901aa19eb9b52fb0c6ff1426d191d376dfccbcdd6643c1a5c09` |
| MoE totais | `moe_melhor.pt` | `4a3d4e9789307b1cc8078378c75a8b89d88994ffa5ed3f40e1f5891823859762` |

## Limitações e situação da entrega

Há uma execução por configuração, sem estimativa da variabilidade entre sementes. Não se alega significância estatística. A escala, o corpus de introduções e o orçamento de uma época limitam a generalização. O estudo combina métricas, curvas e análises descritivas; resultados negativos são preservados.

Os treinos e as análises de MoE desta fase foram executados e suas saídas foram conferidas na conversa. Para arquivamento, salvar o notebook final com as saídas sem erros, incluir este README e conservar as pastas de resultados e análise. A conferência integral do notebook final depende de seu envio atualizado.

O trabalho completo ainda inclui o treino 4, o artigo SBC, a apresentação/oral, a interface de reprodução e `evaluate.py`. A avaliação de teste é feita somente após liberação pelo professor, nos checkpoints com hashes registrados.

## Referências

- Fedus, Zoph e Shazeer. *Switch Transformers: Scaling to Trillion Parameter Models with Simple and Efficient Sparsity*. https://arxiv.org/abs/2101.03961 — o balanceamento deste trabalho é uma adaptação top-2, não uma reprodução literal do roteamento top-1 do Switch.
- Qwen Team. *Qwen3: Think Deeper, Act Faster*. https://qwenlm.github.io/blog/qwen3/ — referência para distinguir parâmetros totais e ativos em modelos densos e MoE; não foi reproduzida integralmente a arquitetura Qwen3.
- Sebastian Raschka. *Build a Large Language Model (From Scratch)* e material bônus de desempenho indicado no enunciado.

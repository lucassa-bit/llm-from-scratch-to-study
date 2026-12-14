# Fase 4 — extensões opcionais: resultados finais

Projeto: Mestrado UFCG — LLM. Autor: Lucas Santos Andrade.

As três categorias opcionais foram implementadas e seus quatro treinos adicionais foram concluídos: MLA, multi-token prediction e modelos densos com vocabulários de 8k e 32k. O vanilla de 16k já treinado é a referência do estudo de vocabulário. Na alternativa «MLA ou sliding-window», foi escolhida MLA.

Este pacote consolida evidências das execuções WSL/CUDA enviadas em notebooks. Não contém os pesos binários, o corpus nem os caches completos. Preserve esses arquivos no projeto original. Não é necessário repetir os treinos para usar as tabelas e os gráficos aqui reunidos.

## Resultados

| Modelo | Parâmetros totais | BPB ↓ | Loss¹ | PPL¹ | Tokens/s² | Pico GPU MiB |
|---|---:|---:|---:|---:|---:|---:|
| Vanilla 16k | 11414016 | 1.3213 | 4.5836 | 97.87 | 137800 | 717.3 |
| MLA conjunta | 11086336 | 1.3357 | 4.6337 | 102.89 | 175824 | 599.8 |
| MTP linear | 19606016 | 1.3620 | 4.7249 | 112.72 | 94876 | 1459.3 |
| Vocabulário 8k | 7318016 | 1.3700 | 4.3165 | 74.93 | 173693 | 395.1 |
| Vocabulário 32k | 19606016 | 1.2905 | 4.7575 | 116.46 | 124776 | 1017.1 |

¹ Loss por token e PPL não são diretamente comparáveis entre 8k, 16k e 32k.

² Tokens/s não representam a mesma quantidade de texto por segundo entre tokenizadores. O baseline de desempenho foi transcrito com o arredondamento da tabela de origem.

![Comparação das extensões](figuras/comparacao_opcionais.png)

- **MLA conjunta:** BPB 1,3357 contra 1,3213 do vanilla. No treino registrado, throughput 27,6% maior e pico GPU 16,4% menor. O decode medido caiu de 291,14 para 255,29 tokens/s, aproximadamente 12,3% menor. Economia de armazenamento do cache não garante decode mais rápido.
- **MTP com cabeças lineares:** BPB 1,3620, throughput menor e pico GPU maior. A supervisão extra não melhorou a validação nesta configuração e neste orçamento. É um resultado negativo do experimento, não uma conclusão geral sobre MTP.
- **Vocabulário:** o 32k apresentou menor BPB entre 8k, 16k e 32k: 1,2905, redução descritiva de 2,33% em relação ao 16k. As dimensões de embeddings/cabeça e a exposição ao texto mudaram; não se trata de uma comparação com parâmetros ou FLOPs iguais.

Uma semente por configuração, sem intervalo de confiança. As diferenças são descritivas das execuções observadas.

## Protocolo

| Item | Valor |
|---|---|
| Ambiente observado | Ubuntu/WSL, Python 3.12.3, PyTorch 2.14.1+cu130 |
| GPU do projeto | NVIDIA GeForce RTX 5060, 8 GB |
| Base | 4 blocos, 4 cabeças, dimensão 256, contexto 256, dropout 0,1 |
| Semente | 42 |
| Lote | 8 sequências |
| Passos | 13.424 |
| Tokens principais por passo | 2.048 |
| Orçamento principal | 27.492.352 tokens por configuração |
| LR | 3e-5 inicial, 3e-4 máximo, 3e-5 mínimo; warmup 1.342 passos e cosine decay |
| Otimizações | FP16 com GradScaler, FlashAttention via SDPA, AdamW fused, torch.compile |
| Inicialização | Do zero; pesos treinados do vanilla não são usados para inicializar as extensões |
| Avaliação | Validação inicial e aproximadamente a cada 10% do treino |
| Teste reservado | Não utilizado; aguarda liberação |

Os testes sintéticos na GPU passaram antes dos treinos. O teste MLA em FP16 comparou cache incremental ao forward completo, com erro máximo registrado de 0,001953125. Os resumos reportam 2 updates AMP ignorados para MLA, 1 para MTP e 2 para cada vocabulário. O orçamento conta lotes consumidos, e não apenas updates efetivos.

## Exposição ao texto no estudo de vocabulário

| Vocabulário | Tokens disponíveis no treino | Janelas disponíveis | Consumidas | Repetidas | Passagens equivalentes pelas janelas |
|---|---:|---:|---:|---:|---:|
| 8k | 30.287.431 | 118.310 | 107.392 | 0 | 0,907717 |
| 16k | 27.492.935 | 107.394 | 107.392 | 0 | 0,999981 |
| 32k | 25.847.382 | 100.966 | 107.392 | 6.426 | 1,063645 |

Para fixar tokens, o 8k consumiu um prefixo de uma permutação das janelas. O 32k consumiu todas as janelas e parte de outra permutação. Não declarar «uma época» para todos os vocabulários. A escolha mantém batch × contexto × passos, mas não mantém bytes, documentos ou FLOPs iguais. Mesmo contexto de 256 tokens cobre quantidades diferentes de texto.

BPEs 8k/32k foram treinados apenas em `train.txt`, com ByteLevel, frequência mínima 2 e separador especial da referência. O 16k é o tokenizador fornecido. A validação é o mesmo texto, com 7.899.671 bytes UTF-8, sem ajuste do tokenizador sobre ela.

## O que foi modificado

### MLA

Compressão conjunta KV: dimensão 256 → latente 64, com reconstrução de K/V no treino e SDPA causal. Na inferência incremental, guarda-se o latente, absorvendo as projeções de K e V no cálculo de atenção/contexto. Mantêm-se posições aprendidas e o limite de 256 tokens.

É uma adaptação didática, não uma reprodução integral do DeepSeek-V2: não implementa RoPE desacoplado, compressão de Q nem kernels especializados. O total caiu para 11.086.336 parâmetros. A análise deve considerar essa diferença.

O payload calculado do cache para 4 camadas, lote 1, contexto 256 e FP16 é 1 MiB no vanilla e 0,125 MiB na MLA, redução teórica de 87,5%. **Este cálculo não é a memória GPU total nem uma medição importada do CSV do computador de execução.** Os anexos permitem confirmar o decode observado; os valores numéricos dos arquivos `cache_bytes.csv` e `cache_latencia.csv`, incluindo pico incremental, ainda devem ser preservados junto à entrega local.

### MTP

Duas cabeças lineares adicionais para t+2/t+3 sobre o mesmo estado causal, com objetivo igual à média das três cross-entropies. Avaliação e geração usam apenas t+1. Não há speculative decoding nem blocos Transformer próprios por horizonte.

São 19.606.016 parâmetros totais e ativos no treino. Na inferência, 11.414.016 entram no caminho de t+1; as cabeças auxiliares continuam armazenadas no checkpoint. Além dos 27.492.352 alvos principais, cada horizonte auxiliar recebeu 27.492.352 rótulos válidos. Mesmo orçamento principal não significa igual supervisão ou custo computacional.

### Vocabulário

Mantém-se o tronco denso e muda-se a dimensão de embeddings e cabeça de saída conforme o vocabulário. Não há weight tying. Use **BPB** como métrica de qualidade entre tokenizadores. A perplexidade 74,93 do 8k não significa qualidade superior à perplexidade 97,87 do 16k.

## Organização deste pacote

| Caminho | Conteúdo |
|---|---|
| `RELATORIO_RESULTADOS_FASE4.md` | Texto de análise e limitações para apoiar a redação do artigo |
| `dados/comparacao_opcionais.csv`, `.json`, `.md` | Comparação final com o vanilla |
| `dados/validacao_extraida_logs.csv` | Pontos de validação impressos nos notebooks; arredondados como nos logs |
| `dados/cache_payload_calculado.csv` | Valores derivados da arquitetura, identificados como cálculo |
| `dados/decode_mla_medido.csv` | Throughput mediano de decode transcrito da execução MLA |
| `dados/proveniencia.json` | Arquivos de origem, hashes dos notebooks e assinaturas de código |
| `resumos/` | Quatro resumos finais extraídos integralmente das saídas |
| `figuras/` | Quatro gráficos consolidados em PNG |
| `evidencias/` | Quatro notebooks executados originais e oito figuras extraídas deles |
| `MANIFESTO_SHA256.csv` | Integridade dos arquivos deste pacote |

A curva MTP extraída do texto pode iniciar depois das outras, pois o notebook foi retomado no passo 4.028. Não foram inventados pontos anteriores; as figuras originais também estão preservadas. A linha tracejada do vanilla é apenas seu BPB final, não uma curva de treino reconstruída.

## Onde colocar no projeto

Extraia esta pasta ao lado de `fase-4-opcionais`, em `/mnt/d/llm-from-scratch/fase-4-consolidada` (ou no diretório equivalente do Windows). Ela é uma pasta de documentação; não substitui os diretórios de resultados.

Preserve no projeto original:

- `fase-4-opcionais/resultados_mla/`;
- `fase-4-opcionais/resultados_mtp/`;
- `fase-4-opcionais/resultados_vocab_8k/`;
- `fase-4-opcionais/resultados_vocab_32k/`;
- `fase-4-opcionais/dados_preparados/`;
- a referência `fase-1/resultados_fase1_wsl_flash/` e `data/`.

Para completar as evidências numéricas de cache na pasta consolidada, copie os CSVs existentes da execução original no terminal WSL, a partir da raiz do projeto:

```bash
cp fase-4-opcionais/resultados_mla/cache_bytes.csv fase-4-consolidada/dados/
cp fase-4-opcionais/resultados_mla/cache_latencia.csv fase-4-consolidada/dados/
```

Os arquivos adicionados depois da extração não constam do manifesto original do pacote. Os números de cache calculados não devem ser substituídos por uma alegação de medição antes de conferir esses CSVs.

## Consultar ou reproduzir

Os notebooks de `evidencias/` são fotografias das execuções, com nomes de upload; não execute diretamente nessa subpasta. Para reproduzir no projeto, utilize uma cópia do notebook correspondente à versão de código da execução, com o nome `gpt_opcionais_fase4.ipynb` na pasta de trabalho original. Arquive os resultados existentes e utilize uma pasta separada para uma repetição independente. Não altere arquivos ou diretórios de retomada para contornar assinaturas.

MLA/MTP foram executados antes da correção de memória; os vocabulários, depois dela. A correção preserva as arquiteturas e o protocolo, troca a tokenização integral pela tokenização em fronteiras de documentos/EOT e limita paralelismo de preparação/compilação. As assinaturas distintas estão em `dados/proveniencia.json`. Nos testes de amostras, os IDs por documento coincidiram com os da tokenização integral. Isso não constitui medição de consumo máximo no corpus completo.

Para um experimento novo ou uma repetição isolada, primeiro use:

```python
EXPERIMENTO = 'vocab_32k'  # ou 'mla', 'mtp', 'vocab_8k'
EXECUTAR_TREINO = False
EXECUTAR_VERIFICACOES_GPU = True
GERAR_DIAGNOSTICOS_FINAIS = True
PASSOS_NESTA_SESSAO = None
ADMITIR_REPETICAO_VOCAB = True
```

Selecione o kernel **LLM - WSL CUDA**, Python `/home/lucas/ambientes/llm/bin/python`, reinicie e execute em ordem. Após os testes, habilite `EXECUTAR_TREINO=True` e desabilite as verificações GPU. O notebook retomará um checkpoint compatível, caso exista; não se deve chamar isso de nova execução independente.

A preparação integral inicial esgotou a RAM e o swap do WSL. Os treinos de vocabulário concluídos utilizaram a versão de preparação por documento. Aumentar swap ajuda a evitar encerramento, mas não acelera a preparação.

Esta consolidação **não acrescenta uma interface de reprodução de cada treino por um único comando**. Essa exigência, `evaluate.py`, artigo SBC e apresentação pertencem à entrega geral e precisam ser conferidos separadamente. Os CSVs e gráficos deste pacote são resultados das execuções, não substituem os checkpoints nem os scripts de avaliação.

## Limitações e conclusões permitidas

1. Uma execução por configuração e semente 42; sem teste de significância ou estimativa da variabilidade.
2. GPU RTX 5060 local: não apresentar os tempos como resultados de uma T4.
3. Mesmo orçamento principal, mas parâmetros, supervisão auxiliar, bytes e custo de computação variam.
4. As variantes MLA/MTP são simplificações explicitadas; conclusões limitadas a essas implementações.
5. Throughput e pico de treino podem incluir efeitos de aquecimento/compilação e sessões. Não são um microbenchmark isolado de cada componente. O baseline de desempenho disponível na tabela está arredondado.
6. Tempo de parede vem dos contadores do treino: não inferir duração total de preparação, treinamento do BPE, pausas humanas ou análises posteriores.
7. Amostras continuam repetitivas, sobretudo em geração gulosa. Métricas melhores não demonstram boa factualidade, qualidade de citações ou capacidade de seguir instruções.
8. Sem teste reservado nem evidência de generalização para outros corpora/escalas.

## Referências

- DeepSeek-AI. [DeepSeek-V2](https://arxiv.org/abs/2405.04434). Base conceitual da compressão KV; implementação aqui simplificada.
- Gloeckle et al. [Better & Faster Large Language Models via Multi-token Prediction](https://arxiv.org/abs/2404.19737). Referência do objetivo com horizontes futuros; aqui cabeças lineares.
- Sebastian Raschka. [LLMs-from-scratch](https://github.com/rasbt/LLMs-from-scratch). Código-base e materiais bônus indicados na disciplina.
- Enunciado da Atividade 1: orçamento, métricas, prompts e extensões opcionais.

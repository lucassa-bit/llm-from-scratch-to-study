# Fase 1 — GPT vanilla

## Objetivo e conclusões da fase

Construir e treinar o GPT vanilla do zero, medir as quatro otimizações e estabelecer a referência para as variantes.

**Conclusões desta rodada:** o treino completou **27.492.352 tokens**, com BPB **1,321309**. No benchmark, o pipeline completo alcançou **2,32×** o throughput do baseline e reduziu o pico de memória alocada em **25,1%**. FlashAttention foi observado nas passagens perfiladas.

O modelo foi inicializado e treinado do zero. Esta execução usa uma configuração pequena da arquitetura estudada no livro; não corresponde ao GPT-2 de 124 milhões de parâmetros nem utiliza seus pesos pré-treinados.

## Organização dos arquivos

| **Caminho relativo**                              | **Conteúdo**                                                |
| ------------------------------------------------- | ----------------------------------------------------------- |
| gpt_vanilla_fase1.ipynb                           | Construção, verificações, treino, avaliação e geração       |
| benchmark_fase1_wsl_flash/benchmark.csv           | Medições das otimizações e operadores de atenção observados |
| benchmark_fase1_wsl_flash/ambiente_benchmark.json | Ambiente e protocolo do benchmark                           |
| resultados_fase1_wsl_flash/gpt_corpus.pt          | Checkpoint final, incluindo estados para retomada           |
| resultados_fase1_wsl_flash/gpt_corpus_melhor.pt   | Checkpoint com melhor loss de validação                     |
| resultados_fase1_wsl_flash/resumo.json            | Métricas finais, orçamento e hashes                         |
| resultados_fase1_wsl_flash/performance.csv        | Progresso do treinamento                                    |
| resultados_fase1_wsl_flash/validacao.csv          | Avaliações durante o treinamento                            |
| resultados_fase1_wsl_flash/historico.png          | Curvas registradas no treino                                |
| resultados_fase1_wsl_flash/geracao.txt            | Exemplo de geração                                          |
| resultados_fase1_wsl_flash/geracao_avaliacao.txt  | Gerações para comparação qualitativa                        |
| resultados_fase1_wsl_flash/amostras_oficiais.json | Amostras estruturadas de geração                            |

## Dados, tokenizador e referência

A pasta `data` deve estar no mesmo diretório do notebook ou no diretório imediatamente acima. Ela deve conter:

- `tokenizer.json`: tokenizador de referência de 16k fornecido para a atividade;
- `train.txt`: corpus de treinamento;
- `val.txt`: corpus de validação;
- `test.txt`: somente quando disponibilizado e autorizado para avaliação.

Os dados e o tokenizador não estão incluídos no pacote isolado da fase 1. O tokenizador de referência está em `data/tokenizer.json` no repositório. Os arquivos complementares são distribuídos na [pasta do Google Drive](https://drive.google.com/drive/folders/1reauX7LgtiufapgeYf9qsxkKj0AQcMZj). Copie seu conteúdo para a raiz do projeto, preservando os caminhos relativos, e confira se os checkpoints baixados correspondem aos hashes desta rodada: a pasta externa pode conter arquivos de uma execução anterior. Os dados originais também são fornecidos pelos materiais da disciplina. Não substitua o tokenizador nem treine outro para usar os checkpoints desta execução: os IDs dos tokens precisam permanecer os mesmos.

O notebook cria `tokens_cache_fase1.pt` em `data` para reutilizar os tokens. O cache é intermediário e pode ser reconstruído. Para reproduzir as métricas, preserve os arquivos originais e leia os textos completos (`limite_caracteres = -1`).

## Modelo e alterações de arquitetura

A configuração usa atenção causal, embeddings de token e posição aprendida, normalização LayerNorm e FFNs GELU. Esta fase estabelece a arquitetura de referência.

| **Item**                        | **Valor**    |
| ------------------------------- | ------------ |
| Vocabulário                     | 16.000       |
| Contexto                        | 256 tokens   |
| Dimensão dos embeddings         | 256          |
| Cabeças de atenção por bloco    | 4            |
| Blocos Transformer              | 4            |
| Dropout                         | 0,1          |
| Parâmetros totais               | 11.414.016   |

## Protocolo experimental

| **Item**                        | **Valor**    |
| ------------------------------- | ------------ |
| Lote                            | 8 sequências |
| Tokens por passo                | 2.048        |
| Passos planejados e processados | 13.424       |
| Tokens processados              | 27.492.352   |
| Épocas concluídas               | 1            |

A época desta execução usa janelas sem sobreposição de contexto 256 e apenas lotes completos. O total processado pode, portanto, ser menor que o total de tokens disponível no arquivo.

A semente desta série é 42. Os melhores pesos são selecionados pela loss de validação; o teste reservado permanece desativado. O orçamento é de uma época planejada, sem repetição para acrescentar tokens.

## Ambiente e verificações do pipeline

| **Componente**      | **Configuração**                  |
| ------------------- | --------------------------------- |
| Sistema de execução | Ubuntu 24.04 pelo WSL2 no Windows |
| Python              | 3.12.3                            |
| PyTorch             | 2.14.1+cu130                      |
| CUDA do PyTorch     | 13.0                              |
| GPU                 | NVIDIA GeForce RTX 5060, 8 GB     |
| Kernel do notebook  | LLM - WSL CUDA                    |

A compilação Windows testada não incluía FlashAttention. A execução final foi realizada no Linux pelo WSL2, onde a verificação de um passo de treino e o profiler do benchmark registraram operadores FlashAttention no forward e no backward.

### Otimizações utilizadas

1. **Precisão mista FP16 com GradScaler:** autocast no cálculo do modelo e escalonamento dos gradientes.
2. **FlashAttention via scaled_dot_product_attention:** atenção causal com dropout de treino; o dropout recebe zero em avaliação.
3. **AdamW fused:** atualização fundida do otimizador na GPU.
4. **torch.compile:** compilação do modelo para otimização da execução.

No treino final, AMP, SDPA, AdamW fused e compile estavam habilitados. O profiler confirmou operadores FlashAttention em todas as repetições das etapas SDPA do benchmark, inclusive na etapa compilada.

### Verificação do FlashAttention

Depois da loss de exemplo e do gráfico de learning rate, o notebook verifica um passo de treino em um modelo separado, com a mesma arquitetura e um lote real de 8 × 256 tokens. O passo inclui forward, backward e atualização do otimizador. O profiler observa a seleção automática do SDPA, sem forçar o backend Flash.

A verificação preserva o estado do modelo oficial e restaura os estados aleatórios de Python, CPU e CUDA. Se FlashAttention não for observado, a célula gera um erro para que a configuração seja conferida antes de continuar. Esta checagem também executa ao consultar o notebook com o treino desativado e requer CUDA.

Na execução congelada, foram registrados:

```text
aten::_flash_attention_forward
aten::_flash_attention_backward
aten::_scaled_dot_product_flash_attention
aten::_scaled_dot_product_flash_attention_backward
```

Essa verificação usa o modelo sem `torch.compile`. O benchmark seguinte registra o backend também na etapa compilada. Esses registros demonstram uso nas passagens perfiladas; não constituem perfilamento de todos os passos do treino completo.

## Como consultar, executar e retomar

### Avaliação independente pelo terminal

O avaliador da raiz foi conferido na validação completa em CUDA/FP16/FlashAttention. Todas as configurações desta fase passaram na comparação com os resumos, dentro da tolerância absoluta de `1e-4` BPB, sem retreino.

Execute a partir da raiz do projeto:

```bash
python evaluate.py --model vanilla --split val --device cuda --check-reference
```

A avaliação usa o tokenizador correspondente a cada checkpoint. O teste reservado permanece separado e não foi avaliado.

Consulte a [conferência geral](../tests/README.md) e as [evidências em JSON](../avaliacoes/val_20261215T080824_084156Z/resultados.json). Os valores das tabelas desta fase continuam sendo os resumos congelados.

### Treino pelo terminal

A partir da raiz do projeto, no ambiente CUDA com FlashAttention:

```bash
python train.py --experiment vanilla --dry-run                      # confere arquivos e pasta
python train.py --experiment vanilla                                # novo treino em execucoes/vanilla/
python train.py --experiment vanilla --output-dir execucoes/vanilla-rep2
python train.py --experiment vanilla --max-steps-session 2000       # sessão curta
python train.py --experiment vanilla --resume                       # retoma a mesma pasta
```

Arquivos necessários: `data/tokenizer.json`, `data/train.txt` e `data/val.txt`. O cache `data/tokens_cache_fase1.pt` é reutilizado quando compatível. Se não for, é recriado a partir dos textos.

O comando segue as células de treino desta fase:

- semente 42, lote 8, contexto 256 e uma época planejada de 13.424 passos;
- janelas sem sobreposição, em ordem sorteada com a semente;
- AdamW com weight decay somente em matrizes, warmup de 10% e cosseno;
- validação inicial e a cada 10%, com checkpoint a cada 500 passos.

Ao concluir, grava as gerações, `resumo.json` e os hashes. O benchmark e a sondagem de operadores pelo profiler não são executados.

A pasta oficial `resultados_fase1_wsl_flash/` nunca recebe um novo treino; `--resume` nela apenas informa que o orçamento está completo. As regras de saída, retomada, `--max-steps-session` e as limitações estão no [README geral](../README.md#treino-pelo-terminal).

### Preparar o ambiente

Se necessário, instale o Ubuntu pelo PowerShell como administrador e conclua a criação do usuário Linux:

```powershell
wsl --install -d Ubuntu-24.04
```

Reinicie o Windows se solicitado. No terminal Ubuntu, confira o acesso à GPU:

```
/usr/lib/wsl/lib/nvidia-smi
```

O WSL utiliza o driver NVIDIA instalado no Windows. Não instale um driver de vídeo NVIDIA Linux dentro do WSL.

No Ubuntu, crie o ambiente e instale as dependências:

```
sudo apt update
sudo apt install -y python3-venv python3-pip build-essential
mkdir -p ~/ambientes
python3 -m venv ~/ambientes/llm
source ~/ambientes/llm/bin/activate
python -m pip install --upgrade pip
python -m pip install torch==2.14.1 --index-url https://download.pytorch.org/whl/cu130
python -m pip install numpy matplotlib tokenizers ipykernel jupyter_client
python -m ipykernel install --user --name llm-wsl --display-name "LLM - WSL CUDA"
```

As mesmas dependências, com `pyarrow` da fase 2, estão em `requirements.txt` na raiz: `python -m pip install -r requirements.txt`.

No VS Code do Windows, instale a extensão WSL da Microsoft. Use **WSL: Connect to WSL using Distro...**, selecione `Ubuntu-24.04` e abra a pasta do projeto (por exemplo, `/mnt/d/llm-from-scratch`). Instale as extensões Python e Jupyter na janela WSL e selecione o kernel **LLM - WSL CUDA**, associado ao interpretador `~/ambientes/llm/bin/python` do seu usuário Linux.

Confira em uma célula:

```
import sys
import torch

print("Python:", sys.executable)
print("PyTorch:", torch.__version__)
print("CUDA:", torch.cuda.is_available())
print("FlashAttention compilado:", torch.backends.cuda.is_flash_attention_available())
```

A disponibilidade compilada é uma verificação inicial. O uso observado é demonstrado pelos operadores da verificação anterior ao treino e pelos registros em `benchmark.csv`.

### Consultar os resultados concluídos

Para carregar os checkpoints e executar as verificações, a avaliação e as gerações, mantenha na configuração central:

```
MODO_DEMONSTRACAO = False
EXECUTAR_TREINO = False
EXECUTAR_BENCHMARK = False
AVALIAR_TESTE = False
use_contexto = True
```

Mantenha a pasta de saída `resultados_fase1_wsl_flash`. Reinicie o kernel e execute as células em ordem. O treino completo não é repetido com esses controles. Os dados originais continuam necessários para a avaliação de validação.

O benchmark desativado não redesenha sua tabela automaticamente; consulte os resultados salvos no CSV e a tabela deste README.

### Novo treino, benchmark e retomada

Para repetir o benchmark, escolha uma pasta de benchmark nova e ative `EXECUTAR_BENCHMARK=True`, mantendo o treino desativado. A função recusa sobrescrever um `benchmark.csv` existente. Confirme os operadores FlashAttention antes de interpretar os resultados.

Para realizar outro treino do zero, escolha uma **nova pasta de saída**, mantenha as quatro otimizações habilitadas e ative `EXECUTAR_TREINO=True`. Esta implementação planeja uma época por execução. Não altere corpus, arquitetura, contexto, lote ou código ao retomar um checkpoint. Para retomar uma execução interrompida, use a mesma pasta e `use_contexto=True`.

Os resultados entregues já estão concluídos e não exigem novo treinamento. Depois de qualquer execução autorizada, retorne os controles de treino e benchmark para `False` antes de distribuir o notebook.

## Resultados de qualidade

| **Métrica** | **Valor** |
|---|---:|
| Tokens processados | 27.492.352 |
| Loss de validação do melhor checkpoint | 4,583627 |
| Perplexidade de validação | 97,868723 |
| Bits por byte (BPB) de validação | 1,321309 |
| Tokens avaliados na validação | 1.578.445 |

O melhor checkpoint alcançou BPB **1,321309**, estabelecendo a referência desta série.

O histórico conjunto permite acompanhar treino e validação ao longo do orçamento.

![Histórico do treino e da validação do vanilla](resultados_fase1_wsl_flash/historico.png)

**Leitura:** consulte as métricas consolidadas acima para o resultado final; os logs correspondentes estão em `performance.csv` e `validacao.csv`.

## Resultados de eficiência

| **Métrica** | **Valor** |
|---|---:|
| Tokens processados | 27.492.352 |
| Tempo acumulado de treino | 173,68 s |
| Tempo de parede do ciclo registrado | 311,93 s |
| Tokens/s de treino | 158.295,77 |
| Pico de memória alocada do treino | 605,25 MiB |
| Atualizações ignoradas pelo AMP | 3 |

O tempo de parede é o registrado no ciclo de treinamento, não o tempo de toda a sessão do notebook. A velocidade e a memória do treino completo têm um escopo diferente do benchmark curto; para a comparação antes/depois, utilize exclusivamente os números do benchmark.

## Análises específicas da fase

### Benchmark das quatro otimizações

Protocolo: 200 passos medidos por etapa, aquecimento configurado de 10 passos e uma sondagem adicional com profiler fora da medição. Foram realizadas três repetições, alternando a ordem das etapas. Cada etapa utiliza o mesmo lote real residente na GPU, repetido; tokenização e leitura de arquivos ficam fora da região medida. O primeiro passo, incluindo eventual compilação, é registrado separadamente.

Os valores abaixo são medianas das três repetições. A memória corresponde ao pico **alocado** pelo PyTorch em MiB; o CSV também registra o pico reservado.

| **Configuração cumulativa** | **Tokens/s** | **Pico alocado (MiB)** |
|---|---:|---:|
| FP32, atenção manual | 64.543 | 864,63 |
| + FP16 com GradScaler | 54.776 | 748,88 |
| + FlashAttention via SDPA | 62.269 | 692,82 |
| + AdamW fused | 83.949 | 692,85 |
| + torch.compile | 149.973 | 647,85 |

O pipeline completo obteve **2,32 vezes o throughput do baseline** e **25,1% de redução no pico de memória alocada**. FP16 isoladamente reduziu a memória, mas ficou mais lento nesta medição. Esses números descrevem o hardware e o protocolo testados; não representam uma garantia para outras configurações.

As 15 medições concluíram com `status=ok`. Nas nove medições com SDPA, `flash_observado=True`; nas etapas de atenção manual, o valor é `False`, como esperado.

## Amostras de geração

As gerações reproduzem padrões de escrita acadêmica do corpus, mas apresentam repetição, inconsistências e baixa continuidade temática. São evidências qualitativas do comportamento do modelo; não demonstram qualidade equivalente à de modelos de conversação. A avaliação de teste permanece desativada. As gerações oficiais estão em `amostras_oficiais.json`, com os prompts “Nos últimos anos,”, “Este trabalho tem como objetivo” e “No contexto brasileiro,”.

Consulte [as gerações em texto](resultados_fase1_wsl_flash/geracao_avaliacao.txt) e [as amostras estruturadas](resultados_fase1_wsl_flash/amostras_oficiais.json).

## Integridade e checkpoints

Os dois arquivos de pesos do pacote congelado foram verificados por SHA-256 e correspondem ao `resumo.json`:

```text
gpt_corpus.pt
73390ec0bf18f7ce12265c4fe736ab472f9eb8872c6eb7203a67c646cf48435e

gpt_corpus_melhor.pt
0b927a4084ead457c25d142710cf30c52f735af0be0e14e3021e1259b73db539
```

Esses caminhos são relativos a `resultados_fase1_wsl_flash/`. O arquivo `gpt_corpus.pt` guarda o estado final para retomada; `gpt_corpus_melhor.pt` é a referência selecionada por validação. Ambos chegaram ao passo 13.424 nesta rodada.

A assinatura das 24 células marcadas com a tag `implementacao` foi recalculada a partir do notebook entregue e corresponde à assinatura armazenada nos dois checkpoints:

```text
08f9a1e4de2c5de6107f30a4a2f01ff6650df7e2ee0af8eaa96cd296a143d403
```

Essa assinatura cobre as células marcadas, não o arquivo inteiro do notebook. Preserve o notebook executado junto dos checkpoints e logs. Para consultar o resultado, desative os controles de treino/benchmark; para modificar funções ou realizar novos experimentos, trabalhe em uma cópia separada.

Para conferir um peso baixado, execute a partir da pasta `fase-1`:

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath "resultados_fase1_wsl_flash/gpt_corpus_melhor.pt"
```

No Ubuntu/WSL:

```bash
sha256sum resultados_fase1_wsl_flash/gpt_corpus_melhor.pt
```

Compare o resultado com os 64 caracteres acima, desconsiderando maiúsculas/minúsculas. O caminho oficial do vanilla desta série é `fase-1/resultados_fase1_wsl_flash/`; os pesos antigos em `data/` não são a referência desta rodada.

## Limitações e situação da entrega

Os resultados se restringem a uma semente, modelo pequeno, contexto 256 e corpus acadêmico específico. O benchmark repete um lote residente na GPU e não mede preparação dos dados nem toda a sessão. Ganhos medidos não garantem o mesmo comportamento em outro ambiente.

**Situação:** treino e benchmark concluídos; checkpoints e logs congelados. As fases 2, 3 e 4 desta série também foram concluídas.

Esta rodada é a referência para comparar os dois MoEs da nova série. Preserve corpus, tokenizador 16k, contexto, lote, orçamento, semente e cronograma de learning rate. Os MoEs são inicializados do zero; o checkpoint vanilla serve para avaliação e comparação, não para inicializar seus especialistas. Em uma repetição independente, comece cada nova execução em uma pasta sem checkpoints de rodadas anteriores e preserve os resultados antigos separadamente.

O avaliador `evaluate.py` está implementado e sua conferência em CUDA foi aprovada. O treino também está disponível por `train.py`, verificado em CPU com modelos pequenos; a retomada com `torch.compile`, FP16 e FlashAttention em GPU ainda não foi conferida pelo comando. O fechamento geral ainda inclui o alinhamento do artigo e da apresentação e a conferência da distribuição dos pesos. O teste reservado será avaliado quando liberado, usando os checkpoints registrados, sem retreino ou seleção pelo teste.

## Referências

- Livro-base da disciplina: Sebastian Raschka, *Build a Large Language Model (From Scratch)*.
- Material bônus indicado no enunciado: *PyTorch Performance Tips for Faster LLM Training*.

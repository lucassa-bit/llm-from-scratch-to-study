# GPT vanilla — fase 1: treino otimizado

Implementação didática de um Transformer causal para previsão do próximo token, com tokenizador de referência de 16.000 tokens e treinamento otimizado em GPU. O notebook mantém a organização **Funções → Classes → Implementação**.

O modelo foi inicializado e treinado do zero. Esta execução usa uma configuração pequena da arquitetura estudada no livro; não corresponde ao GPT-2 de 124 milhões de parâmetros nem utiliza seus pesos pré-treinados.

## Arquivos e organização

Mantenha este README, o notebook e as duas pastas de resultados no mesmo diretório. Esse diretório pode ser a pasta `fase 1` do projeto.

| Caminho relativo | Conteúdo |
| --- | --- |
| `gpt_vanilla_fase1.ipynb` | Construção, verificações, treino, avaliação e geração |
| `benchmark_fase1_wsl_flash/benchmark.csv` | Medições das otimizações e operadores de atenção observados |
| `benchmark_fase1_wsl_flash/ambiente_benchmark.json` | Ambiente e protocolo do benchmark |
| `resultados_fase1_wsl_flash/gpt_corpus.pt` | Checkpoint final, incluindo estados para retomada |
| `resultados_fase1_wsl_flash/gpt_corpus_melhor.pt` | Checkpoint com melhor loss de validação |
| `resultados_fase1_wsl_flash/resumo.json` | Métricas finais, orçamento e hashes |
| `resultados_fase1_wsl_flash/performance.csv` | Progresso do treinamento |
| `resultados_fase1_wsl_flash/validacao.csv` | Avaliações durante o treinamento |
| `resultados_fase1_wsl_flash/historico.png` | Curvas registradas no treino |
| `resultados_fase1_wsl_flash/geracao.txt` | Exemplo de geração |
| `resultados_fase1_wsl_flash/geracao_avaliacao.txt` | Gerações para comparação qualitativa |
| `resultados_fase1_wsl_flash/amostras_oficiais.json` | Amostras estruturadas de geração |

Use o nome exato `gpt_vanilla_fase1.ipynb`, pois ele é usado na localização do notebook e na assinatura do código.

## Dados e tokenizador

A pasta `data` deve estar no mesmo diretório do notebook ou no diretório imediatamente acima. Ela deve conter:

- `tokenizer.json`: tokenizador de referência de 16k fornecido para a atividade;
- `train.txt`: corpus de treinamento;
- `val.txt`: corpus de validação;
- `test.txt`: somente quando disponibilizado e autorizado para avaliação.

Os dados e o tokenizador não estão incluídos no pacote de resultados conferido. Obtenha os arquivos originais pelos materiais da disciplina. Não substitua o tokenizador nem treine outro para usar os checkpoints desta execução: os IDs dos tokens precisam permanecer os mesmos.

O notebook cria `tokens_cache_fase1.pt` em `data` para reutilizar os tokens. O cache é intermediário e pode ser reconstruído. Para reproduzir as métricas, preserve os arquivos originais e leia os textos completos (`limite_caracteres = -1`).

## Ambiente validado

| Componente | Configuração |
| --- | --- |
| Sistema de execução | Ubuntu 24.04 pelo WSL2 no Windows |
| Python | 3.12.3 |
| PyTorch | 2.14.1+cu130 |
| CUDA do PyTorch | 13.0 |
| GPU | NVIDIA GeForce RTX 5060, 8 GB |
| Kernel do notebook | LLM - WSL CUDA |

A compilação Windows testada não incluía FlashAttention. A execução final foi realizada no Linux pelo WSL2, onde o teste explícito de forward/backward e o profiler do benchmark confirmaram seu funcionamento.

## Preparar o ambiente

Se necessário, instale o Ubuntu pelo PowerShell como administrador e conclua a criação do usuário Linux:

```powershell
wsl --install -d Ubuntu-24.04
```

Reinicie o Windows se solicitado. No terminal Ubuntu, confira o acesso à GPU:

```bash
/usr/lib/wsl/lib/nvidia-smi
```

O WSL utiliza o driver NVIDIA instalado no Windows. Não instale um driver de vídeo NVIDIA Linux dentro do WSL.

No Ubuntu, crie o ambiente e instale as dependências:

```bash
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

As versões das dependências auxiliares não foram fixadas neste README; o ambiente principal e a versão do PyTorch utilizados estão registrados acima.

No VS Code do Windows, instale a extensão WSL da Microsoft. Use **WSL: Connect to WSL using Distro...**, selecione `Ubuntu-24.04` e abra a pasta do projeto (por exemplo, `/mnt/d/llm-from-scratch`). Instale as extensões Python e Jupyter na janela WSL e selecione o kernel **LLM - WSL CUDA**, associado a `/home/lucas/ambientes/llm/bin/python`.

Confira em uma célula:

```python
import sys
import torch

print("Python:", sys.executable)
print("PyTorch:", torch.__version__)
print("CUDA:", torch.cuda.is_available())
print("FlashAttention compilado:", torch.backends.cuda.is_flash_attention_available())
```

A disponibilidade compilada é uma verificação inicial. A evidência de execução no modelo está nos operadores registrados em `benchmark.csv`.

## Consultar a entrega existente

Para carregar os checkpoints e executar as verificações, a avaliação e as gerações, mantenha na configuração central:

```python
MODO_DEMONSTRACAO = False
EXECUTAR_TREINO = False
EXECUTAR_BENCHMARK = False
AVALIAR_TESTE = False
use_contexto = True
```

Mantenha a pasta de saída `resultados_fase1_wsl_flash`. Reinicie o kernel e execute as células em ordem. O treino completo não é repetido com esses controles. Os dados originais continuam necessários para a avaliação de validação.

O benchmark desativado não redesenha sua tabela automaticamente; consulte os resultados salvos no CSV e a tabela deste README.

## Modelo e orçamento desta execução

| Item | Valor |
| --- | ---: |
| Vocabulário | 16.000 |
| Contexto | 256 tokens |
| Dimensão dos embeddings | 256 |
| Cabeças de atenção por bloco | 4 |
| Blocos Transformer | 4 |
| Dropout | 0,1 |
| Parâmetros totais | 11.414.016 |
| Lote | 8 sequências |
| Tokens por passo | 2.048 |
| Passos planejados e processados | 13.424 |
| Tokens processados | 27.492.352 |
| Épocas concluídas | 1 |

A época desta execução usa janelas sem sobreposição de contexto 256 e apenas lotes completos. O total processado pode, portanto, ser menor que o total de tokens disponível no arquivo.

## Quatro otimizações

1. **Precisão mista FP16 com GradScaler:** autocast no cálculo do modelo e escalonamento dos gradientes.
2. **FlashAttention via scaled_dot_product_attention:** atenção causal com dropout de treino; o dropout recebe zero em avaliação.
3. **AdamW fused:** atualização fundida do otimizador na GPU.
4. **torch.compile:** compilação do modelo para otimização da execução.

No treino final, AMP, SDPA, AdamW fused e compile estavam habilitados. O profiler confirmou operadores FlashAttention em todas as repetições das etapas SDPA do benchmark, inclusive na etapa compilada.

## Benchmark: antes e depois

Protocolo: 200 passos medidos por etapa, aquecimento configurado de 10 passos e uma sondagem adicional com profiler fora da medição. Foram realizadas três repetições, alternando a ordem das etapas. Cada etapa utiliza o mesmo lote real residente na GPU, repetido; tokenização e leitura de arquivos ficam fora da região medida. O primeiro passo, incluindo eventual compilação, é registrado separadamente.

Os valores abaixo são medianas das três repetições. A memória corresponde ao pico **alocado** pelo PyTorch em MiB; o CSV também registra o pico reservado.

| Configuração cumulativa | Tokens/s | Pico alocado (MiB) |
| --- | ---: | ---: |
| FP32, atenção manual | 54.722 | 990,6 |
| + FP16 com GradScaler | 51.787 | 811,3 |
| + FlashAttention via SDPA | 60.234 | 755,4 |
| + AdamW fused | 80.336 | 755,4 |
| + torch.compile | 133.900 | 710,3 |

O pipeline completo obteve **2,45 vezes a velocidade do baseline** e **28,3% de redução no pico de memória alocada**. FP16 isoladamente reduziu a memória, mas ficou mais lento nesta medição. Esses números descrevem o hardware e o protocolo testados; não representam uma garantia para outras configurações.

As 15 medições concluíram com `status=ok`. Nas nove medições com SDPA, `flash_observado=True`; nas etapas de atenção manual, o valor é `False`, como esperado.

## Resultado do treinamento completo

| Métrica | Valor |
| --- | ---: |
| Tokens processados | 27.492.352 |
| Loss de validação do melhor checkpoint | 4,583599 |
| Perplexidade de validação | 97,865957 |
| Bits por byte (BPB) de validação | 1,321300 |
| Tokens avaliados na validação | 1.578.445 |
| Tempo acumulado de treino | 199,51 s |
| Tempo de parede do ciclo registrado | 331,26 s |
| Tokens/s de treino | 137.799,57 |
| Pico de memória alocada do treino | 717,29 MiB |
| Atualizações ignoradas pelo AMP | 3 |

O tempo de parede é o registrado no ciclo de treinamento, não o tempo de toda a sessão do notebook. A velocidade e a memória do treino completo têm um escopo diferente do benchmark curto; para a comparação antes/depois, utilize exclusivamente os números do benchmark.

As gerações reproduzem padrões de escrita acadêmica do corpus, mas apresentam repetição, inconsistências e baixa continuidade temática. São evidências qualitativas do comportamento do modelo; não demonstram qualidade equivalente à de modelos de conversação. A avaliação de teste permanece desativada.

## Repetir o benchmark ou realizar novo treino

Para repetir o benchmark, escolha uma pasta de benchmark nova e ative `EXECUTAR_BENCHMARK=True`, mantendo o treino desativado. A função recusa sobrescrever um `benchmark.csv` existente. Confirme os operadores FlashAttention antes de interpretar os resultados.

Para realizar outro treino do zero, escolha uma **nova pasta de saída**, mantenha as quatro otimizações habilitadas e ative `EXECUTAR_TREINO=True`. Esta implementação planeja uma época por execução. Não altere corpus, arquitetura, contexto, lote ou código ao retomar um checkpoint. Para retomar uma execução interrompida, use a mesma pasta e `use_contexto=True`.

Os resultados entregues já estão concluídos e não exigem novo treinamento. Depois de qualquer execução autorizada, retorne os controles de treino e benchmark para `False` antes de distribuir o notebook.

## Integridade dos checkpoints

Os hashes SHA-256 dos arquivos presentes no pacote foram conferidos contra o resumo:

```text
gpt_corpus.pt
0d3cf770df8388343d10ef1299f6c25cb99071a7c02b13e04bb2aa1b8603cc0c

gpt_corpus_melhor.pt
c2e9fc93e007594ba53a073e43b13b38b53d7efd1e774538b5417bb6ea03ed67
```

## Referências

- Livro-base da disciplina: Sebastian Raschka, *Build a Large Language Model (From Scratch)*.
- Material bônus indicado no enunciado: *PyTorch Performance Tips for Faster LLM Training*.
- As métricas e a configuração deste documento foram extraídas do notebook executado e dos arquivos de resultados desta entrega.

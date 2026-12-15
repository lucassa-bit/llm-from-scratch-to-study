# Verificação do avaliador independente

## O que foi verificado

- **14 testes automatizados aprovados em CPU**, incluindo avaliação integrada das oito configurações em modelos pequenos.
- Cobertura de todos os alvos após o primeiro token, inclusive a cauda com padding ignorado.
- Loss e perplexidade contra uma distribuição uniforme conhecida; BPB contra a NLL e os bytes reais do texto UTF-8.
- Reconstrução e carregamento estrito de `state_dict`, forward causal e equivalência após salvar/carregar.
- Exclusão da loss auxiliar MoE e das cabeças auxiliares MTP da métrica principal, pelas saídas utilizadas na avaliação.
- Rejeição de checkpoint com hash incorreto antes da desserialização, de tokenizador incompatível, de texto de validação alterado e de configuração divergente do resumo.
- Tokenização por fronteiras especiais equivalente à tokenização integral em uma amostra com Unicode e CRLF.
- Saídas JSON/CSV, comparação da referência, retorno de erro quando a tolerância é excedida, relatório de falhas parciais e proteção contra sobrescrever uma saída existente.

As classes base foram comparadas por AST entre os quatro notebooks e são equivalentes. O módulo `llm_eval/models.py` contém as definições extraídas, com as extensões de cada fase; não executa células dos notebooks. As assinaturas por classe estão em `llm_eval/proveniencia.json`. Elas identificam os trechos extraídos e não substituem as assinaturas de implementação dos notebooks.

## Pesos oficiais disponíveis localmente

Foi conferido SHA-256, configuração, carregamento estrito dos pesos e um forward FP32 finito em CPU nos melhores checkpoints de:

| Modelo | Parâmetros carregados |
|---|---:|
| RMSNorm + SwiGLU | 11.414.104 |
| MLA | 11.086.336 |
| MTP | 19.606.016 |
| BPE 8k | 7.318.016 |
| BPE 32k | 19.606.016 |

Os tokenizadores embutidos dos quatro opcionais tiveram suas assinaturas verificadas. Os pesos vanilla e dos dois MoEs não estavam no espaço local dessa implementação; seus formatos e classes foram conferidos nos notebooks finais e exercitados com checkpoints pequenos nos testes.

## Ambiente dos testes do avaliador

Python 3.12, PyTorch `2.15.0+cpu` e tokenizers `0.23.3`. Esse ambiente de teste é diferente do ambiente CUDA/FP16 registrado nos treinos. Não foram executados novos treinos.

## Conferência concluída no ambiente da série

**Conferência CUDA concluída em 15/12/2026:** oito melhores checkpoints avaliados, nenhum erro e todas as referências aprovadas. A maior diferença absoluta foi **0,000001114 BPB**, abaixo da tolerância de **0,0001 BPB**.

A execução foi realizada pelo autor no ambiente do projeto e os JSON/CSV enviados foram conferidos. O comando foi:

```bash
python evaluate.py --all --split val --device cuda --check-reference
```

| Item | Registro da execução |
|---|---|
| Ambiente | Ubuntu/WSL2, CUDA |
| PyTorch | `2.14.1+cu130` |
| tokenizers | `0.23.3` |
| Precisão / backend | FP16 / FlashAttention |
| Contexto / lote | 256 / 8 |
| Texto de validação | 7.899.671 bytes UTF-8 |
| Tokenização | Por documentos, preservando as fronteiras especiais |
| Referências aprovadas | 8 de 8 |
| Erros reportados | 0 |
| Tolerância absoluta de BPB | 0,0001 |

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

O relatório registra os hashes dos oito checkpoints e dos respectivos tokenizadores. Todos os modelos utilizaram o mesmo texto de validação, identificado pelo SHA-256:

```text
2e279e918acee2790903a1c9a30ba862713a9fe624cd2fe330bd2d78bfb749af
```

O número de alvos foi 1.578.445 nos seis modelos com BPE 16k, 1.737.863 no BPE 8k e 1.485.314 no BPE 32k. A diferença decorre da tokenização; o denominador em bytes é o mesmo. NLL, loss, BPB e consistência entre JSON/CSV foram conferidos.

As pequenas diferenças observadas são compatíveis com diferenças numéricas de execução; a conferência demonstra correspondência dentro da tolerância, sem exigir identidade bit a bit das métricas. Não houve alteração dos resultados congelados nem novos treinos.

### Evidências versionadas

- [JSON completo](avaliacoes/val_20261215T080824_084156Z/resultados.json).
- [CSV da conferência](avaliacoes/val_20261215T080824_084156Z/resultados.csv).

A pasta `avaliacoes/val_20261215T080824_084156Z/` é o registro da avaliação completa. O arquivo enviado também continha uma avaliação anterior apenas do vanilla no Windows, com backend matemático; esse registro não é a evidência dos oito modelos e não integra esta atualização.

### Repetir as verificações

O comando de avaliação continua disponível para conferir novamente os checkpoints. Cada repetição deve produzir uma pasta nova, preservando o registro aprovado.

Para repetir os testes sem o corpus e os pesos oficiais:

```bash
python -m unittest discover -s tests -v
```

O teste reservado permanece pendente de liberação. Após sua disponibilização, execute com `--split test`, preservando os checkpoints registrados e sem retreino ou seleção pelo teste.

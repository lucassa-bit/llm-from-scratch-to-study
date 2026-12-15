"""Funções do treino MoE (fase 2) copiadas literalmente de ``fase-2/gpt_moe_fase2.ipynb``.

As funções do notebook que dependiam de variáveis globais das células estão adaptadas em
``executar_moe.py``. ``tests/test_train.py`` confere a identidade por AST. Não editar.
"""
import csv
import hashlib
import json
import math
from contextlib import nullcontext
from pathlib import Path

import torch
from torch.nn.attention import SDPBackend, sdpa_kernel

from llm_eval.models import GptMoE, GptPequeno


def parametros_mlp(dimensao, dimensao_interna):
    # Linear(d, h) com bias + Linear(h, d) com bias.
    return (
        dimensao * dimensao_interna
        + dimensao_interna
        + dimensao_interna * dimensao
        + dimensao
    )


def contar_parametros_moe(
    dimensao,
    blocos,
    parametros_compartilhados,
    parametros_roteador,
    especialistas,
    top_k,
    dimensao_interna,
):
    por_especialista = parametros_mlp(dimensao, dimensao_interna)
    totais = parametros_compartilhados + blocos * (
        parametros_roteador + especialistas * por_especialista
    )
    ativos = parametros_compartilhados + blocos * (
        parametros_roteador + top_k * por_especialista
    )
    return totais, ativos


def planejar_moe(resumo, especialistas=8, top_k=2):
    configuracao = resumo["configuracao"]

    dimensao = configuracao["dimensao"]
    blocos = configuracao["qtd_blocos"]

    total_vanilla = resumo["parametros_totais"]

    mlp_vanilla = parametros_mlp(dimensao, 4 * dimensao)
    parametros_compartilhados = total_vanilla - blocos * mlp_vanilla

    # Roteador Linear(d, E) sem bias.
    parametros_roteador = dimensao * especialistas

    def medir(dimensao_interna):
        return contar_parametros_moe(
            dimensao,
            blocos,
            parametros_compartilhados,
            parametros_roteador,
            especialistas,
            top_k,
            dimensao_interna,
        )

    planos = {}
    for nome, chave_alvo in [
        ("treino_2_ativos", "ativos"),
        ("treino_3_totais", "totais"),
    ]:

        def desvio(dimensao_interna, chave=chave_alvo):
            totais, ativos = medir(dimensao_interna)
            valor = ativos if chave == "ativos" else totais
            return abs(valor - total_vanilla)

        dimensao_interna = min(range(1, 4 * dimensao + 1), key=desvio)
        totais, ativos = medir(dimensao_interna)
        valor_alvo = ativos if chave_alvo == "ativos" else totais
        diferenca = valor_alvo - total_vanilla
        planos[nome] = {
            "dimensao_interna": dimensao_interna,
            "parametros_totais": totais,
            "parametros_ativos": ativos,
            "diferenca_do_alvo": diferenca,
            "diferenca_percentual": 100 * diferenca / total_vanilla,
        }
    return planos


def salvar_csv(caminho, registros):
    if not registros:
        return

    caminho = Path(caminho)
    temporario = caminho.with_suffix(caminho.suffix + ".tmp")
    with temporario.open("w", encoding="utf-8", newline="") as arquivo:
        escritor = csv.DictWriter(arquivo, fieldnames=list(registros[0]))
        escritor.writeheader()
        escritor.writerows(registros)
    temporario.replace(caminho)


def salvar_json(caminho, objeto):
    caminho = Path(caminho)
    temporario = caminho.with_suffix(caminho.suffix + ".tmp")
    temporario.write_text(
        json.dumps(objeto, ensure_ascii=False, indent=2, allow_nan=False),
        encoding="utf-8",
    )
    temporario.replace(caminho)


def criar_otimizador_moe(modelo, lr=3e-4):
    grupos = [
        {
            "params": [
                p for p in modelo.parameters() if p.requires_grad and p.ndim >= 2
            ],
            "weight_decay": 0.1,
        },
        {
            "params": [
                p for p in modelo.parameters() if p.requires_grad and p.ndim < 2
            ],
            "weight_decay": 0.0,
        },
    ]
    return torch.optim.AdamW(grupos, lr=lr, fused=True)


def carregar_modelo_verificado(pasta, arquivo, moe):
    pasta = Path(pasta)
    resumo = json.loads((pasta / "resumo.json").read_text(encoding="utf-8"))
    hash_esperado = resumo["sha256_checkpoints"][arquivo]
    caminho = pasta / arquivo
    if calcular_sha256(caminho) != hash_esperado:
        raise ValueError(f"Hash diferente: {caminho}")

    salvo = torch.load(caminho, map_location="cpu", weights_only=True)
    if moe:
        especificacao = salvo["especificacao"]
        modelo = GptMoE(
            configuracao_base=especificacao["configuracao_base"],
            **especificacao["configuracao_moe"],
        )
        modelo.load_state_dict(salvo["modelo"], strict=True)
    else:
        especificacao = None
        modelo = GptPequeno(**salvo["configuracao"])
        modelo.load_state_dict(salvo["estado_modelo"], strict=True)

    del salvo
    return modelo, resumo, hash_esperado, especificacao


def escolher_proximo_token(logits, modo):
    logits = logits.float()
    if modo == "gulosa":
        return logits.argmax().reshape(1, 1)

    logits = logits / 0.9
    valores, indices = logits.topk(min(20, logits.numel()))
    acumuladas = valores.softmax(dim=-1).cumsum(dim=-1)
    remover = acumuladas > 0.9
    remover[1:] = remover[:-1].clone()
    remover[0] = False
    valores = valores.masked_fill(remover, float("-inf"))
    escolhido = torch.multinomial(valores.softmax(dim=-1), 1)
    return indices[escolhido].reshape(1, 1)


def contexto_amp(dispositivo, usar_amp=True):
    if dispositivo.type == "cuda" and usar_amp:
        return torch.autocast(device_type="cuda", dtype=torch.float16)
    return nullcontext()


def contexto_flash():
    return sdpa_kernel(SDPBackend.FLASH_ATTENTION)


def loss_lote_moe(modelo, entradas, alvos, dispositivo, usar_amp=True):
    entradas = entradas.to(dispositivo, non_blocking=True)
    alvos = alvos.to(dispositivo, non_blocking=True)

    with contexto_amp(dispositivo, usar_amp):
        logits, loss_auxiliar, utilizacao = modelo(entradas)
        loss_linguagem = torch.nn.functional.cross_entropy(
            logits.reshape(-1, logits.shape[-1]),
            alvos.reshape(-1),
        )

    if not torch.isfinite(loss_linguagem):
        raise FloatingPointError(
            "Loss de linguagem não finita. Verifique dados, AMP e LR."
        )

    return loss_linguagem, loss_auxiliar, utilizacao, alvos


def passo_treino_moe(
    modelo,
    modelo_base,
    otimizador,
    scaler,
    entradas,
    alvos,
    dispositivo,
    alpha,
    usar_amp=True,
    limite_gradiente=1.0,
    verificar_grad_roteador=False,
):
    modelo.train()
    otimizador.zero_grad(set_to_none=True)
    escala_anterior = scaler.get_scale()

    with contexto_flash():
        loss_linguagem, loss_auxiliar, utilizacao, alvos = loss_lote_moe(
            modelo, entradas, alvos, dispositivo, usar_amp
        )
        loss_total = loss_linguagem + alpha * loss_auxiliar

        if not torch.isfinite(loss_total):
            raise FloatingPointError("Loss total de treino não finita.")

        scaler.scale(loss_total).backward()
        scaler.unscale_(otimizador)

        if verificar_grad_roteador:
            for bloco in modelo_base.transformer:
                assert bloco.mlp.roteador.weight.grad is not None

        if limite_gradiente is not None:
            torch.nn.utils.clip_grad_norm_(modelo_base.parameters(), limite_gradiente)

        scaler.step(otimizador)
        scaler.update()

    ignorado = scaler.get_scale() < escala_anterior
    return (
        loss_linguagem.item(),
        loss_auxiliar.item(),
        utilizacao.detach().cpu(),
        ignorado,
    )


def calcular_sha256(caminho):
    resumo = hashlib.sha256()
    with Path(caminho).open("rb") as arquivo:
        for bloco in iter(lambda: arquivo.read(1024 * 1024), b""):
            resumo.update(bloco)
    return resumo.hexdigest()


def preparar_tokens_moe(pasta_dados, referencia, tokenizador):
    assinatura_tokenizador = hashlib.sha256(
        tokenizador.to_str().encode("utf-8")
    ).hexdigest()

    if assinatura_tokenizador != referencia["assinatura_tokenizador"]:
        raise ValueError("O tokenizador difere daquele usado no vanilla.")

    execucao = referencia["execucao"]

    for nome, chave in [
        ("train.txt", "assinatura_treino"),
        ("val.txt", "assinatura_validacao"),
    ]:
        if calcular_sha256(pasta_dados / nome) != execucao[chave]:
            raise ValueError(f"{nome} difere do arquivo usado no vanilla.")

    chave_esperada = {
        "assinatura_treino": execucao["assinatura_treino"],
        "assinatura_validacao": execucao["assinatura_validacao"],
        "limite_caracteres": execucao["limite_caracteres"],
        "tokenizador": assinatura_tokenizador,
    }

    caminho_cache = pasta_dados / "tokens_cache_fase1.pt"

    if caminho_cache.is_file():
        cache = torch.load(caminho_cache, map_location="cpu", weights_only=True)

        if cache.get("chave_tokenizacao") == chave_esperada:
            print("Cache do vanilla validado e carregado.")
            return cache["treino"].long(), cache["validacao"].long()

        del cache
        print("Cache incompatível; tokenizando os arquivos verificados.")

    conjuntos = []
    for nome in ("train.txt", "val.txt"):
        print(f"Tokenizando {nome}...", flush=True)

        with (pasta_dados / nome).open(encoding="utf-8", newline="") as arquivo:
            texto = arquivo.read()

        codificacao = tokenizador.encode(texto, add_special_tokens=False)
        conjuntos.append(torch.tensor(codificacao.ids, dtype=torch.long))

        del texto, codificacao

    return tuple(conjuntos)


@torch.no_grad()
def avaliar_moe(
    modelo,
    lotes,
    limite_lotes=None,
    bytes_utf8=None,
):
    dispositivo = next(modelo.parameters()).device
    estava_treinando = modelo.training
    modelo.eval()

    soma_nll = torch.zeros((), dtype=torch.float64, device=dispositivo)
    tokens_avaliados = 0

    try:
        with contexto_flash():
            for numero, (entradas, alvos) in enumerate(lotes):
                if limite_lotes is not None and numero >= limite_lotes:
                    break

                # Conta na CPU; padding não entra na métrica.
                quantidade = int((alvos != -100).sum())

                entradas = entradas.to(dispositivo, non_blocking=True)
                alvos = alvos.to(dispositivo, non_blocking=True)

                with contexto_amp(dispositivo, True):
                    logits, _, _ = modelo(entradas)
                    nll = torch.nn.functional.cross_entropy(
                        logits.reshape(-1, logits.shape[-1]),
                        alvos.reshape(-1),
                        ignore_index=-100,
                        reduction="sum",
                    )

                soma_nll += nll.double()
                tokens_avaliados += quantidade

        if tokens_avaliados == 0:
            raise ValueError("Nenhum token foi avaliado.")

        nll_total = soma_nll.item()
        loss = nll_total / tokens_avaliados

        if not math.isfinite(loss):
            raise FloatingPointError("Loss de validação não finita.")

        metricas = {
            "tokens_avaliados": tokens_avaliados,
            "nll_nats": nll_total,
            "loss": loss,
            "perplexidade": math.exp(loss) if loss < 709 else float("inf"),
        }

        if bytes_utf8 is not None:
            if limite_lotes is not None:
                raise ValueError("BPB exige avaliar a partição completa.")
            if bytes_utf8 <= 0:
                raise ValueError("Quantidade de bytes inválida.")

            metricas["bytes_utf8"] = bytes_utf8
            metricas["bpb"] = nll_total / (bytes_utf8 * math.log(2))

        return metricas

    finally:
        modelo.train(estava_treinando)


def gravar_logs_moe(execucao):
    estado = execucao["estado"]
    arquivos = {
        "performance.csv": estado["historico"],
        "validacao.csv": estado["validacoes"],
        "roteamento.csv": estado["roteamento"],
    }
    for nome, registros in arquivos.items():
        salvar_csv(execucao["pasta_saida"] / nome, registros)


def log_treino_ciclo_moe(execucao, total_passos, loss_linguagem, loss_auxiliar, lr):
    estado = execucao["estado"]
    passo = estado["proximo_passo"]
    tokens = estado["tokens_processados"]
    contagens = estado["contagens_acumuladas"]
    intervalo = contagens - estado["contagens_ultima_marca"]

    for bloco in range(contagens.shape[0]):
        total_intervalo = int(intervalo[bloco].sum())
        for especialista in range(contagens.shape[1]):
            quantidade = int(intervalo[bloco, especialista])
            estado["roteamento"].append(
                {
                    "passo": passo,
                    "tokens": tokens,
                    "bloco": bloco,
                    "especialista": especialista,
                    "encaminhamentos_intervalo": quantidade,
                    "fracao_intervalo": (
                        quantidade / total_intervalo if total_intervalo else 0.0
                    ),
                    "encaminhamentos_acumulados": int(contagens[bloco, especialista]),
                }
            )

    estado["contagens_ultima_marca"] = contagens.clone()
    velocidade = tokens / max(estado["tempo_treino_s"], 1e-9)
    estado["historico"].append(
        {
            "passo": passo,
            "tokens": tokens,
            "lr": lr,
            "loss_linguagem_lote": loss_linguagem,
            "loss_auxiliar_lote": loss_auxiliar,
            "loss_linguagem_acumulada": estado["soma_nll_treino"] / tokens,
            "loss_auxiliar_acumulada": estado["soma_auxiliar_tokens"] / tokens,
            "tokens_s_treino": velocidade,
            "tempo_treino_s": estado["tempo_treino_s"],
            "pico_memoria_mib": estado["pico_memoria_mib"],
            "updates_ignorados_amp": estado["updates_ignorados_amp"],
        }
    )
    print(
        f"Treino: {passo}/{total_passos} | "
        f"loss {loss_linguagem:.4f} | "
        f"aux {loss_auxiliar:.4f} | "
        f"{velocidade:.0f} tokens/s",
        flush=True,
    )

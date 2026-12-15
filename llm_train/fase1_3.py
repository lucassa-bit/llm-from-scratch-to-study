# ruff: noqa: C408
"""Laço de treino, checkpoint e planejamento das fases 1 e 3, copiados literalmente.

Origem do texto: ``fase-1/gpt_vanilla_fase1.ipynb`` (``planejar_swiglu`` e
``carregar_referencia_vanilla`` vêm de ``fase-3/gpt_rmsnorm_swiglu_fase3.ipynb``).
``tests/test_train.py`` confere a identidade por AST com as duas fases; ``ciclo_epoca``
difere na fase 3 somente no texto de uma mensagem de erro. Não editar.
"""
import json
import math
import random
from pathlib import Path
from time import perf_counter

import torch

from llm_eval.models import DatasetTokens

from .comum import (
    assinatura_arquivo,
    contexto_amp,
    perplexidade,
    salvar_log,
    sincronizar,
)


def informar_progresso(
    fase, passo, total_passos, soma_erros, total_tokens, timer_inicio, intervalo
):
    if intervalo <= 0 or (passo % intervalo != 0 and passo != total_passos):
        return

    decorrido = perf_counter() - timer_inicio

    restante = decorrido / passo * (total_passos - passo)

    print(
        f"{fase}: {passo:,}/{total_passos:,} passos "
        f"({100 * passo / total_passos:.1f}%) | "
        f"loss média: {soma_erros / total_tokens:.4f} | "
        f"tempo: {decorrido / 60:.1f} min | restante estimado: {restante / 60:.1f} min",
        flush=True,
    )


def loss_lote(modelo, entradas, alvos, dispositivo, usar_amp):
    entradas = entradas.to(dispositivo, non_blocking=True)
    alvos = alvos.to(dispositivo, non_blocking=True)

    with contexto_amp(dispositivo, usar_amp):
        logits = modelo(entradas)
        loss = torch.nn.functional.cross_entropy(
            logits.reshape(-1, logits.shape[-1]), alvos.reshape(-1)
        )

    if not torch.isfinite(loss):
        raise FloatingPointError(
            "Loss não finita. Verifique dados, AMP e taxa de aprendizado."
        )

    return loss, alvos


def passo_treino(
    modelo, otimizador, scaler, entradas, alvos, dispositivo, usar_amp, limite_gradiente=1.0
):
    modelo.train()
    otimizador.zero_grad(set_to_none=True)

    loss, alvos = loss_lote(modelo, entradas, alvos, dispositivo, usar_amp)
    escala_anterior = scaler.get_scale()
    scaler.scale(loss).backward()
    scaler.unscale_(otimizador)

    if limite_gradiente is not None:
        torch.nn.utils.clip_grad_norm_(modelo.parameters(), limite_gradiente)

    scaler.step(otimizador)
    scaler.update()

    return loss.item(), bool(scaler.get_scale() < escala_anterior)


@torch.no_grad()
def avaliar_epoca(
    modelo,
    dataloader,
    dispositivo,
    usar_amp=True,
    intervalo_progresso=500,
    bytes_utf8=None,
    retornar_metricas=False,
):
    soma_erros = 0.0
    total_tokens = 0
    estava_treinando = modelo.training
    modelo.eval()
    inicio = perf_counter()
    try:
        for passo, (entradas, alvos) in enumerate(dataloader, 1):
            loss, alvos = loss_lote(modelo, entradas, alvos, dispositivo, usar_amp)
            validos = int((alvos != -100).sum().item())
            soma_erros += loss.item() * validos
            total_tokens += validos
            informar_progresso(
                "Avaliação",
                passo,
                len(dataloader),
                soma_erros,
                total_tokens,
                inicio,
                intervalo_progresso,
            )
    finally:
        modelo.train(estava_treinando)

    if total_tokens == 0:
        raise ValueError("O dataloader de avaliação está vazio.")
    loss_media = soma_erros / total_tokens
    if retornar_metricas:
        return {
            "tokens_avaliados": total_tokens,
            "loss": loss_media,
            "perplexidade": perplexidade(loss_media),
            "nll_nats": soma_erros,
            "bytes_utf8": bytes_utf8,
            "bpb": (soma_erros / (math.log(2) * bytes_utf8) if bytes_utf8 else None),
        }
    return total_tokens, loss_media


def gravar_ciclo(
    estado,
    caminho,
    modelo,
    otimizador,
    scaler,
    scheduler,
    historico_treino,
    historico_validacao,
    historico_performance,
    caminho_log,
    parede_anterior,
    inicio_sessao,
    melhor=False,
):
    estado["tempo_parede_s"] = parede_anterior + perf_counter() - inicio_sessao
    salvar_log(caminho_log, historico_performance)
    salvar_log(caminho.with_name("validacao.csv"), estado["validacoes"])
    salvar_checkpoint(
        caminho,
        estado,
        modelo,
        otimizador,
        historico_treino,
        historico_validacao,
        estado["epocas_adicionais"],
        scaler,
        historico_performance,
        scheduler=scheduler,
    )
    if melhor:
        salvar_checkpoint(
            caminho.with_name(caminho.stem + "_melhor.pt"),
            estado,
            modelo,
            otimizador,
            historico_treino,
            historico_validacao,
            estado["epocas_adicionais"],
            scaler,
            historico_performance,
            scheduler=scheduler,
        )


def validar_ciclo(
    estado,
    modelo,
    dataloader_validacao,
    dispositivo,
    usar_amp,
    historico_treino,
    historico_validacao,
    gravar,
):
    passo = estado["proximo_passo"]
    if estado["validacoes"] and estado["validacoes"][-1]["passo"] == passo:
        return

    metricas = avaliar_epoca(
        modelo,
        dataloader_validacao,
        dispositivo,
        usar_amp,
        intervalo_progresso=0,
        bytes_utf8=estado["execucao"]["bytes_validacao"],
        retornar_metricas=True,
    )
    estado["validacoes"].append(
        {"passo": passo, "tokens": estado["tokens_processados"], **metricas}
    )
    historico_treino.append(
        estado["soma_loss_tokens"] / estado["tokens_processados"]
        if estado["tokens_processados"]
        else None
    )
    historico_validacao.append(metricas["loss"])

    melhor = estado["melhor_erro"] is None or metricas["loss"] < estado["melhor_erro"]
    if melhor:
        estado["melhor_erro"] = metricas["loss"]

    print(
        f"Validação | passo {passo} | loss {metricas['loss']:.4f} | "
        f"PPL {metricas['perplexidade']:.2f} | BPB {metricas['bpb']:.4f}",
        flush=True,
    )
    gravar(melhor=melhor)
    if dispositivo.type == "cuda":
        torch.cuda.reset_peak_memory_stats(dispositivo)


def log_treino_ciclo(
    estado, historico_performance, passo, total_passos, loss, lr_usada
):
    registro = {
        "passo": passo,
        "tokens": estado["tokens_processados"],
        "lr": lr_usada,
        "loss_lote": loss,
        "loss_treino_acumulada": estado["soma_loss_tokens"]
        / estado["tokens_processados"],
        "tokens_s_treino": estado["tokens_processados"]
        / max(estado["tempo_treino_s"], 1e-9),
        "tempo_treino_s": estado["tempo_treino_s"],
        "pico_memoria_mib": estado["pico_memoria_mib"],
        "updates_ignorados_amp": estado["updates_ignorados_amp"],
    }
    historico_performance.append(registro)
    eta = (total_passos - passo) * estado["tempo_treino_s"] / passo
    print(
        f"Treino: {passo}/{total_passos} | loss {loss:.4f} | lr {lr_usada:.2e} | "
        f"{registro['tokens_s_treino']:.0f} tokens/s | restante ~{eta/60:.1f} min",
        flush=True,
    )


def ciclo_epoca(
    modelo,
    otimizador,
    dataloader_treino,
    dataloader_validacao,
    historico_treino,
    historico_validacao,
    historico_performance,
    dispositivo,
    scaler,
    qtd_epocas=1,
    usar_amp=True,
    caminho_checkpoint=None,
    checkpoint_anterior=None,
    caminho_log=None,
    intervalo_progresso=50,
    scheduler=None,
    checkpoint_cada=500,
    parar_apos=None,
):
    """Uma época: validação ~10%, checkpoint a cada N passos, retomável."""
    estado = checkpoint_anterior
    if estado is None or scheduler is None or caminho_checkpoint is None:
        raise ValueError("Informe checkpoint, scheduler e caminho de salvamento.")
    if qtd_epocas != 1:
        raise ValueError("Na fase 1, use qtd_epocas=1.")

    total_passos = estado["plano"]["passos"]
    if estado["proximo_passo"] >= total_passos:
        print("Orçamento já concluído; nenhum passo adicional será executado.")
        return estado["epocas_adicionais"]

    inicio_sessao = perf_counter()
    parede_anterior = estado["tempo_parede_s"]
    marcas = {math.ceil(total_passos * fracao / 10) for fracao in range(1, 11)}
    caminho = Path(caminho_checkpoint)

    def gravar(melhor=False):
        gravar_ciclo(
            estado,
            caminho,
            modelo,
            otimizador,
            scaler,
            scheduler,
            historico_treino,
            historico_validacao,
            historico_performance,
            caminho_log,
            parede_anterior,
            inicio_sessao,
            melhor=melhor,
        )

    def validar():
        validar_ciclo(
            estado,
            modelo,
            dataloader_validacao,
            dispositivo,
            usar_amp,
            historico_treino,
            historico_validacao,
            gravar,
        )

    if not estado["validacoes"]:
        validar()
    if dispositivo.type == "cuda":
        torch.cuda.reset_peak_memory_stats(dispositivo)

    iterator = iter(dataloader_treino)
    passos_nesta_sessao = 0

    while estado["proximo_passo"] < total_passos:
        timer_inicio = perf_counter()
        entradas, alvos = next(iterator)
        lr_usada = otimizador.param_groups[0]["lr"]

        loss, ignorado = passo_treino(
            modelo, otimizador, scaler, entradas, alvos, dispositivo, usar_amp
        )
        if ignorado:
            estado["updates_ignorados_amp"] += 1

        scheduler.step()
        sincronizar(dispositivo)

        total = alvos.numel()
        estado["proximo_passo"] += 1
        estado["tokens_processados"] += total
        estado["soma_loss_tokens"] += loss * total
        estado["tempo_treino_s"] += perf_counter() - timer_inicio
        passos_nesta_sessao += 1
        passo = estado["proximo_passo"]

        if dispositivo.type == "cuda":
            pico = torch.cuda.max_memory_allocated(dispositivo) / 1024**2
            estado["pico_memoria_mib"] = max(estado["pico_memoria_mib"] or 0.0, pico)

        if passo % intervalo_progresso == 0 or passo in marcas or passo == total_passos:
            log_treino_ciclo(
                estado, historico_performance, passo, total_passos, loss, lr_usada
            )

        if passo == total_passos:
            estado["epocas_adicionais"] = 1
        if passo in marcas:
            validar()
        elif passo % checkpoint_cada == 0:
            gravar()

        if parar_apos and passos_nesta_sessao >= parar_apos and passo < total_passos:
            gravar()
            print("Pausa controlada: o próximo passo e os estados foram salvos.")
            return estado["epocas_adicionais"]

    return estado["epocas_adicionais"]


def salvar_checkpoint(caminho, checkpoint_anterior, modelo, otimizador, historico_treino,
                      historico_validacao, epocas_adicionais, scaler,
                      historico_performance=None, scheduler=None):
    modelo_base = getattr(modelo, "_orig_mod", modelo)
    checkpoint = dict(checkpoint_anterior)
    checkpoint.update({
        "versao_formato": 4, "configuracao": dict(modelo_base.configuracao),
        "estado_modelo": modelo_base.state_dict(), "estado_otimizador": otimizador.state_dict(),
        "estado_scheduler": scheduler.state_dict() if scheduler is not None else {},
        "estado_scaler": scaler.state_dict(),
        "historico": {"treino": list(historico_treino), "validacao": list(historico_validacao)},
        "historico_performance": list(historico_performance or []),
        "epocas_adicionais": epocas_adicionais,
        "estado_rng": torch.get_rng_state(), "estado_rng_python": random.getstate(),
        "estado_rng_cuda": torch.cuda.get_rng_state_all() if torch.cuda.is_available() else [],
    })
    caminho = Path(caminho);caminho.parent.mkdir(parents=True, exist_ok=True)
    temporario = caminho.with_suffix(caminho.suffix + ".tmp")
    torch.save(checkpoint, temporario);temporario.replace(caminho)


def carregar_checkpoint(caminho, use_contexto=True, configuracao=None):
    configuracao = dict(configuracao or dict(tamanho_vocabulario=16000, tamanho_contexto=256,
        dimensao=256, qtd_cabecas=4, qtd_blocos=4, dropout=0.1, usar_sdpa=True))

    checkpoint = {"versao_formato": 4, "configuracao": configuracao,
        "estado_modelo": {}, "estado_otimizador": {}, "estado_scheduler": {}, "estado_scaler": {},
        "historico": {"treino": [], "validacao": []}, "historico_performance": [],
        "epocas_adicionais": 0, "proximo_passo": 0, "tokens_processados": 0,
        "soma_loss_tokens": 0.0, "tempo_treino_s": 0.0, "tempo_parede_s": 0.0,
        "pico_memoria_mib": None, "validacoes": [], "melhor_erro": None,
        "ordem_treino": None, "plano": None, "updates_ignorados_amp": 0}

    if use_contexto and Path(caminho).is_file():
        salvo = torch.load(caminho, map_location="cpu", weights_only=True)
        if salvo.get("versao_formato") != 4:
            raise ValueError("Checkpoint do experimento anterior. Mantenha-o na pasta antiga; esta fase usa pesos novos.")
        if salvo["configuracao"] != configuracao:
            raise ValueError("Arquitetura diferente do checkpoint. Use outra pasta para novo experimento.")
        checkpoint.update(salvo)
        print(f"Checkpoint carregado: próximo passo {checkpoint['proximo_passo'] + 1}.")
    else:
        print("Modelo novo: nenhum checkpoint foi carregado.")

    return checkpoint


def restaurar_aleatoriedade(checkpoint):
    if "estado_rng" in checkpoint:
        torch.set_rng_state(checkpoint["estado_rng"])
    if "estado_rng_python" in checkpoint:
        random.setstate(checkpoint["estado_rng_python"])

    estados = checkpoint.get("estado_rng_cuda", [])

    if estados and torch.cuda.is_available():
        if len(estados) != torch.cuda.device_count():
            raise ValueError("Retomada requer a mesma quantidade de GPUs.")
        torch.cuda.set_rng_state_all(estados)


def planejar_orcamento(tokens, contexto, lote):
    ids = tokens.ids if hasattr(tokens, "ids") else tokens
    janelas = len(DatasetTokens(ids, contexto, contexto))
    passos = janelas // lote

    if passos < 1:
        raise ValueError("Corpus insuficiente para um lote completo.")

    return {
        "passos": passos,
        "tokens_por_passo": lote * contexto,
        "tokens_planejados": passos * lote * contexto,
        "janelas_disponiveis": janelas,
    }


def planejar_swiglu(configuracao_base, total_vanilla):
    d = configuracao_base["dimensao"]
    blocos = configuracao_base["qtd_blocos"]
    mlp_antigo = 2 * d * (4 * d) + 4 * d + d
    bias_norm_removido = (2 * blocos + 1) * d

    def total(h):
        # Três matrizes e biases h, h, d.
        mlp_novo = 3 * d * h + 2 * h + d
        return (
            total_vanilla - blocos * mlp_antigo - bias_norm_removido + blocos * mlp_novo
        )

    h = min(range(1, 4 * d + 1), key=lambda valor: abs(total(valor) - total_vanilla))
    return {
        "dimensao_interna": h,
        "parametros_planejados": total(h),
        "diferenca_parametros": total(h) - total_vanilla,
        "diferenca_percentual": 100 * (total(h) - total_vanilla) / total_vanilla,
    }


def carregar_referencia_vanilla(pasta):
    pasta = Path(pasta)
    resumo = json.loads((pasta / "resumo.json").read_text(encoding="utf-8"))
    caminho = pasta / "gpt_corpus.pt"
    esperado = resumo["sha256_checkpoints"]["gpt_corpus.pt"]
    if assinatura_arquivo(caminho) != esperado:
        raise ValueError("Hash do vanilla difere do resumo.")
    salvo = torch.load(caminho, map_location="cpu", weights_only=True)
    referencia = {
        "resumo": resumo,
        "configuracao": dict(salvo["configuracao"]),
        "execucao": dict(salvo["execucao"]),
        "assinatura_tokenizador": salvo["assinatura_tokenizador"],
        "ordem_treino": salvo["ordem_treino"].clone(),
        "plano": dict(salvo["plano"]),
        "scheduler": dict(salvo["estado_scheduler"]["configuracao"]),
        "checkpoint_sha256": esperado,
    }
    del salvo
    return referencia

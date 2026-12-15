"""Execução de um treino MoE (fase 2) na sequência das células oficiais.

``criar_lotes_moe``, ``salvar_execucao_moe``, ``gravar_ciclo_moe``, ``validar_ciclo_moe``,
``treinar_moe`` e ``finalizar_moe`` são as do notebook com as variáveis globais das células
recebidas por ``ctx`` (``tests/test_train.py`` confere a AST após remover ``ctx``).
``criar_execucao_moe``, ``plotar_utilizacao_moe`` e ``gerar_amostras_moe`` são adaptações
documentadas em suas docstrings. Testes sintéticos das células 131-146 e as análises de
roteamento entre modelos (células 169-184) não fazem parte do comando de treino.
"""
from __future__ import annotations

import csv
import gc
import hashlib
import json
import math
import random
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace

import matplotlib.pyplot as plt
import torch
from tokenizers import Tokenizer

from llm_eval.models import DatasetTokens, GptMoE

from .comum import LotesRetomaveis, WarmupCosine, sincronizar
from .moe import (
    avaliar_moe,
    calcular_sha256,
    carregar_modelo_verificado,
    criar_otimizador_moe,
    escolher_proximo_token,
    gravar_logs_moe,
    log_treino_ciclo_moe,
    passo_treino_moe,
    planejar_moe,
    preparar_tokens_moe,
    salvar_json,
)
from .protocolo import (
    PASTA_VANILLA,
    ErroTreino,
    ResultadoSessao,
    assinatura_codigo_train,
)


def criar_lotes_moe(ctx, proximo_passo=0):
    if not 0 <= proximo_passo <= ctx.plano_treino["passos"]:
        raise ValueError("Posição de retomada inválida.")

    dataset_treino = DatasetTokens(
        ctx.ids_treino,
        ctx.tamanho_contexto,
        ctx.tamanho_contexto,
    )

    dataset_validacao = DatasetTokens(
        ctx.ids_validacao,
        ctx.tamanho_contexto,
        ctx.tamanho_contexto,
        incluir_cauda=True,
    )

    lotes_treino = torch.utils.data.DataLoader(
        dataset_treino,
        batch_sampler=LotesRetomaveis(
            ctx.ordem_treino,
            ctx.tamanho_lote,
            proximo_passo,
        ),
        num_workers=0,
        pin_memory=True,
        generator=torch.Generator().manual_seed(917),
    )

    lotes_validacao = torch.utils.data.DataLoader(
        dataset_validacao,
        batch_size=ctx.tamanho_lote,
        shuffle=False,
        num_workers=0,
        pin_memory=True,
        generator=torch.Generator().manual_seed(917),
    )

    return lotes_treino, lotes_validacao


def especificacao_moe(ctx, nome):
    """Especificação da célula 59, acrescida de ``assinatura_codigo`` do train.py.

    O notebook não registrava assinatura de código no MoE; o acréscimo diferencia os
    checkpoints do train.py e impede retomar checkpoints do notebook sem evidência.
    """
    plano_moe = ctx.planos_moe[nome]
    return {
        "versao": 1,
        "experimento": nome,
        "configuracao_base": dict(ctx.configuracao_base),
        "configuracao_moe": {
            "dimensao_interna": plano_moe["dimensao_interna"],
            "qtd_especialistas": 8,
            "top_k": 2,
        },
        "alpha_balanceamento": 0.01,
        "reducao_auxiliar": "media_dos_blocos",
        "plano": dict(ctx.plano_treino),
        "tamanho_lote": ctx.tamanho_lote,
        "semente": ctx.semente,
        "assinatura_tokenizador": ctx.referencia_vanilla["assinatura_tokenizador"],
        "assinatura_treino": ctx.referencia_vanilla["execucao"]["assinatura_treino"],
        "assinatura_validacao": ctx.referencia_vanilla["execucao"]["assinatura_validacao"],
        "checkpoint_vanilla_sha256": ctx.resumo_vanilla["sha256_checkpoints"][
            "gpt_corpus.pt"
        ],
        "pytorch": str(torch.__version__),
        "assinatura_codigo": assinatura_codigo_train(),
    }


def criar_execucao_moe(ctx, nome, pasta_saida, retomar=True):
    """Adaptada da célula 59: pasta de saída livre, ``.to(dispositivo)`` no lugar de
    ``.cuda()`` (idêntico em CUDA) e especificação com ``assinatura_codigo``.
    Semente, inicialização, otimizador, scheduler, GradScaler e restauração inalterados.
    """
    if nome not in ctx.planos_moe:
        raise ValueError(f"Experimento desconhecido: {nome}")

    pasta_saida = Path(pasta_saida)
    caminho_checkpoint = pasta_saida / "moe.pt"
    especificacao = especificacao_moe(ctx, nome)

    salvo = None

    if caminho_checkpoint.is_file():
        if not retomar:
            raise FileExistsError(
                "Já existe checkpoint. Use outra pasta para um novo treino."
            )

        salvo = torch.load(
            caminho_checkpoint,
            map_location="cpu",
            weights_only=True,
        )

        if salvo["especificacao"] != especificacao:
            raise ValueError("A configuração ou os dados diferem do checkpoint.")

        if not torch.equal(salvo["ordem_treino"], ctx.ordem_treino):
            raise ValueError("A ordem das janelas difere do checkpoint.")

    random.seed(ctx.semente)
    torch.manual_seed(ctx.semente)
    torch.cuda.manual_seed_all(ctx.semente)

    modelo = GptMoE(
        configuracao_base=ctx.configuracao_base,
        **especificacao["configuracao_moe"],
    ).to(ctx.dispositivo)

    otimizador = criar_otimizador_moe(modelo)

    scheduler = WarmupCosine(
        otimizador,
        total_passos=ctx.plano_treino["passos"],
        warmup_passos=min(
            ctx.plano_treino["passos"] - 1,
            max(1, round(0.1 * ctx.plano_treino["passos"])),
        ),
    )

    # Mesma escala inicial padrão utilizada no vanilla.
    scaler = torch.amp.GradScaler("cuda")

    estado = {
        "proximo_passo": 0,
        "tokens_processados": 0,
        "soma_nll_treino": 0.0,
        "soma_auxiliar_tokens": 0.0,
        "tempo_treino_s": 0.0,
        "tempo_parede_s": 0.0,
        "pico_memoria_mib": 0.0,
        "updates_ignorados_amp": 0,
        "melhor_loss": None,
        "historico": [],
        "validacoes": [],
        "roteamento": [],
        "contagens_acumuladas": torch.zeros(
            ctx.configuracao_base["qtd_blocos"],
            especificacao["configuracao_moe"]["qtd_especialistas"],
            dtype=torch.long,
        ),
    }

    if salvo is not None:
        modelo.load_state_dict(salvo["modelo"], strict=True)
        otimizador.load_state_dict(salvo["otimizador"])
        scheduler.load_state_dict(salvo["scheduler"])
        scaler.load_state_dict(salvo["scaler"])
        estado = salvo["estado"]

        if scheduler.proximo_passo != estado["proximo_passo"]:
            raise ValueError("Scheduler e posição de retomada divergem.")

        random.setstate(salvo["rng_python"])
        torch.set_rng_state(salvo["rng_cpu"])

        if len(salvo["rng_cuda"]) != torch.cuda.device_count():
            raise ValueError("A quantidade de GPUs mudou.")

        torch.cuda.set_rng_state_all(salvo["rng_cuda"])

    pasta_saida.mkdir(parents=True, exist_ok=True)

    print("Experimento:", nome)
    print("Pasta:", pasta_saida)
    print("Passos já consumidos:", estado["proximo_passo"])
    print("Tokens já processados:", estado["tokens_processados"])

    return {
        "modelo": modelo,
        "otimizador": otimizador,
        "scheduler": scheduler,
        "scaler": scaler,
        "estado": estado,
        "especificacao": especificacao,
        "pasta_saida": pasta_saida,
    }


def salvar_execucao_moe(ctx, execucao, melhor=False):
    nome = "moe_melhor.pt" if melhor else "moe.pt"
    caminho = execucao["pasta_saida"] / nome
    temporario = caminho.with_suffix(".pt.tmp")

    checkpoint = {
        "especificacao": execucao["especificacao"],
        "estado": execucao["estado"],
        "ordem_treino": ctx.ordem_treino,
        "modelo": execucao["modelo"].state_dict(),
        "otimizador": execucao["otimizador"].state_dict(),
        "scheduler": execucao["scheduler"].state_dict(),
        "scaler": execucao["scaler"].state_dict(),
        "rng_python": random.getstate(),
        "rng_cpu": torch.get_rng_state(),
        "rng_cuda": torch.cuda.get_rng_state_all(),
    }

    torch.save(checkpoint, temporario)
    temporario.replace(caminho)


def gravar_ciclo_moe(ctx, execucao, parede_anterior, inicio_sessao, melhor=False):
    estado = execucao["estado"]
    estado["tempo_parede_s"] = parede_anterior + perf_counter() - inicio_sessao
    gravar_logs_moe(execucao)
    salvar_execucao_moe(ctx, execucao)
    if melhor:
        salvar_execucao_moe(ctx, execucao, melhor=True)


def validar_ciclo_moe(
    ctx, execucao, modelo, lotes_validacao, parede_anterior, inicio_sessao
):
    estado = execucao["estado"]
    passo = estado["proximo_passo"]
    if estado["validacoes"] and estado["validacoes"][-1]["passo"] == passo:
        return

    metricas = avaliar_moe(
        modelo,
        lotes_validacao,
        bytes_utf8=(ctx.pasta_dados / "val.txt").stat().st_size,
    )
    estado["validacoes"].append(
        {
            "passo": passo,
            "tokens": estado["tokens_processados"],
            **metricas,
        }
    )

    melhor = estado["melhor_loss"] is None or metricas["loss"] < estado["melhor_loss"]
    if melhor:
        estado["melhor_loss"] = metricas["loss"]

    print(
        f"Validação | passo {passo} | "
        f"loss {metricas['loss']:.4f} | "
        f"PPL {metricas['perplexidade']:.2f} | "
        f"BPB {metricas['bpb']:.4f}",
        flush=True,
    )
    gravar_ciclo_moe(ctx, execucao, parede_anterior, inicio_sessao, melhor=melhor)
    torch.cuda.reset_peak_memory_stats()


def treinar_moe(ctx, execucao, limite_passos_sessao=None):
    modelo_base = execucao["modelo"]
    otimizador = execucao["otimizador"]
    scheduler = execucao["scheduler"]
    scaler = execucao["scaler"]
    estado = execucao["estado"]
    dispositivo = next(modelo_base.parameters()).device

    total_passos = ctx.plano_treino["passos"]
    tokens_por_passo = ctx.tamanho_lote * ctx.tamanho_contexto
    alpha = execucao["especificacao"]["alpha_balanceamento"]

    assert estado["tokens_processados"] == estado["proximo_passo"] * tokens_por_passo
    assert scheduler.proximo_passo == estado["proximo_passo"]

    if estado["proximo_passo"] >= total_passos:
        print("Orçamento concluído. Nenhum passo adicional executado.")
        return

    fim_sessao = total_passos
    if limite_passos_sessao is not None:
        if limite_passos_sessao <= 0:
            raise ValueError("O limite da sessão deve ser positivo.")
        fim_sessao = min(
            total_passos,
            estado["proximo_passo"] + limite_passos_sessao,
        )

    torch._dynamo.config.capture_dynamic_output_shape_ops = True
    modelo = torch.compile(modelo_base, fullgraph=True)
    lotes, validacao = criar_lotes_moe(ctx, proximo_passo=estado["proximo_passo"])
    marcas_validacao = {
        math.ceil(total_passos * percentual / 10) for percentual in range(1, 11)
    }
    estado.setdefault(
        "contagens_ultima_marca",
        torch.zeros_like(estado["contagens_acumuladas"]),
    )

    inicio_sessao = perf_counter()
    parede_anterior = estado["tempo_parede_s"]

    if not estado["validacoes"]:
        validar_ciclo_moe(ctx, execucao, modelo, validacao, parede_anterior, inicio_sessao)

    modelo.train()
    torch.cuda.reset_peak_memory_stats()
    iterator = iter(lotes)

    while estado["proximo_passo"] < fim_sessao:
        inicio_passo = perf_counter()
        entradas, alvos = next(iterator)
        lr_usada = otimizador.param_groups[0]["lr"]

        loss_lm, loss_aux, contagens_cpu, ignorado = passo_treino_moe(
            modelo,
            modelo_base,
            otimizador,
            scaler,
            entradas,
            alvos,
            dispositivo,
            alpha,
        )
        # Mesma convenção do vanilla: scheduler por lote consumido.
        scheduler.step()
        sincronizar(dispositivo)

        estado["tempo_treino_s"] += perf_counter() - inicio_passo
        estado["proximo_passo"] += 1
        estado["tokens_processados"] += tokens_por_passo
        estado["updates_ignorados_amp"] += int(ignorado)
        estado["soma_nll_treino"] += loss_lm * tokens_por_passo
        estado["soma_auxiliar_tokens"] += loss_aux * tokens_por_passo
        estado["contagens_acumuladas"] += contagens_cpu
        estado["pico_memoria_mib"] = max(
            estado["pico_memoria_mib"],
            torch.cuda.max_memory_allocated() / 1024**2,
        )

        passo = estado["proximo_passo"]
        if passo % 50 == 0 or passo in marcas_validacao or passo == fim_sessao:
            log_treino_ciclo_moe(execucao, total_passos, loss_lm, loss_aux, lr_usada)

        if passo in marcas_validacao:
            validar_ciclo_moe(
                ctx, execucao, modelo, validacao, parede_anterior, inicio_sessao
            )
        elif passo % 500 == 0 or passo == fim_sessao:
            gravar_ciclo_moe(ctx, execucao, parede_anterior, inicio_sessao)

    print(
        f"Sessão encerrada: {estado['proximo_passo']} passos, "
        f"{estado['tokens_processados']:,} tokens.",
        flush=True,
    )


def finalizar_moe(ctx, execucao):
    estado = execucao["estado"]
    especificacao = execucao["especificacao"]
    plano = especificacao["plano"]
    nome = especificacao["experimento"]

    assert estado["proximo_passo"] == plano["passos"]
    assert estado["tokens_processados"] == plano["tokens_planejados"]
    assert execucao["scheduler"].proximo_passo == plano["passos"]

    melhor_validacao = min(
        estado["validacoes"],
        key=lambda registro: registro["loss"],
    )

    caminhos = [
        execucao["pasta_saida"] / "moe.pt",
        execucao["pasta_saida"] / "moe_melhor.pt",
    ]

    resumo = {
        "experimento": nome,
        "especificacao": especificacao,
        "epocas_concluidas": 1,
        "passos_concluidos": estado["proximo_passo"],
        "tokens_processados": estado["tokens_processados"],
        "parametros_totais": sum(p.numel() for p in execucao["modelo"].parameters()),
        "parametros_ativos_convencao_planejada": ctx.planos_moe[nome]["parametros_ativos"],
        "diferenca_percentual_orcamento_parametros": ctx.planos_moe[nome][
            "diferenca_percentual"
        ],
        "validacao_melhor": melhor_validacao,
        "tempo_treino_s": estado["tempo_treino_s"],
        "tempo_parede_s": estado["tempo_parede_s"],
        "tokens_por_segundo_treino": (
            estado["tokens_processados"] / estado["tempo_treino_s"]
        ),
        "pico_memoria_alocada_mib": estado["pico_memoria_mib"],
        "updates_ignorados_amp": estado["updates_ignorados_amp"],
        "contagens_por_bloco": estado["contagens_acumuladas"].tolist(),
        "sha256_checkpoints": {
            caminho.name: calcular_sha256(caminho) for caminho in caminhos
        },
    }

    salvar_json(execucao["pasta_saida"] / "resumo.json", resumo)
    print(json.dumps(resumo, ensure_ascii=False, indent=2))
    return resumo


def plotar_utilizacao_moe(pasta, nome):
    """Adaptada da célula 76: recebe a pasta da execução em vez de ``pasta_fase/resultados_<nome>``."""
    pasta = Path(pasta)

    with (pasta / "roteamento.csv").open(encoding="utf-8", newline="") as arquivo:
        registros = list(csv.DictReader(arquivo))

    if not registros:
        raise ValueError("O log de roteamento está vazio.")

    figura, eixos = plt.subplots(2, 2, figsize=(13, 8), sharex=True, sharey=True)

    for bloco, eixo in enumerate(eixos.flat):
        for especialista in range(8):
            serie = sorted(
                [
                    registro
                    for registro in registros
                    if int(registro["bloco"]) == bloco
                    and int(registro["especialista"]) == especialista
                ],
                key=lambda registro: int(registro["passo"]),
            )
            eixo.plot(
                [int(registro["tokens"]) / 1_000_000 for registro in serie],
                [100 * float(registro["fracao_intervalo"]) for registro in serie],
                label=f"E{especialista}",
                linewidth=1,
            )

        eixo.axhline(12.5, color="black", linestyle="--", linewidth=1)
        eixo.set_title(f"Bloco {bloco}")
        eixo.set_xlabel("Milhões de tokens processados")
        eixo.set_ylabel("Encaminhamentos no intervalo (%)")
        eixo.grid(alpha=0.2)

    figuras_legenda, nomes_legenda = eixos.flat[0].get_legend_handles_labels()
    figura.legend(figuras_legenda, nomes_legenda, loc="upper center", ncol=8)
    figura.suptitle(nome, y=1.03)
    figura.tight_layout()
    figura.savefig(
        pasta / "utilizacao_especialistas.png",
        dpi=160,
        bbox_inches="tight",
    )
    plt.show()
    plt.close(figura)


@torch.no_grad()
def gerar_amostras_moe(ctx, pasta_saida, tokenizador):
    """Adaptada de ``gerar_amostras_finais`` (célula 94) para o modelo desta execução.

    O notebook gerava, numa análise conjunta, para o vanilla e os dois MoE em
    ``analise_moe/``. Aqui: mesmo melhor checkpoint verificado por hash, mesmos prompts,
    sementes 42+i (+100 na amostragem), 60 tokens em FP32 e ``escolher_proximo_token``.
    """
    prompts = [
        "Nos últimos anos,",
        "Este trabalho tem como objetivo",
        "No contexto brasileiro,",
    ]
    pasta_saida = Path(pasta_saida)
    nome = "MoE " + ("ativos" if ctx.experimento == "treino_2_ativos" else "totais")
    resultados = []
    dispositivo = ctx.dispositivo
    dispositivos = [torch.cuda.current_device()] if dispositivo.type == "cuda" else []

    with torch.random.fork_rng(devices=dispositivos):
        modelo, _, hash_esperado, _ = carregar_modelo_verificado(
            pasta_saida, "moe_melhor.pt", moe=True
        )
        modelo = modelo.to(dispositivo).eval()

        for numero, prompt in enumerate(prompts):
            for modo in ("gulosa", "amostragem"):
                semente_geracao = 42 + numero + (100 if modo == "amostragem" else 0)
                torch.manual_seed(semente_geracao)

                ids_prompt = tokenizador.encode(prompt, add_special_tokens=False).ids
                sequencia = torch.tensor([ids_prompt], device=dispositivo, dtype=torch.long)

                for _ in range(60):
                    resposta = modelo(sequencia[:, -256:])
                    logits = resposta[0][0, -1]
                    proximo = escolher_proximo_token(logits, modo)
                    sequencia = torch.cat([sequencia, proximo], dim=1)

                continuacao = tokenizador.decode(sequencia[0, len(ids_prompt):].tolist())
                resultados.append(
                    {
                        "modelo": nome,
                        "prompt": prompt,
                        "modo": modo,
                        "semente": semente_geracao,
                        "novos_tokens": 60,
                        "temperatura": 0.9 if modo == "amostragem" else 1.0,
                        "top_k": 20 if modo == "amostragem" else 1,
                        "top_p": 0.9 if modo == "amostragem" else None,
                        "checkpoint_sha256": hash_esperado,
                        "continuacao": continuacao,
                    }
                )
                print(f"\n{nome} | {modo}\nPrompt: {prompt}\n{continuacao}\n", flush=True)
        del modelo

    gc.collect()
    if dispositivo.type == "cuda":
        torch.cuda.empty_cache()

    salvar_json(pasta_saida / "amostras_oficiais.json", resultados)
    texto = "\n\n".join(
        f"Modelo: {r['modelo']}\nPrompt: {r['prompt']}\nModo: {r['modo']}\n{r['continuacao']}"
        for r in resultados
    )
    (pasta_saida / "amostras_oficiais.txt").write_text(texto, encoding="utf-8")
    return resultados


def preparar_referencias(experimento, raiz):
    """Células 126-128 e parte da 142: referência vanilla verificada e planos MoE."""
    pasta_dados = Path(raiz) / "data"
    pasta_vanilla = Path(raiz) / PASTA_VANILLA
    faltantes = [
        str(arquivo)
        for arquivo in [pasta_dados / "tokenizer.json", pasta_dados / "train.txt",
                        pasta_dados / "val.txt", pasta_vanilla / "resumo.json",
                        pasta_vanilla / "gpt_corpus.pt"]
        if not arquivo.is_file()
    ]
    if faltantes:
        raise FileNotFoundError("Arquivos necessários ausentes: " + ", ".join(faltantes))

    resumo_vanilla = json.loads((pasta_vanilla / "resumo.json").read_text(encoding="utf-8"))
    planos_moe = planejar_moe(resumo_vanilla)
    configuracao_base = dict(resumo_vanilla["configuracao"])
    configuracao_base["usar_sdpa"] = True

    caminho_checkpoint_vanilla = pasta_vanilla / "gpt_corpus.pt"
    hash_esperado = resumo_vanilla["sha256_checkpoints"]["gpt_corpus.pt"]
    if calcular_sha256(caminho_checkpoint_vanilla) != hash_esperado:
        raise ValueError("Hash do vanilla difere do resumo.")
    checkpoint_vanilla = torch.load(caminho_checkpoint_vanilla, map_location="cpu",
                                    weights_only=True)
    referencia_vanilla = {
        chave: checkpoint_vanilla[chave]
        for chave in ["execucao", "assinatura_tokenizador", "ordem_treino", "plano"]
    }
    del checkpoint_vanilla

    return SimpleNamespace(
        experimento=experimento.interno,
        pasta_dados=pasta_dados,
        resumo_vanilla=resumo_vanilla,
        planos_moe=planos_moe,
        configuracao_base=configuracao_base,
        referencia_vanilla=referencia_vanilla,
        tamanho_contexto=configuracao_base["tamanho_contexto"],
        tamanho_lote=referencia_vanilla["execucao"]["tamanho_lote"],
        semente=referencia_vanilla["execucao"]["semente_inicial"],
        ordem_treino=referencia_vanilla["ordem_treino"].clone(),
        plano_treino=dict(referencia_vanilla["plano"]),
    )


def metadados_salvos(experimento, salvo):
    """Especificação, posição e orçamento de um checkpoint MoE."""
    especificacao = salvo.get("especificacao")
    if not isinstance(especificacao, dict) or "configuracao_moe" not in especificacao \
            or "estado" not in salvo:
        raise ErroTreino(f"{experimento.checkpoint} não está no formato MoE da fase 2.")
    return dict(especificacao), salvo["estado"]["proximo_passo"], especificacao["plano"]["passos"]


def conferir_dados_moe(ctx):
    """Conferências de ``preparar_tokens_moe`` (célula 142) sem tokenizar.

    Tokenizador, ``train.txt`` e ``val.txt`` atuais devem ser os registrados no checkpoint
    vanilla. O treino repete a conferência ao tokenizar; aqui ela é antecipada para o
    ``--dry-run`` e para a retomada.
    """
    tokenizador = Tokenizer.from_file(str(ctx.pasta_dados / "tokenizer.json"))
    tokenizador.no_padding()
    tokenizador.no_truncation()
    assinatura = hashlib.sha256(tokenizador.to_str().encode("utf-8")).hexdigest()
    if assinatura != ctx.referencia_vanilla["assinatura_tokenizador"]:
        raise ValueError("O tokenizador difere daquele usado no vanilla.")
    execucao = ctx.referencia_vanilla["execucao"]
    for nome, chave in [("train.txt", "assinatura_treino"), ("val.txt", "assinatura_validacao")]:
        if calcular_sha256(ctx.pasta_dados / nome) != execucao[chave]:
            raise ValueError(f"{nome} difere do arquivo usado no vanilla.")


def metadados_esperados(experimento, raiz, teste=None):
    """Especificação que esta execução gravaria, após conferir os dados atuais."""
    ctx = preparar_referencias(experimento, raiz)
    conferir_dados_moe(ctx)
    return especificacao_moe(ctx, experimento.interno)


def executar(experimento, raiz, pasta_saida, retomar, max_passos_sessao=None, teste=None):
    """Treina (ou retoma) um MoE e, com o orçamento completo, produz os artefatos finais."""
    ctx = preparar_referencias(experimento, raiz)
    ctx.dispositivo = torch.device(teste.dispositivo if teste else "cuda")

    tokenizador = Tokenizer.from_file(str(ctx.pasta_dados / "tokenizer.json"))
    tokenizador.no_padding()
    tokenizador.no_truncation()
    ctx.ids_treino, ctx.ids_validacao = preparar_tokens_moe(
        ctx.pasta_dados, ctx.referencia_vanilla, tokenizador
    )

    # Conferências da célula 142, explícitas para não depender de assert.
    janelas_disponiveis = (len(ctx.ids_treino) - 1) // ctx.tamanho_contexto
    passos = janelas_disponiveis // ctx.tamanho_lote
    ordem = ctx.ordem_treino
    if (
        passos != ctx.plano_treino["passos"]
        or ordem.numel() != passos * ctx.tamanho_lote
        or ordem.unique().numel() != ordem.numel()
        or ordem.min().item() < 0
        or ordem.max().item() >= janelas_disponiveis
        or passos * ctx.tamanho_lote * ctx.tamanho_contexto
        != ctx.resumo_vanilla["tokens_processados"]
    ):
        raise ValueError("Dados, ordem ou orçamento diferentes da referência vanilla.")
    print("Passos por experimento:", passos)
    print("Orçamento por experimento:", ctx.plano_treino["tokens_planejados"])

    execucao = criar_execucao_moe(ctx, experimento.interno, pasta_saida, retomar=retomar)
    passo_inicial = execucao["estado"]["proximo_passo"]
    treinar_moe(ctx, execucao, limite_passos_sessao=max_passos_sessao)
    estado = execucao["estado"]
    total = ctx.plano_treino["passos"]
    if estado["proximo_passo"] != total:
        return ResultadoSessao(passo_inicial, estado["proximo_passo"], total, False)

    finalizar_moe(ctx, execucao)
    plotar_utilizacao_moe(pasta_saida, experimento.interno)
    del execucao
    gc.collect()
    gerar_amostras_moe(ctx, pasta_saida, tokenizador)
    return ResultadoSessao(passo_inicial, total, total, True)

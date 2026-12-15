# ruff: noqa: C408
"""Execução das fases 1 (vanilla) e 3 (RMSNorm + SwiGLU) na sequência das células oficiais.

As funções ``ler_e_tokenizar``, ``carregar_ou_tokenizar``, ``criacao_loteamento``,
``comparar_com_vanilla`` e ``comparar_prompts_fase3`` são as dos notebooks com as variáveis
globais das células (``tokenizador``, ``dispositivo``, ``referencia_vanilla``) recebidas por
``ctx``. ``tests/test_train.py`` confere que, removido ``ctx``, a AST é idêntica à original.
Células de demonstração, verificação sintética de GPU e benchmark não são executadas: as
duas últimas restauravam a aleatoriedade e não alteravam o treino oficial.
"""
from __future__ import annotations

import csv
import json
import warnings
from contextlib import nullcontext
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace

import matplotlib.pyplot as plt
import torch
from tokenizers import Tokenizer
from torch.nn.attention import SDPBackend, sdpa_kernel

from llm_eval.models import (
    DatasetTokens,
    GptPequeno,
    GptRmsNormSwiGLU,
    MLPSwiGLU,
    RMSNorm,
)

from .comum import (
    LotesRetomaveis,
    WarmupCosine,
    assinatura_arquivo,
    assinatura_tokenizador,
    chave_tokenizacao,
    criar_otimizador,
    definir_semente,
    gerar_tokens,
    grafico_historico,
    salvar_cache_tokens,
    salvar_json,
    salvar_log,
)
from .fase1_3 import (
    avaliar_epoca,
    carregar_checkpoint,
    carregar_referencia_vanilla,
    ciclo_epoca,
    planejar_orcamento,
    planejar_swiglu,
    restaurar_aleatoriedade,
)
from .protocolo import (
    PASTA_VANILLA,
    ErroTreino,
    ResultadoSessao,
    assinatura_codigo_train,
)

# No notebook, a tabela é exibida com IPython; no terminal, é impressa.
display = print
Markdown = str

PROMPTS_OFICIAIS = ["Nos últimos anos,", "Este trabalho tem como objetivo", "No contexto brasileiro,"]


def ler_e_tokenizar(ctx, caminho_arquivo, limit=-1):
    with open(caminho_arquivo, encoding="utf-8", newline="") as arquivo:
        texto = arquivo.read(limit)
    if not texto.strip():
        raise ValueError(f"Arquivo vazio: {caminho_arquivo}")
    return ctx.tokenizador.encode(texto, add_special_tokens=False)


def carregar_ou_tokenizar(ctx, pasta_dados, limite_caracteres, execucao, assinatura):
    caminho = Path(pasta_dados) / "tokens_cache_fase1.pt"

    chave = chave_tokenizacao(execucao, assinatura)

    if caminho.exists():
        print("Carregando cache de tokens...", flush=True)

        cache = torch.load(caminho, map_location="cpu", weights_only=True)
        chave_salva = cache.get("chave_tokenizacao")

        if chave_salva == chave:
            return (
                SimpleNamespace(ids=cache["treino"]),
                SimpleNamespace(ids=cache["validacao"]),
            )

        print("Corpus, tokenizador ou limite mudou: recriando o cache.", flush=True)
        del cache

    conjuntos = []

    for nome in ("train.txt", "val.txt"):
        timer_inicio = perf_counter()

        print(f"Lendo e tokenizando {nome}...", flush=True)

        codificacao = ler_e_tokenizar(ctx, Path(pasta_dados) / nome, limite_caracteres)

        # Mantém somente os IDs na RAM; dispensa offsets e demais dados do Encoding.
        ids = torch.as_tensor(codificacao.ids, dtype=torch.long)
        del codificacao

        conjuntos.append(SimpleNamespace(ids=ids))

        print(
            f"{nome}: {len(ids):,} tokens em {perf_counter() - timer_inicio:.1f}s", flush=True
        )

    salvar_cache_tokens(caminho, *conjuntos, execucao, assinatura)
    print("Cache de tokens salvo.", flush=True)

    return tuple(conjuntos)


def criacao_loteamento(
    ctx,
    tokens,
    tamanho_contexto,
    passo,
    tamanho_lote,
    isTreinamento=False,
    ordem=None,
    proximo_passo=0,
    incluir_cauda=False,
):
    ids = tokens.ids if hasattr(tokens, "ids") else tokens

    dataset = DatasetTokens(ids, tamanho_contexto, passo, incluir_cauda=incluir_cauda)

    if len(dataset) == 0:
        raise ValueError("Corpus insuficiente para o contexto configurado.")

    opcoes = dict(
        num_workers=0,
        pin_memory=ctx.dispositivo.type == "cuda",
        generator=torch.Generator().manual_seed(917),
    )

    if ordem is not None:
        return torch.utils.data.DataLoader(
            dataset,
            batch_sampler=LotesRetomaveis(ordem, tamanho_lote, proximo_passo),
            **opcoes
        )

    return torch.utils.data.DataLoader(
        dataset, batch_size=tamanho_lote, shuffle=isTreinamento, **opcoes
    )


def comparar_com_vanilla(ctx, pasta_vanilla, pasta_variante, resumo_variante):
    base = json.loads((Path(pasta_vanilla) / "resumo.json").read_text(encoding="utf-8"))
    esperado_vanilla = base["sha256_checkpoints"]["gpt_corpus.pt"]
    if resumo_variante["checkpoint_vanilla_sha256"] != esperado_vanilla:
        raise ValueError("A variante usa outra execução do vanilla.")
    if (
        resumo_variante["assinatura_tokenizador"]
        != ctx.referencia_vanilla["assinatura_tokenizador"]
    ):
        raise ValueError("A variante usa outro tokenizador.")
    for pasta, resumo_atual in [
        (Path(pasta_vanilla), base),
        (Path(pasta_variante), resumo_variante),
    ]:
        for arquivo, esperado in resumo_atual["sha256_checkpoints"].items():
            if assinatura_arquivo(pasta / arquivo) != esperado:
                raise ValueError(f"Hash divergente: {pasta / arquivo}")
    if base["tokens_processados"] != resumo_variante["tokens_processados"]:
        raise ValueError("Orçamento de tokens diferente do vanilla.")
    registros = []
    for nome, resumo in [("Vanilla", base), ("RMSNorm + SwiGLU", resumo_variante)]:
        val = resumo["validacao_melhor"]
        registros.append(
            {
                "modelo": nome,
                "tokens": resumo["tokens_processados"],
                "parametros_totais": resumo["parametros_totais"],
                "loss": val["loss"],
                "perplexidade": val["perplexidade"],
                "bpb": val["bpb"],
                "tokens_s": resumo["tokens_por_segundo_treino"],
                "pico_alocado_mib": resumo["pico_memoria_alocada_mib"],
                "tempo_parede_s": resumo["tempo_parede_s"],
            }
        )
    salvar_log(Path(pasta_variante) / "comparacao_vanilla.csv", registros)
    linhas = [
        "| Modelo | Parâmetros | Loss | PPL | BPB | Tokens/s | Pico MiB | Parede s |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in registros:
        linhas.append(
            f"| {r['modelo']} | {r['parametros_totais']} | {r['loss']:.4f} | {r['perplexidade']:.2f} | {r['bpb']:.4f} | {r['tokens_s']:.0f} | {r['pico_alocado_mib']:.1f} | {r['tempo_parede_s']:.1f} |"
        )
    tabela = "\n".join(linhas)
    (Path(pasta_variante) / "comparacao_vanilla.md").write_text(
        tabela + "\n", encoding="utf-8"
    )
    display(Markdown(tabela))
    fig, axs = plt.subplots(1, 2, figsize=(13, 5))
    for nome, pasta in [
        ("Vanilla", Path(pasta_vanilla)),
        ("RMSNorm + SwiGLU", Path(pasta_variante)),
    ]:
        for eixo, arquivo, chave in [
            (axs[0], "performance.csv", "loss_treino_acumulada"),
            (axs[1], "validacao.csv", "loss"),
        ]:
            with (pasta / arquivo).open(encoding="utf-8", newline="") as entrada:
                dados = list(csv.DictReader(entrada))
            eixo.plot(
                [int(r["tokens"]) / 1e6 for r in dados],
                [float(r[chave]) for r in dados],
                label=nome,
            )
    for ax, titulo in zip(axs, ["Treino: média acumulada", "Validação"]):
        ax.set(
            title=titulo,
            xlabel="Milhões de tokens de treino",
            ylabel="Loss de linguagem",
        )
        ax.grid(alpha=0.2)
        ax.legend()
    fig.tight_layout()
    fig.savefig(Path(pasta_variante) / "curvas_comparativas.png", dpi=160)
    plt.show()
    plt.close(fig)
    return registros


def comparar_prompts_fase3(ctx, modelo_variante, pasta_vanilla, pasta_saida, dispositivo):
    prompts = [
        "Nos últimos anos,",
        "Este trabalho tem como objetivo",
        "No contexto brasileiro,",
    ]
    resumo_base = json.loads(
        (Path(pasta_vanilla) / "resumo.json").read_text(encoding="utf-8")
    )
    caminho = Path(pasta_vanilla) / "gpt_corpus_melhor.pt"
    esperado = resumo_base["sha256_checkpoints"][caminho.name]
    if assinatura_arquivo(caminho) != esperado:
        raise ValueError("Hash do melhor vanilla divergente.")
    resultados = []
    resumo_variante = json.loads(
        (Path(pasta_saida) / "resumo.json").read_text(encoding="utf-8")
    )
    if (
        resumo_variante["checkpoint_vanilla_sha256"]
        != resumo_base["sha256_checkpoints"]["gpt_corpus.pt"]
    ):
        raise ValueError(
            "A geração compara execuções de referências vanilla diferentes."
        )
    arquivo_variante = Path(pasta_saida) / "gpt_rmsnorm_swiglu_melhor.pt"
    hash_variante = resumo_variante["sha256_checkpoints"][arquivo_variante.name]
    if assinatura_arquivo(arquivo_variante) != hash_variante:
        raise ValueError("Hash do melhor checkpoint da variante divergente.")
    with torch.random.fork_rng(
        devices=[torch.cuda.current_device()] if dispositivo.type == "cuda" else []
    ):
        salvo = torch.load(caminho, map_location="cpu", weights_only=True)
        modelo_base = GptPequeno(**salvo["configuracao"]).to(dispositivo)
        modelo_base.load_state_dict(salvo["estado_modelo"], strict=True)
        del salvo
        for nome, modelo in [
            ("Vanilla", modelo_base),
            ("RMSNorm + SwiGLU", modelo_variante),
        ]:
            for indice, prompt in enumerate(prompts):
                entrada = torch.tensor(
                    [ctx.tokenizador.encode(prompt, add_special_tokens=False).ids],
                    device=dispositivo,
                    dtype=torch.long,
                )
                for modo in ["gulosa", "amostragem"]:
                    seed = 42 + indice + (100 if modo == "amostragem" else 0)
                    torch.manual_seed(seed)
                    saida = gerar_tokens(
                        modelo,
                        entrada,
                        60,
                        256,
                        temperatura=0.9 if modo == "amostragem" else 1.0,
                        top_k=20 if modo == "amostragem" else 1,
                        top_p=0.9 if modo == "amostragem" else None,
                    )
                    texto = ctx.tokenizador.decode(saida[0, entrada.shape[1] :].tolist())
                    resultados.append(
                        {
                            "modelo": nome,
                            "prompt": prompt,
                            "modo": modo,
                            "semente": seed,
                            "novos_tokens": 60,
                            "checkpoint_sha256": esperado
                            if nome == "Vanilla"
                            else hash_variante,
                            "temperatura": 0.9 if modo == "amostragem" else 1.0,
                            "top_k": 20 if modo == "amostragem" else 1,
                            "top_p": 0.9 if modo == "amostragem" else None,
                            "continuacao": texto,
                        }
                    )
                    print(f"{nome} | {modo} | {prompt}\n{texto}\n", flush=True)
        del modelo_base
    salvar_json(Path(pasta_saida) / "amostras_comparativas.json", resultados)
    (Path(pasta_saida) / "amostras_comparativas.txt").write_text(
        "\n\n".join(
            f"{r['modelo']} | {r['modo']} | {r['prompt']}\n{r['continuacao']}"
            for r in resultados
        ),
        encoding="utf-8",
    )
    return resultados


def preparar(experimento, raiz, teste=None):
    """Lê referências, dados e tokenizador e monta configuração e ``execucao`` sem gravar nada.

    Reproduz as células de configuração (fase 1: 110-121; fase 3: 131-143).
    """
    fase3 = experimento.fase == "fase3"
    dispositivo = torch.device(teste.dispositivo if teste else "cuda")
    usar_amp = dispositivo.type == "cuda"
    usar_fused = dispositivo.type == "cuda"
    usar_compile = dispositivo.type == "cuda"
    pasta_dados = Path(raiz) / "data"
    referencia_vanilla = resumo_vanilla = plano_parametros = None
    pasta_vanilla = Path(raiz) / PASTA_VANILLA

    faltantes = [
        str(pasta_dados / nome)
        for nome in ("tokenizer.json", "train.txt", "val.txt")
        if not (pasta_dados / nome).is_file()
    ]
    if fase3 and not (pasta_vanilla / "resumo.json").is_file():
        faltantes.append(str(pasta_vanilla / "resumo.json"))
    if faltantes:
        raise FileNotFoundError("Arquivos necessários ausentes: " + ", ".join(faltantes))

    if fase3:
        referencia_vanilla = carregar_referencia_vanilla(pasta_vanilla)
        resumo_vanilla = referencia_vanilla["resumo"]
        configuracao_base = dict(referencia_vanilla["configuracao"])
        semente = referencia_vanilla["execucao"]["semente_inicial"]
        tamanho_lote = referencia_vanilla["execucao"]["tamanho_lote"]
    else:
        semente = 42
        tamanho_lote = teste.tamanho_lote if teste else 8

    tokenizador = Tokenizer.from_file(str(pasta_dados / "tokenizer.json"))
    tokenizador.no_padding()
    tokenizador.no_truncation()
    assinatura = assinatura_tokenizador(tokenizador)

    if fase3:
        if assinatura != referencia_vanilla["assinatura_tokenizador"]:
            raise ValueError("Tokenizador diferente do vanilla.")
        if not teste and tokenizador.get_vocab_size(with_added_tokens=True) != 16000:
            raise ValueError("Use o tokenizador de referência de 16k.")
        plano_parametros = planejar_swiglu(configuracao_base, resumo_vanilla["parametros_totais"])
        configuracao = dict(
            configuracao_base,
            dimensao_interna=plano_parametros["dimensao_interna"],
            epsilon_rms=1e-5,
            tipo_modelo="rmsnorm_swiglu",
        )
    else:
        configuracao = {
            "tamanho_vocabulario": tokenizador.get_vocab_size(with_added_tokens=True),
            "tamanho_contexto": 256, "dimensao": 256, "qtd_cabecas": 4,
            "qtd_blocos": 4, "dropout": 0.1, "usar_sdpa": True,
        }
        if teste:
            configuracao.update(teste.configuracao)
        elif configuracao["tamanho_vocabulario"] != 16000:
            raise ValueError("A atividade requer o tokenizador de referência de 16 mil tokens.")

    execucao = {
        "assinatura_treino": assinatura_arquivo(pasta_dados / "train.txt"),
        "assinatura_validacao": assinatura_arquivo(pasta_dados / "val.txt"),
        "limite_caracteres": -1,
        "tamanho_lote": tamanho_lote,
        "passo": configuracao["tamanho_contexto"],
        "semente_inicial": semente,
        "usar_amp": usar_amp,
        "usar_fused": usar_fused,
        "usar_compile": usar_compile,
        "demonstracao": bool(teste),
        "bytes_validacao": (pasta_dados / "val.txt").stat().st_size,
        "assinatura_codigo": assinatura_codigo_train(),
        "pytorch": str(torch.__version__),
    }
    if fase3:
        execucao.update(
            experimento="treino_4_rmsnorm_swiglu",
            checkpoint_vanilla_sha256=referencia_vanilla["checkpoint_sha256"],
        )
        for chave in ["assinatura_treino", "assinatura_validacao", "tamanho_lote", "passo",
                      "semente_inicial"]:
            if execucao[chave] != referencia_vanilla["execucao"][chave]:
                raise ValueError(f"Dados ou protocolo diferentes do vanilla: {chave}")

    return SimpleNamespace(
        fase3=fase3, dispositivo=dispositivo, usar_amp=usar_amp, usar_fused=usar_fused,
        usar_compile=usar_compile, pasta_dados=pasta_dados, pasta_vanilla=pasta_vanilla,
        referencia_vanilla=referencia_vanilla, resumo_vanilla=resumo_vanilla,
        plano_parametros=plano_parametros, semente=semente, tamanho_lote=tamanho_lote,
        tokenizador=tokenizador, assinatura=assinatura, configuracao=configuracao,
        execucao=execucao,
    )


def metadados_salvos(experimento, salvo):
    """Metadados comparáveis, posição e orçamento de um checkpoint formato 4."""
    if salvo.get("versao_formato") != 4 or "execucao" not in salvo or not salvo.get("plano"):
        raise ErroTreino(f"{experimento.checkpoint} não está no formato 4 das fases 1/3.")
    atual = dict(salvo["execucao"], configuracao=salvo["configuracao"],
                 assinatura_tokenizador=salvo.get("assinatura_tokenizador"))
    return atual, salvo["proximo_passo"], salvo["plano"]["passos"]


def metadados_esperados(experimento, raiz, teste=None):
    """Metadados que esta execução gravaria, para comparar com um checkpoint existente."""
    p = preparar(experimento, raiz, teste)
    return dict(p.execucao, configuracao=p.configuracao, assinatura_tokenizador=p.assinatura)


def executar(experimento, raiz, pasta_saida, retomar, max_passos_sessao=None, teste=None):
    """Treina (ou retoma) e, com o orçamento completo, produz os artefatos finais da fase."""
    p = preparar(experimento, raiz, teste)
    fase3, dispositivo = p.fase3, p.dispositivo
    usar_amp, usar_fused, usar_compile = p.usar_amp, p.usar_fused, p.usar_compile
    tokenizador, tamanho_lote = p.tokenizador, p.tamanho_lote
    referencia_vanilla, pasta_vanilla = p.referencia_vanilla, p.pasta_vanilla
    ctx = SimpleNamespace(dispositivo=dispositivo, tokenizador=tokenizador,
                          referencia_vanilla=referencia_vanilla)
    if fase3 and dispositivo.type == "cuda" and not torch.backends.cuda.is_flash_attention_available():
        raise RuntimeError("O treino oficial requer o ambiente WSL CUDA com FlashAttention.")

    definir_semente(p.semente)

    pasta_saida = Path(pasta_saida)
    pasta_saida.mkdir(parents=True, exist_ok=True)
    caminho_checkpoint = pasta_saida / experimento.checkpoint
    caminho_log = pasta_saida / "performance.csv"

    checkpoint = carregar_checkpoint(caminho_checkpoint, retomar, p.configuracao)
    configuracao = checkpoint["configuracao"]
    if configuracao["tamanho_vocabulario"] != tokenizador.get_vocab_size(with_added_tokens=True):
        raise ValueError(
            "Vocabulário do checkpoint difere do tokenizador. Use o tokenizador original."
        )

    assinatura = p.assinatura
    if checkpoint.get("assinatura_tokenizador") not in (None, assinatura):
        raise ValueError(
            "O tokenizador mudou desde o checkpoint; não se pode reutilizar esses pesos com outros IDs."
        )
    if checkpoint["estado_modelo"] and not checkpoint.get("assinatura_tokenizador"):
        warnings.warn("Checkpoint antigo sem assinatura: confirme que o tokenizador é o original.")
    checkpoint["assinatura_tokenizador"] = assinatura

    execucao = p.execucao
    if checkpoint.get("execucao") and checkpoint["execucao"] != execucao:
        raise ValueError(
            "Dados, código ou configuração mudaram; use outra pasta de saída para novo experimento."
        )
    checkpoint["execucao"] = dict(execucao)

    inicio = perf_counter()
    tokens_treino, tokens_validacao = carregar_ou_tokenizar(
        ctx, p.pasta_dados, -1, execucao, assinatura
    )
    print(
        f"Preparação concluída em {perf_counter() - inicio:.1f}s | "
        f"dispositivo: {dispositivo} | treino: {len(tokens_treino.ids):,} tokens | "
        f"validação: {len(tokens_validacao.ids):,} tokens"
    )

    plano = planejar_orcamento(tokens_treino, configuracao["tamanho_contexto"], tamanho_lote)
    if fase3 and (
        plano != referencia_vanilla["plano"]
        or plano["tokens_planejados"] != p.resumo_vanilla["tokens_processados"]
    ):
        raise ValueError("Orçamento diferente do vanilla.")
    if checkpoint["plano"] is not None and checkpoint["plano"] != plano:
        raise ValueError("O orçamento difere do checkpoint.")
    checkpoint["plano"] = dict(plano)

    if fase3:
        ordem_referencia = referencia_vanilla["ordem_treino"]
        if checkpoint["ordem_treino"] is None:
            checkpoint["ordem_treino"] = ordem_referencia.clone()
        if not torch.equal(checkpoint["ordem_treino"], ordem_referencia):
            raise ValueError("Ordem das janelas diferente do vanilla.")
    elif checkpoint["ordem_treino"] is None:
        qtd_janelas = len(DatasetTokens(tokens_treino.ids, configuracao["tamanho_contexto"],
                                        configuracao["tamanho_contexto"]))
        ordem = torch.randperm(qtd_janelas, generator=torch.Generator().manual_seed(p.semente))
        checkpoint["ordem_treino"] = ordem[:plano["passos"] * tamanho_lote]

    dataloader_validacao = criacao_loteamento(
        ctx, tokens_validacao, configuracao["tamanho_contexto"],
        configuracao["tamanho_contexto"], tamanho_lote, incluir_cauda=True,
    )

    scaler = torch.amp.GradScaler("cuda", enabled=usar_amp)
    if fase3:
        gpt_corpus = GptRmsNormSwiGLU(**configuracao).to(dispositivo)
        parametros_reais = sum(p_.numel() for p_ in gpt_corpus.parameters())
        if (
            parametros_reais != p.plano_parametros["parametros_planejados"]
            or sum(isinstance(m, RMSNorm) for m in gpt_corpus.modules())
            != 2 * configuracao["qtd_blocos"] + 1
            or sum(isinstance(m, MLPSwiGLU) for m in gpt_corpus.modules())
            != configuracao["qtd_blocos"]
        ):
            raise ValueError("Arquitetura RMSNorm + SwiGLU diferente do planejamento.")
        gpt_corpus_adamw = criar_otimizador(
            gpt_corpus, fused=usar_fused, lr=referencia_vanilla["scheduler"]["lr_max"]
        )
        scheduler = WarmupCosine(gpt_corpus_adamw, **referencia_vanilla["scheduler"])
    else:
        gpt_corpus = GptPequeno(**configuracao).to(dispositivo)
        parametros = [{"params": [], "weight_decay": 0.1}, {"params": [], "weight_decay": 0.0}]
        for parametro in gpt_corpus.parameters():
            tem_decay = parametro.ndim >= 2
            parametros[0 if tem_decay else 1]["params"].append(parametro)
        gpt_corpus_adamw = torch.optim.AdamW(parametros, lr=0.0003, fused=usar_fused)
        warmup_passos = min(plano["passos"] - 1, max(1, round(0.1 * plano["passos"])))
        scheduler = WarmupCosine(gpt_corpus_adamw, plano["passos"], warmup_passos)
    print("Plano:", plano)
    print(f"Parâmetros: {sum(p_.numel() for p_ in gpt_corpus.parameters()):,}")

    historico_treino = checkpoint["historico"]["treino"]
    historico_validacao = checkpoint["historico"]["validacao"]
    historico_performance = checkpoint.get("historico_performance", [])
    if checkpoint["estado_modelo"]:
        gpt_corpus.load_state_dict(checkpoint["estado_modelo"], strict=True)
    if checkpoint["estado_otimizador"]:
        gpt_corpus_adamw.load_state_dict(checkpoint["estado_otimizador"])
        for grupo in gpt_corpus_adamw.param_groups:
            grupo["fused"] = usar_fused
    if checkpoint.get("estado_scaler") and usar_amp:
        scaler.load_state_dict(checkpoint["estado_scaler"])
    restaurar_aleatoriedade(checkpoint)
    if checkpoint["estado_scheduler"]:
        scheduler.load_state_dict(checkpoint["estado_scheduler"])
        if scheduler.proximo_passo != checkpoint["proximo_passo"]:
            raise ValueError("Scheduler e próximo passo do checkpoint divergem.")
    for chave_estado in ["estado_modelo", "estado_otimizador", "estado_scheduler", "estado_scaler"]:
        checkpoint[chave_estado] = {}

    if usar_compile:
        gpt_compilado = torch.compile(gpt_corpus, fullgraph=True) if fase3 else torch.compile(gpt_corpus)
    else:
        gpt_compilado = gpt_corpus
    print("AMP:", usar_amp, "| SDPA:", configuracao["usar_sdpa"], "| AdamW fused:", usar_fused,
          "| compile:", usar_compile)

    passo_inicial = checkpoint["proximo_passo"]
    flash = fase3 and dispositivo.type == "cuda"
    with sdpa_kernel(SDPBackend.FLASH_ATTENTION) if flash else nullcontext():
        dataloader_treinamento = criacao_loteamento(
            ctx, tokens_treino, configuracao["tamanho_contexto"],
            configuracao["tamanho_contexto"], tamanho_lote, isTreinamento=True,
            ordem=checkpoint["ordem_treino"], proximo_passo=checkpoint["proximo_passo"],
        )
        ciclo_epoca(
            gpt_compilado, gpt_corpus_adamw, dataloader_treinamento, dataloader_validacao,
            historico_treino, historico_validacao, historico_performance, dispositivo, scaler,
            qtd_epocas=1, usar_amp=usar_amp, caminho_checkpoint=caminho_checkpoint,
            checkpoint_anterior=checkpoint, caminho_log=caminho_log, intervalo_progresso=50,
            scheduler=scheduler, checkpoint_cada=500, parar_apos=max_passos_sessao,
        )
    if checkpoint["validacoes"]:
        grafico_historico(("Treino", historico_treino), ("Validação", historico_validacao),
                          caminho=pasta_saida / "historico.png",
                          tokens=[r["tokens"] for r in checkpoint["validacoes"]])

    completo = checkpoint["proximo_passo"] == plano["passos"]
    if not completo:
        salvar_log(caminho_log, historico_performance)
        return ResultadoSessao(passo_inicial, checkpoint["proximo_passo"], plano["passos"], False)

    if not fase3:
        _gerar_textos_fase1(gpt_corpus, tokenizador, configuracao, dispositivo, pasta_saida)
    salvar_log(caminho_log, historico_performance)

    melhor_checkpoint = carregar_checkpoint(pasta_saida / experimento.melhor,
                                            configuracao=configuracao)
    classe = GptRmsNormSwiGLU if fase3 else GptPequeno
    modelo_final = classe(**melhor_checkpoint["configuracao"]).to(dispositivo)
    modelo_final.load_state_dict(melhor_checkpoint["estado_modelo"], strict=True)
    with sdpa_kernel(SDPBackend.FLASH_ATTENTION) if flash else nullcontext():
        metricas_finais = avaliar_epoca(modelo_final, dataloader_validacao, dispositivo, usar_amp,
                                        intervalo_progresso=0,
                                        bytes_utf8=execucao["bytes_validacao"],
                                        retornar_metricas=True)
    print("Melhor checkpoint, passo:", melhor_checkpoint["proximo_passo"])
    print("Validação:", metricas_finais)

    parametros_totais = sum(parametro.numel() for parametro in gpt_corpus.parameters())
    tempo_treino = checkpoint["tempo_treino_s"]
    resumo = {}
    if fase3:
        resumo.update({
            "experimento": "treino_4_rmsnorm_swiglu",
            "modificacao": "RMSNorm + SwiGLU, efeito conjunto",
            "planejamento_parametros": p.plano_parametros,
            "checkpoint_vanilla_sha256": referencia_vanilla["checkpoint_sha256"],
            "assinatura_tokenizador": assinatura,
            "execucao": execucao,
        })
    resumo.update({
        "modo_demonstracao": bool(teste),
        "dispositivo": str(dispositivo),
        "pytorch": str(torch.__version__),
        "configuracao": configuracao,
        "epocas_concluidas": checkpoint["epocas_adicionais"],
        "plano": plano,
        "tokens_processados": checkpoint["tokens_processados"],
        "validacao_melhor": metricas_finais,
        "tempo_treino_s": tempo_treino,
        "tempo_parede_s": checkpoint["tempo_parede_s"],
        "updates_ignorados_amp": checkpoint["updates_ignorados_amp"],
        "parametros_totais": parametros_totais,
        "parametros_ativos_convencao_densa": parametros_totais,
        "convencao_parametros_ativos": "Todos os parâmetros do modelo denso",
        "pico_memoria_alocada_mib": checkpoint["pico_memoria_mib"],
        "tokens_por_segundo_treino": (
            checkpoint["tokens_processados"] / tempo_treino if tempo_treino > 0 else None
        ),
    })
    resumo["sha256_checkpoints"] = {
        caminho.name: assinatura_arquivo(caminho)
        for caminho in [caminho_checkpoint, pasta_saida / experimento.melhor]
    }
    salvar_json(pasta_saida / "resumo.json", resumo)
    print(json.dumps(resumo, ensure_ascii=False, indent=2))

    if fase3:
        comparar_com_vanilla(ctx, pasta_vanilla, pasta_saida, resumo)
        comparar_prompts_fase3(ctx, modelo_final, pasta_vanilla, pasta_saida, dispositivo)
    return ResultadoSessao(passo_inicial, checkpoint["proximo_passo"], plano["passos"], True)


def _gerar_textos_fase1(gpt_corpus, tokenizador, configuracao, dispositivo, pasta_saida):
    """Células 147-157 da fase 1: gerações com o modelo final e a aleatoriedade em curso."""
    texto_inicial = "Este trabalho tem como objetivo"
    tokens_id_texto_inicial = tokenizador.encode(texto_inicial).ids
    tensor_texto_inicial = torch.tensor([tokens_id_texto_inicial], dtype=torch.long,
                                        device=dispositivo)
    tokens_previstos = gerar_tokens(gpt_corpus, tensor_texto_inicial, 30,
                                    configuracao["tamanho_contexto"], top_k=1, top_p=None)
    texto_guloso = tokenizador.decode(tokens_previstos[0].tolist())
    print("Geração gulosa:", texto_guloso)
    tokens_previstos = gerar_tokens(gpt_corpus, tensor_texto_inicial, 30,
                                    configuracao["tamanho_contexto"], temperatura=0.9,
                                    top_k=min(20, configuracao["tamanho_vocabulario"]), top_p=0.9)
    texto_amostrado = tokenizador.decode(tokens_previstos[0].tolist())
    print("Geração por amostragem:", texto_amostrado)
    (pasta_saida / "geracao.txt").write_text(
        f"Prompt: {texto_inicial}\nGulosa: {texto_guloso}\nAmostrada: {texto_amostrado}\n",
        encoding="utf-8",
    )

    conjunto_texto = [
        "O gato dorme na cadeira. A menina lê um livro.",
        "O aluno estuda linguagem e aprende a programar.",
        "Este trabalho tem como objetivo estudar modelos de linguagem.",
        "A atenção combina informações dos tokens anteriores.",
        "Uma rede neural aprende padrões durante o treinamento.",
        "O professor explica o conteúdo e o aluno escreve no caderno.",
    ]
    resultados = []
    for texto in conjunto_texto:
        tensor_texto = torch.tensor([tokenizador.encode(texto).ids], dtype=torch.long,
                                    device=dispositivo)
        tokens_previstos = gerar_tokens(gpt_corpus, tensor_texto, 30,
                                        configuracao["tamanho_contexto"], top_k=1, top_p=None)
        texto_guloso = tokenizador.decode(tokens_previstos[0].tolist())
        linhas = [f"Prompt: {texto}", f"Geração gulosa: {texto_guloso}"]
        for numero in range(1, 4):
            tokens_previstos = gerar_tokens(
                gpt_corpus, tensor_texto, 30, configuracao["tamanho_contexto"],
                temperatura=0.9, top_k=min(20, configuracao["tamanho_vocabulario"]), top_p=0.9,
            )
            texto_amostrado = tokenizador.decode(tokens_previstos[0].tolist())
            linhas.append(f"Amostragem {numero}: {texto_amostrado}")
        resultado = "\n".join(linhas)
        print(resultado, end="\n\n")
        resultados.append(resultado)
    (pasta_saida / "geracao_avaliacao.txt").write_text("\n\n".join(resultados), encoding="utf-8")

    resultados_oficiais = []
    for texto in PROMPTS_OFICIAIS:
        entrada = torch.tensor([tokenizador.encode(texto, add_special_tokens=False).ids],
                               device=dispositivo)
        for nome, top_k, top_p in [("gulosa", 1, None),
                                   ("amostragem", min(20, configuracao["tamanho_vocabulario"]), 0.9)]:
            saida = gerar_tokens(gpt_corpus, entrada, 60, configuracao["tamanho_contexto"],
                                 temperatura=0.9 if nome == "amostragem" else 1.0,
                                 top_k=top_k, top_p=top_p)
            continuacao = tokenizador.decode(saida[0, entrada.shape[1]:].tolist())
            print(f"Prompt: {texto} | {nome}\n{continuacao}\n")
            resultados_oficiais.append({"prompt": texto, "modo": nome, "continuacao": continuacao})
    salvar_json(pasta_saida / "amostras_oficiais.json", resultados_oficiais)

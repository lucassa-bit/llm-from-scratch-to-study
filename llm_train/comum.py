# ruff: noqa: C408
"""Definições compartilhadas pelas fases 1, 3 e 4, copiadas literalmente dos notebooks.

Origem do texto: ``fase-1/gpt_vanilla_fase1.ipynb``. ``tests/test_train.py`` confere por AST
que cada definição é idêntica nos notebooks das fases 1, 3 e 4 (``WarmupCosine`` difere na
fase 2/4 apenas pelo nome de uma variável local; ``LotesRetomaveis`` e ``sincronizar`` são
idênticos nas quatro fases). Não editar: alterações mudam a assinatura de código do train.py.
"""
import csv
import hashlib
import json
import math
import random
import sys
from contextlib import nullcontext
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import torch


def definir_semente(semente=42):
    random.seed(semente)
    torch.manual_seed(semente)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(semente)


def contexto_amp(dispositivo, usar_amp):
    # CPU permanece em float32. Na GPU, usa float16 com GradScaler.
    if dispositivo.type == "cuda" and usar_amp:
        return torch.autocast(device_type="cuda", dtype=torch.float16)
    return nullcontext()


def sincronizar(dispositivo):
    if dispositivo.type == "cuda":
        torch.cuda.synchronize(dispositivo)


def perplexidade(erro):
    return math.exp(erro) if erro < 709 else float("inf")


def assinatura_tokenizador(tokenizador):
    return hashlib.sha256(tokenizador.to_str().encode("utf-8")).hexdigest()


def assinatura_arquivo(caminho):
    resumo = hashlib.sha256()
    with Path(caminho).open("rb") as arquivo:
        for bloco in iter(lambda: arquivo.read(1024 * 1024), b""):
            resumo.update(bloco)
    return resumo.hexdigest()


def chave_tokenizacao(execucao, assinatura):
    return {
        "assinatura_treino": execucao["assinatura_treino"],
        "assinatura_validacao": execucao["assinatura_validacao"],
        "limite_caracteres": execucao["limite_caracteres"],
        "tokenizador": assinatura,
    }


def salvar_cache_tokens(caminho, tokens_treino, tokens_validacao, execucao, assinatura):
    caminho = Path(caminho)

    caminho.parent.mkdir(parents=True, exist_ok=True)
    temporario = caminho.with_suffix(caminho.suffix + ".tmp")

    torch.save({
        "chave_tokenizacao": chave_tokenizacao(execucao, assinatura),
        "treino": torch.as_tensor(tokens_treino.ids, dtype=torch.long).cpu(),
        "validacao": torch.as_tensor(tokens_validacao.ids, dtype=torch.long).cpu(),
    }, temporario)

    temporario.replace(caminho)


def filtrar_top_k(sequencia, top_k=1):
    if (
        isinstance(top_k, bool)
        or not isinstance(top_k, int)
        or not 1 <= top_k <= sequencia.shape[-1]
    ):
        raise ValueError("top_k deve ser inteiro entre 1 e o tamanho do vocabulário.")

    valores, indices = sequencia.topk(top_k, dim=-1)
    return torch.full_like(sequencia, float("-inf")).scatter(-1, indices, valores)


def filtrar_top_p(sequencia, top_p=1.0):
    if not math.isfinite(top_p) or not 0 < top_p <= 1:
        raise ValueError("top_p deve estar entre 0 (exclusivo) e 1.")

    valores, indices = torch.sort(sequencia, descending=True, dim=-1)
    acumuladas = torch.softmax(valores, dim=-1).cumsum(dim=-1)
    remover = acumuladas > top_p

    # Mantém o primeiro candidato que cruza o limiar e pelo menos um token.
    remover[..., 1:] = remover[..., :-1].clone()
    remover[..., 0] = False

    valores = valores.masked_fill(remover, float("-inf"))
    return torch.full_like(sequencia, float("-inf")).scatter(-1, indices, valores)


def validar_geracao(
    modelo,
    sequencia_inicial,
    quantidade_novos_tokens,
    tamanho_contexto,
    temperatura,
    top_k,
    top_p,
    token_fim,
):
    if not math.isfinite(temperatura) or temperatura <= 0:
        raise ValueError("Temperatura precisa ser finita e maior que zero.")
    if not isinstance(quantidade_novos_tokens, int) or quantidade_novos_tokens < 0:
        raise ValueError("quantidade_novos_tokens deve ser um inteiro não negativo.")
    if not isinstance(tamanho_contexto, int) or tamanho_contexto <= 0:
        raise ValueError("tamanho_contexto deve ser um inteiro positivo.")
    if sequencia_inicial.ndim != 2 or min(sequencia_inicial.shape) == 0:
        raise ValueError(
            "A sequência precisa ter formato [lote, tokens] e não pode estar vazia."
        )

    base = getattr(modelo, "_orig_mod", modelo)
    if tamanho_contexto > base.embedding_posicoes.num_embeddings:
        raise ValueError("Contexto excede a capacidade do modelo.")

    vocab = base.embedding_tokens.num_embeddings
    if top_k is not None and (
        isinstance(top_k, bool) or not isinstance(top_k, int) or not 1 <= top_k <= vocab
    ):
        raise ValueError("top_k inválido para este vocabulário.")
    if top_p is not None and (not math.isfinite(top_p) or not 0 < top_p <= 1):
        raise ValueError("top_p deve estar entre 0 (exclusivo) e 1.")
    if token_fim is not None and not 0 <= token_fim < vocab:
        raise ValueError("token_fim fora do vocabulário.")


@torch.no_grad()
def gerar_tokens(
    modelo,
    sequencia_inicial,
    quantidade_novos_tokens,
    tamanho_contexto,
    temperatura=1.0,
    top_k=1,
    top_p=1.0,
    token_fim=None,
):
    validar_geracao(
        modelo,
        sequencia_inicial,
        quantidade_novos_tokens,
        tamanho_contexto,
        temperatura,
        top_k,
        top_p,
        token_fim,
    )

    estava_treinando = modelo.training
    modelo.eval()

    sequencia = (
        sequencia_inicial.detach()
        .clone()
        .to(next(modelo.parameters()).device, dtype=torch.long)
    )

    finalizadas = torch.zeros(
        sequencia.shape[0], device=sequencia.device, dtype=torch.bool
    )

    try:
        for _ in range(quantidade_novos_tokens):
            contexto = sequencia[:, -tamanho_contexto:]
            logits = modelo(contexto)[:, -1, :].float() / temperatura

            if top_k is not None:
                logits = filtrar_top_k(logits, top_k)

            if top_p is not None:
                logits = filtrar_top_p(logits, top_p)

            previsao = torch.multinomial(torch.softmax(logits, dim=-1), num_samples=1)

            if token_fim is not None:
                previsao[finalizadas] = token_fim
                finalizadas |= previsao.squeeze(-1).eq(token_fim)

            sequencia = torch.cat((sequencia, previsao), dim=1)

            if token_fim is not None and finalizadas.all():
                break

    finally:
        modelo.train(estava_treinando)

    return sequencia


def salvar_log(caminho, historico):
    if not historico:
        return

    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    temporario = caminho.with_suffix(caminho.suffix + ".tmp")

    with temporario.open("w", newline="", encoding="utf-8") as arquivo:
        tabela = csv.DictWriter(arquivo, fieldnames=list(historico[0]))
        tabela.writeheader()
        tabela.writerows(historico)

    temporario.replace(caminho)


def grafico_historico(*historicos, caminho=None, tokens=None):
    figura, eixo = plt.subplots()

    for nome, valores in historicos:
        eixo.plot(tokens if tokens is not None else range(len(valores)), valores, label=nome)

    eixo.set(xlabel="Tokens de treino consumidos" if tokens is not None else "Validação", ylabel="Cross-entropy média")
    eixo.legend();figura.tight_layout()

    if caminho is not None:
        Path(caminho).parent.mkdir(parents=True, exist_ok=True)
        figura.savefig(caminho, dpi=150)

    plt.show();plt.close(figura)


def salvar_json(caminho, dados):
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    temporario = caminho.with_suffix(caminho.suffix + ".tmp")
    temporario.write_text(
        json.dumps(dados, ensure_ascii=False, indent=2, allow_nan=False),
        encoding="utf-8",
    )
    temporario.replace(caminho)


def ambiente(dispositivo):
    return {
        "python": sys.version.split()[0],
        "pytorch": str(torch.__version__),
        "cuda_runtime": torch.version.cuda,
        "dispositivo": str(dispositivo),
        "gpu": (
            torch.cuda.get_device_name(dispositivo)
            if dispositivo.type == "cuda"
            else None
        ),
    }


def criar_otimizador(modelo, fused=False, lr=3e-4):
    grupos = [{'params': [], 'weight_decay': 0.1}, {'params': [], 'weight_decay': 0.0}]

    for p in modelo.parameters():
        if p.requires_grad:
            grupos[0 if p.ndim >= 2 else 1]['params'].append(p)

    return torch.optim.AdamW(grupos, lr=lr, fused=fused)


def assinatura_implementacao(caminho):
    documento = json.loads(Path(caminho).read_text(encoding="utf-8"))

    fontes = ["".join(c.get("source", [])) for c in documento["cells"]
              if c.get("cell_type") == "code" and "implementacao" in c.get("metadata", {}).get("tags", [])]

    return hashlib.sha256("\n\n".join(fontes).encode("utf-8")).hexdigest()


class WarmupCosine:
    """Scheduler por passo consumido. Estado explícito para retomada auditável."""

    def __init__(
        self,
        otimizador,
        total_passos,
        warmup_passos,
        lr_max=3e-4,
        lr_min=3e-5,
        lr_inicial=3e-5,
    ):
        self.otimizador = otimizador
        self.configuracao = dict(
            total_passos=total_passos,
            warmup_passos=warmup_passos,
            lr_max=lr_max,
            lr_min=lr_min,
            lr_inicial=lr_inicial,
        )
        self.proximo_passo = 0
        self.aplicar()

    def taxa(self, passo):
        config = self.configuracao
        if config["warmup_passos"] and passo < config["warmup_passos"]:
            fracao = (passo + 1) / config["warmup_passos"]
            return (
                config["lr_inicial"]
                + (config["lr_max"] - config["lr_inicial"]) * fracao
            )
        denominador = max(1, config["total_passos"] - config["warmup_passos"] - 1)
        fracao = min(1.0, max(0.0, (passo - config["warmup_passos"]) / denominador))
        return config["lr_min"] + 0.5 * (config["lr_max"] - config["lr_min"]) * (
            1 + math.cos(math.pi * fracao)
        )

    def aplicar(self):
        for grupo in self.otimizador.param_groups:
            grupo["lr"] = self.taxa(self.proximo_passo)

    def step(self):
        self.proximo_passo += 1
        self.aplicar()

    def state_dict(self):
        return {"configuracao": self.configuracao, "proximo_passo": self.proximo_passo}

    def load_state_dict(self, estado):
        if estado["configuracao"] != self.configuracao:
            raise ValueError("Scheduler incompatível com o plano salvo.")
        self.proximo_passo = estado["proximo_passo"]
        self.aplicar()


class LotesRetomaveis(torch.utils.data.Sampler):
    """A ordem completa e o próximo passo são persistidos no checkpoint."""

    def __init__(self, ordem, tamanho_lote, proximo_passo=0):
        self.ordem = ordem
        self.lote = tamanho_lote
        self.proximo = proximo_passo

    def __iter__(self):
        for passo in range(self.proximo, len(self.ordem) // self.lote):
            yield self.ordem[passo * self.lote : (passo + 1) * self.lote].tolist()

    def __len__(self):
        return len(self.ordem) // self.lote - self.proximo

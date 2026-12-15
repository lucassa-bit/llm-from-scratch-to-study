"""Testes do train.py: fidelidade aos notebooks e protocolo com modelos pequenos em CPU.

Os treinos daqui usam ``OpcoesTeste`` (CPU, dimensões mínimas, contexto 256) em uma raiz
temporária com corpus e tokenizador sintéticos. Eles conferem a lógica de orçamento,
retomada e artefatos; não substituem o treino oficial em CUDA.
"""

import ast
import contextlib
import csv
import dataclasses
import functools
import hashlib
import io
import json
import os
import random
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import torch
from tokenizers import (
    AddedToken,
    Tokenizer,
    decoders,
    models,
    pre_tokenizers,
    processors,
    trainers,
)

from llm_eval import evaluator
from llm_train import cli, executar_fase1_3, protocolo
from llm_train.comum import assinatura_implementacao
from llm_train.protocolo import EXPERIMENTOS, PASTA_VANILLA, ErroTreino, OpcoesTeste

RAIZ = Path(__file__).resolve().parents[1]
torch.set_num_threads(1)

NOMES = ["vanilla", "moe-ativos", "moe-totais", "rmsnorm-swiglu", "mla", "mtp", "vocab-8k",
         "vocab-32k"]
PROMPTS = ["Nos últimos anos,", "Este trabalho tem como objetivo", "No contexto brasileiro,"]

# ---------------------------------------------------------------------------------------
# Fidelidade das definições extraídas


F1 = "fase-1/gpt_vanilla_fase1.ipynb"
F2 = "fase-2/gpt_moe_fase2.ipynb"
F3 = "fase-3/gpt_rmsnorm_swiglu_fase3.ipynb"
F4 = [f"fase-4-opcionais/gpt_{n}_fase4.ipynb" for n in ("mla", "mtp", "vocab_8k", "vocab_32k")]

# Módulos consultados, em ordem, para cada fluxo (como no import dos executores).
MODULOS_DO_FLUXO = {
    F1: ["fase1_3", "comum", "executar_fase1_3"],
    F3: ["fase1_3", "comum", "executar_fase1_3"],
    F2: ["moe", "executar_moe", "comum"],
    **{nb: ["opcionais", "executar_opcionais", "comum"] for nb in F4},
}

# Definições que o comando de treino não usa: demonstrações, benchmarks, verificações
# sintéticas (restauram a aleatoriedade) e análises entre modelos.
BENCHMARKS = {"normalizacao", "treinar_epoca", "lote_benchmark", "sondar_operadores_sdpa",
              "criar_stack_benchmark", "aquecer", "medir_passos", "rodar_etapa_benchmark",
              "medir_otimizacoes", "AtencaoCausal", "AtencaoMultiplasCabecas"}
NAO_USADAS = {
    F1: BENCHMARKS,
    F3: BENCHMARKS | {"verificar_pipeline_gpu"},
    F2: {"fontes_finais", "contar_por_grupo", "calcular_razoes_preferencia",
         "registros_preferencia", "plotar_heatmap_preferencia", "imprimir_destaques",
         "sobrepoe", "testar_treino_moe", "conferir_documentos", "preparar_amostra_roteamento",
         "coletar_roteamento_moe", "analisar_roteamento_centros", "classificar_tokens_amostra",
         "analisar_roteamento_categorias", "comparar_resultados_finais", "plotar_curvas_finais",
         "gerar_amostras_finais", "analisar_areas_finais"},
    **{nb: {"ler_e_tokenizar", "carregar_ou_tokenizar", "informar_progresso",
            "verificar_pipeline_opcional", "testar_componentes_opcionais"} for nb in F4},
}

# Adaptações reais, além da troca de variáveis globais por ``ctx``.
ADAPTADAS = {
    (F2, "criar_execucao_moe"): "move o modelo para ctx.dispositivo em vez de 'cuda' fixo",
    (F2, "plotar_utilizacao_moe"): "recebe a pasta de saída em vez da pasta fixa da fase",
    **{(nb, "comparar_opcionais"): "grava na pasta de saída; imprime em vez de display"
       for nb in F4},
}


def _definicoes_notebook(caminho):
    definicoes = {}
    for celula in json.loads(caminho.read_text(encoding="utf-8"))["cells"]:
        if celula["cell_type"] != "code":
            continue
        try:
            arvore = ast.parse("".join(celula["source"]))
        except SyntaxError:
            continue
        for no in arvore.body:
            if isinstance(no, (ast.FunctionDef, ast.ClassDef)):
                definicoes[no.name] = no
    return definicoes


def _definicoes_modulo(caminho):
    return {no.name: no for no in ast.parse(caminho.read_text(encoding="utf-8")).body
            if isinstance(no, (ast.FunctionDef, ast.ClassDef))}


class _SemCtx(ast.NodeTransformer):
    """Desfaz a única adaptação mecânica: globais da célula recebidas por ``ctx``."""

    def visit_FunctionDef(self, no):
        no.args.args = [a for a in no.args.args if a.arg != "ctx"]
        self.generic_visit(no)
        return no

    def visit_Attribute(self, no):
        self.generic_visit(no)
        if isinstance(no.value, ast.Name) and no.value.id == "ctx":
            return ast.copy_location(ast.Name(no.attr, no.ctx), no)
        return no

    def visit_Call(self, no):
        self.generic_visit(no)
        if no.args and isinstance(no.args[0], ast.Name) and no.args[0].id == "ctx":
            no.args = no.args[1:]
        return no


class _Renomear(ast.NodeTransformer):
    def __init__(self, nomes):
        self.nomes = nomes

    def visit_Name(self, no):
        no.id = self.nomes.get(no.id, no.id)
        return no

    def visit_arg(self, no):
        no.arg = self.nomes.get(no.arg, no.arg)
        return no


class _SemTextos(ast.NodeTransformer):
    def visit_Constant(self, no):
        return ast.Constant("") if isinstance(no.value, str) else no


def _dump(no, *transformadores):
    no = ast.parse(ast.unparse(no)).body[0]
    for transformador in transformadores:
        no = transformador.visit(no)
    return ast.dump(no, include_attributes=False)


class FidelidadeNotebooks(unittest.TestCase):
    def setUp(self):
        faltantes = [nb for nb in MODULOS_DO_FLUXO if not (RAIZ / nb).is_file()]
        if faltantes:
            self.skipTest(f"Notebooks ausentes: {faltantes}")

    def test_definicoes_usadas_correspondem_aos_notebooks(self):
        modelos = _definicoes_modulo(RAIZ / "llm_eval/models.py")
        for nb, modulos in MODULOS_DO_FLUXO.items():
            candidatos = [(m, _definicoes_modulo(RAIZ / f"llm_train/{m}.py")) for m in modulos]
            candidatos.append(("llm_eval.models", modelos))
            sem_correspondente, diferentes = set(), set()
            for nome, original in _definicoes_notebook(RAIZ / nb).items():
                alvo = next(((m, defs[nome]) for m, defs in candidatos if nome in defs), None)
                if alvo is None:
                    sem_correspondente.add(nome)
                    continue
                modulo, extraida = alvo
                with self.subTest(notebook=nb, definicao=nome, modulo=modulo):
                    if _dump(original) == _dump(extraida):
                        continue
                    if modulo.startswith("executar") and _dump(original) == _dump(
                        extraida, _SemCtx()
                    ):
                        continue
                    if nome == "WarmupCosine" and nb in [F2, *F4]:
                        # Fases 2 e 4 chamam a variável local de ``c``; a fase 1, de ``config``.
                        self.assertEqual(_dump(original, _Renomear({"c": "config"})),
                                         _dump(extraida))
                        continue
                    if nome == "ciclo_epoca" and nb == F3:
                        # A fase 3 difere apenas no texto de uma mensagem de erro.
                        self.assertEqual(_dump(original, _SemTextos()),
                                         _dump(extraida, _SemTextos()))
                        continue
                    diferentes.add(nome)
            self.assertEqual(sem_correspondente, NAO_USADAS[nb], nb)
            self.assertEqual(diferentes, {n for (f, n) in ADAPTADAS if f == nb}, nb)

    def test_modulos_literais_tem_origem_identica(self):
        notebooks = {nb: _definicoes_notebook(RAIZ / nb) for nb in MODULOS_DO_FLUXO}
        for modulo in ("comum", "fase1_3", "moe", "opcionais"):
            for nome, no in _definicoes_modulo(RAIZ / f"llm_train/{modulo}.py").items():
                with self.subTest(modulo=modulo, definicao=nome):
                    origens = [nb for nb, defs in notebooks.items()
                               if nome in defs and _dump(defs[nome]) == _dump(no)]
                    self.assertTrue(origens, "sem cópia literal em nenhum notebook")

    def test_assinatura_cobre_os_modulos_de_treino(self):
        modulos = {f"llm_train/{p.name}" for p in (RAIZ / "llm_train").glob("*.py")}
        fora = {"llm_train/__init__.py", "llm_train/cli.py", "llm_train/protocolo.py"}
        self.assertEqual(set(protocolo.ARQUIVOS_ASSINATURA) - {"llm_eval/models.py"},
                         modulos - fora)


# ---------------------------------------------------------------------------------------
# Raiz sintética


PALAVRAS = [
    "o", "a", "de", "que", "modelo", "linguagem", "dados", "treino", "texto", "rede",
    "atenção", "cabeça", "bloco", "token", "vetor", "peso", "camada", "gradiente", "lote",
    "passo", "validação", "Brasil", "pesquisa", "trabalho", "objetivo", "contexto", "anos",
    "últimos", "estudo", "ensino", "escola", "cidade", "região",
]
TESTE = OpcoesTeste(
    dispositivo="cpu",
    # Dimensão 64: a MLA exige latente (64 no protocolo) <= dimensão.
    configuracao={"dimensao": 64, "qtd_cabecas": 2, "qtd_blocos": 2},
    tamanho_lote=2,
    vocabularios={"vocab_8k": 290, "vocab_32k": 340},
)


def _escrever_corpus(caminho, documentos, semente):
    rng = random.Random(semente)
    textos = []
    for _ in range(documentos):
        frases = [
            " ".join(rng.choice(PALAVRAS) for _ in range(rng.randint(5, 12))).capitalize() + "."
            for _ in range(rng.randint(2, 5))
        ]
        textos.append(" ".join(frases))
    caminho.write_text("<|endoftext|>".join(textos) + "<|endoftext|>", encoding="utf-8",
                       newline="")


def _criar_tokenizador(caminho_treino, destino):
    """BPE ByteLevel com a mesma estrutura do tokenizador oficial (16k)."""
    tok = Tokenizer(models.BPE())
    tok.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False)
    tok.post_processor = processors.ByteLevel(trim_offsets=False)
    tok.decoder = decoders.ByteLevel()
    tok.train([str(caminho_treino)], trainers.BpeTrainer(
        vocab_size=310, special_tokens=[AddedToken("<|endoftext|>", special=True)],
        initial_alphabet=pre_tokenizers.ByteLevel.alphabet(), show_progress=False,
    ))
    tok.save(str(destino))


def _comparar_fase3_cpu(ctx, pasta_vanilla, pasta_variante, resumo_variante):
    # Em CPU não há pico de memória CUDA (None); a tabela literal o formata como número.
    resumo = dict(resumo_variante)
    resumo["pico_memoria_alocada_mib"] = resumo["pico_memoria_alocada_mib"] or 0.0
    return _COMPARAR_FASE3(ctx, pasta_vanilla, pasta_variante, resumo)


_COMPARAR_FASE3 = executar_fase1_3.comparar_com_vanilla


@contextlib.contextmanager
def _ambiente_cpu():
    """Neutraliza, só nos testes, chamadas fixas de CUDA/compile dos fluxos MoE e opcional."""
    with contextlib.ExitStack() as pilha:
        pilha.enter_context(patch("llm_train.executar_fase1_3.comparar_com_vanilla",
                                  _comparar_fase3_cpu))
        pilha.enter_context(patch("llm_train.moe.contexto_flash", contextlib.nullcontext))
        # Medição de cache/decode da MLA: FP16 + FlashAttention em CUDA, sem caminho CPU.
        pilha.enter_context(patch("llm_train.executar_opcionais.medir_cache_mla"))
        pilha.enter_context(patch("torch.compile", lambda modelo, **_: modelo))
        if not torch.cuda.is_available():
            pilha.enter_context(patch("torch.cuda.reset_peak_memory_stats", lambda *a: None))
            pilha.enter_context(patch("torch.cuda.max_memory_allocated", lambda *a: 0))
        pilha.enter_context(contextlib.redirect_stdout(io.StringIO()))
        yield


def _executar(raiz, nome, pasta, retomar=False, max_passos=None):
    with _ambiente_cpu():
        return protocolo.executar(EXPERIMENTOS[nome], raiz, pasta, retomar, max_passos, TESTE)


def _retrato(pasta):
    """Nome, tamanho, mtime e hash de cada arquivo: detecta qualquer regravação."""
    return {
        str(p.relative_to(pasta)): (p.stat().st_size, p.stat().st_mtime_ns,
                                    hashlib.sha256(p.read_bytes()).hexdigest())
        for p in sorted(Path(pasta).rglob("*")) if p.is_file()
    }


IGNORAR = ("tempo", "parede", "pico", "tokens_s", "tokens_por_segundo", "duracao",
           "latencia", "segundos")


def _comparar(teste, a, b, caminho="checkpoint"):
    """Igualdade exata, exceto medidas de tempo e memória."""
    if isinstance(a, dict):
        chaves = {k for k in set(a) | set(b) if not any(p in str(k) for p in IGNORAR)}
        teste.assertEqual({k for k in a if k in chaves}, {k for k in b if k in chaves}, caminho)
        for chave in sorted(chaves, key=str):
            _comparar(teste, a[chave], b[chave], f"{caminho}.{chave}")
    elif isinstance(a, (list, tuple)):
        teste.assertEqual(len(a), len(b), caminho)
        for i, (x, y) in enumerate(zip(a, b)):
            _comparar(teste, x, y, f"{caminho}[{i}]")
    elif isinstance(a, torch.Tensor):
        teste.assertTrue(torch.equal(a, b), caminho)
    else:
        teste.assertEqual(a, b, caminho)


class TreinoPequeno(unittest.TestCase):
    """Treinos completos em miniatura, um por formato de checkpoint."""

    CONTINUOS = ("moe-ativos", "moe-totais", "rmsnorm-swiglu", "mla", "mtp", "vocab-8k",
                 "vocab-32k")

    @classmethod
    def setUpClass(cls):
        cls._temp = tempfile.TemporaryDirectory()
        cls.raiz = Path(cls._temp.name)
        (cls.raiz / "data").mkdir()
        # Cerca de 14 passos de 2 x 256 tokens e 3 janelas de validação.
        _escrever_corpus(cls.raiz / "data/train.txt", 64, 1)
        _escrever_corpus(cls.raiz / "data/val.txt", 8, 2)
        _criar_tokenizador(cls.raiz / "data/train.txt", cls.raiz / "data/tokenizer.json")
        for nb in [F1, F2, F3, *F4]:
            if (RAIZ / nb).is_file():
                (cls.raiz / nb).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(RAIZ / nb, cls.raiz / nb)

        # Referência vanilla gerada pelo próprio train.py e colocada na pasta oficial.
        temporaria = cls.raiz / "execucoes/vanilla-referencia"
        cls.sessao_vanilla = _executar(cls.raiz, "vanilla", temporaria)
        (cls.raiz / PASTA_VANILLA).parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(temporaria), str(cls.raiz / PASTA_VANILLA))
        resumo = cls.raiz / PASTA_VANILLA / "resumo.json"
        dados = json.loads(resumo.read_text(encoding="utf-8"))
        dados["pico_memoria_alocada_mib"] = dados["pico_memoria_alocada_mib"] or 0.0
        resumo.write_text(json.dumps(dados), encoding="utf-8")
        cls.continuas = {"vanilla": cls.raiz / PASTA_VANILLA}
        for nome in cls.CONTINUOS:
            cls.continuas[nome] = cls.raiz / "continuas" / nome
            _executar(cls.raiz, nome, cls.continuas[nome])

    @classmethod
    def tearDownClass(cls):
        cls._temp.cleanup()

    def _checkpoint(self, nome, pasta, melhor=False):
        exp = EXPERIMENTOS[nome]
        return torch.load(Path(pasta) / (exp.melhor if melhor else exp.checkpoint),
                          map_location="cpu", weights_only=True)

    def test_referencia_vanilla_artefatos_e_metadados(self):
        pasta = self.raiz / PASTA_VANILLA
        self.assertTrue(self.sessao_vanilla.finalizado)
        for arquivo in ["gpt_corpus.pt", "gpt_corpus_melhor.pt", "performance.csv",
                        "validacao.csv", "historico.png", "geracao.txt",
                        "geracao_avaliacao.txt", "amostras_oficiais.json", "resumo.json"]:
            self.assertTrue((pasta / arquivo).is_file(), arquivo)
        ckpt = self._checkpoint("vanilla", pasta)
        resumo = json.loads((pasta / "resumo.json").read_text(encoding="utf-8"))
        plano = ckpt["plano"]
        self.assertEqual(ckpt["versao_formato"], 4)
        self.assertEqual(ckpt["execucao"]["assinatura_codigo"], protocolo.assinatura_codigo_train())
        self.assertEqual(ckpt["execucao"]["pytorch"], str(torch.__version__))
        self.assertTrue(ckpt["execucao"]["demonstracao"])
        self.assertEqual(ckpt["proximo_passo"], plano["passos"])
        self.assertEqual(plano["tokens_por_passo"], 2 * 256)
        self.assertEqual(resumo["tokens_processados"], plano["passos"] * 2 * 256)
        self.assertEqual(ckpt["ordem_treino"].numel(), plano["passos"] * 2)
        self.assertEqual(ckpt["ordem_treino"].unique().numel(), ckpt["ordem_treino"].numel())
        validacoes = [v["passo"] for v in ckpt["validacoes"]]
        self.assertEqual(validacoes[0], 0)
        self.assertEqual(validacoes[-1], plano["passos"])
        amostras = json.loads((pasta / "amostras_oficiais.json").read_text(encoding="utf-8"))
        self.assertEqual([a["prompt"] for a in amostras], [p for p in PROMPTS for _ in range(2)])

    def test_artefatos_por_fluxo(self):
        esperados = {
            "rmsnorm-swiglu": ["gpt_rmsnorm_swiglu.pt", "gpt_rmsnorm_swiglu_melhor.pt",
                               "resumo.json", "comparacao_vanilla.md",
                               "amostras_comparativas.json", "curvas_comparativas.png"],
            "moe-ativos": ["moe.pt", "moe_melhor.pt", "resumo.json", "amostras_oficiais.json"],
            "mtp": ["modelo.pt", "modelo_melhor.pt", "resumo.json", "comparacao_vanilla.md",
                    "treino.png", "validacao.png"],
            "vocab-32k": ["modelo.pt", "modelo_melhor.pt", "resumo.json",
                          "comparacao_vanilla.md"],
        }
        for nome, arquivos in esperados.items():
            pasta = self.continuas[nome]
            for arquivo in arquivos:
                self.assertTrue((pasta / arquivo).is_file(), f"{nome}: {arquivo}")
            resumo = json.loads((pasta / "resumo.json").read_text(encoding="utf-8"))
            vanilla = json.loads((self.raiz / PASTA_VANILLA / "resumo.json").read_text(
                encoding="utf-8"))
            self.assertEqual(resumo["tokens_processados"], vanilla["tokens_processados"], nome)

    def test_prompts_oficiais_em_cada_fluxo(self):
        arquivos = {"rmsnorm-swiglu": "amostras_comparativas.json",
                    "moe-ativos": "amostras_oficiais.json"}
        for nome, arquivo in arquivos.items():
            dados = json.loads((self.continuas[nome] / arquivo).read_text(encoding="utf-8"))
            self.assertEqual({d["prompt"] for d in dados}, set(PROMPTS), nome)
        for nome in ("mla", "mtp", "vocab-8k", "vocab-32k"):
            textos = "\n".join(p.read_text(encoding="utf-8")
                               for p in self.continuas[nome].glob("*.json"))
            for prompt in PROMPTS:
                self.assertIn(prompt, textos, nome)

    def test_variantes_nao_usam_pesos_do_vanilla(self):
        vanilla = self._checkpoint("vanilla", self.raiz / PASTA_VANILLA)["estado_modelo"]
        ckpt = self._checkpoint("mtp", self.continuas["mtp"])
        self.assertEqual(ckpt["estado"]["validacoes"][0]["passo"], 0)
        inicial = ckpt["estado"]["validacoes"][0]["loss"]
        # Loss inicial próxima de ln(V): modelo do zero, não o vanilla treinado.
        vocab = ckpt["especificacao"]["configuracao"]["tamanho_vocabulario"]
        self.assertAlmostEqual(inicial, torch.log(torch.tensor(float(vocab))).item(), delta=0.5)
        self.assertNotIn("estado_modelo", ckpt)
        self.assertTrue(vanilla)

    def test_vocabulario_registra_exposicao_e_repeticao(self):
        # Vocabulário maior gera menos tokens: o orçamento fixo exige repetir janelas.
        repeticoes = {"vocab-8k": False, "vocab-32k": True}
        for nome, repete in repeticoes.items():
            with self.subTest(experimento=nome):
                ckpt = self._checkpoint(nome, self.continuas[nome])
                spec = ckpt["especificacao"]
                self.assertEqual(spec["exposicao"]["janelas_repetidas"] > 0, repete)
                self.assertEqual(spec["configuracao"]["tamanho_vocabulario"],
                                 TESTE.vocabularios[nome.replace("-", "_")])
                self.assertEqual(ckpt["estado"]["proximo_passo"], spec["plano"]["passos"])
                tokenizador = (self.raiz / "fase-4-opcionais/dados_preparados"
                               / nome.replace("-", "_") / "tokenizer.json")
                self.assertTrue(tokenizador.is_file())

    def test_selecao_produz_a_arquitetura_de_cada_experimento(self):
        esperado = {"vanilla": None, "rmsnorm-swiglu": "rmsnorm_swiglu", "mla": "mla",
                    "mtp": "mtp", "vocab-8k": "denso", "vocab-32k": "denso"}
        for nome, pasta in self.continuas.items():
            with self.subTest(experimento=nome):
                ckpt = self._checkpoint(nome, pasta)
                spec = ckpt.get("especificacao", {})
                if nome.startswith("moe-"):
                    self.assertEqual(spec["experimento"], EXPERIMENTOS[nome].interno)
                    continue
                configuracao = spec.get("configuracao", ckpt.get("configuracao"))
                self.assertEqual(configuracao.get("tipo_modelo"), esperado[nome])
                if "experimento" in spec:
                    self.assertEqual(spec["experimento"], EXPERIMENTOS[nome].interno)
        planos = {n: self._checkpoint(n, self.continuas[n])["especificacao"]["configuracao_moe"]
                  for n in ("moe-ativos", "moe-totais")}
        self.assertGreater(planos["moe-ativos"]["dimensao_interna"],
                           planos["moe-totais"]["dimensao_interna"])

    def test_retomada_equivale_a_execucao_continua(self):
        for nome in ["vanilla", *self.CONTINUOS]:
            with self.subTest(experimento=nome):
                pasta = self.raiz / "interrompidas" / nome
                total = None
                inicial = 0
                for limite in (3, 4, None):
                    sessao = _executar(self.raiz, nome, pasta, retomar=inicial > 0,
                                       max_passos=limite)
                    total = sessao.total_passos
                    self.assertEqual(sessao.passo_inicial, inicial)
                    esperado = total if limite is None else min(total, inicial + limite)
                    self.assertEqual(sessao.passo_final, esperado)
                    self.assertEqual(sessao.finalizado, esperado == total)
                    final = (pasta / EXPERIMENTOS[nome].artefato_final).is_file()
                    self.assertEqual(final, esperado == total)
                    inicial = sessao.passo_final
                continua = self.continuas[nome]
                _comparar(self, self._checkpoint(nome, continua), self._checkpoint(nome, pasta))
                _comparar(self, self._checkpoint(nome, continua, True),
                          self._checkpoint(nome, pasta, True), "melhor")
                for arquivo in ("amostras_oficiais.json", "amostras_comparativas.json"):
                    if (continua / arquivo).is_file():
                        # O hash do checkpoint difere só porque os tempos gravados diferem.
                        a, b = (
                            [{k: v for k, v in r.items() if "sha256" not in k}
                             for r in json.loads((p / arquivo).read_text(encoding="utf-8"))]
                            for p in (continua, pasta)
                        )
                        self.assertEqual(a, b, arquivo)

    def test_limite_de_sessao_preserva_plano_e_scheduler(self):
        pasta = self.raiz / "limite" / "moe"
        _executar(self.raiz, "moe-ativos", pasta, max_passos=2)
        ckpt = self._checkpoint("moe-ativos", pasta)
        referencia = self._checkpoint("moe-ativos", self.continuas["moe-ativos"])
        self.assertEqual(ckpt["estado"]["proximo_passo"], 2)
        self.assertEqual(ckpt["especificacao"]["plano"], referencia["especificacao"]["plano"])
        self.assertEqual(ckpt["scheduler"]["proximo_passo"], 2)
        self.assertEqual(ckpt["scheduler"]["configuracao"], referencia["scheduler"]["configuracao"])
        self.assertFalse((pasta / "resumo.json").exists())

        pasta = self.raiz / "limite" / "vanilla"
        _executar(self.raiz, "vanilla", pasta, max_passos=1)
        ckpt = self._checkpoint("vanilla", pasta)
        referencia = self._checkpoint("vanilla", self.raiz / PASTA_VANILLA)
        self.assertEqual(ckpt["proximo_passo"], 1)
        self.assertEqual(ckpt["plano"], referencia["plano"])
        self.assertEqual(ckpt["estado_scheduler"]["configuracao"],
                         referencia["estado_scheduler"]["configuracao"])
        with self.assertRaises(ErroTreino):
            _executar(self.raiz, "vanilla", pasta, retomar=True, max_passos=0)

    def test_orcamento_completo_encerra_sem_regravar(self):
        for nome, pasta in self.continuas.items():
            with self.subTest(experimento=nome):
                antes = _retrato(pasta)
                for limite in (None, 5):
                    sessao = _executar(self.raiz, nome, pasta, retomar=True, max_passos=limite)
                    self.assertTrue(sessao.sem_acao)
                    self.assertEqual(sessao.passo_inicial, sessao.total_passos)
                self.assertEqual(_retrato(pasta), antes)

    def test_novo_treino_exige_pasta_vazia(self):
        for nome, pasta in self.continuas.items():
            with self.subTest(experimento=nome):
                antes = _retrato(pasta)
                with self.assertRaises(ErroTreino) as erro:
                    _executar(self.raiz, nome, pasta)
                self.assertIn("--output-dir NOVA_PASTA", str(erro.exception))
                self.assertEqual(_retrato(pasta), antes)
        mensagem = str(erro.exception)
        self.assertIn("--resume", mensagem)
        # Pasta oficial: não sugere retomada nela.
        with self.assertRaises(ErroTreino) as erro:
            _executar(self.raiz, "vanilla", self.raiz / PASTA_VANILLA)
        self.assertNotIn("--resume", str(erro.exception))
        # Pasta padrão: a sugestão de retomada não repete --output-dir.
        retomar, novo = protocolo.comandos_sugeridos(EXPERIMENTOS["mla"], Path("x"), False)
        self.assertEqual(retomar, "python train.py --experiment mla --resume")
        self.assertEqual(novo, "python train.py --experiment mla --output-dir NOVA_PASTA")
        with self.assertRaises(ErroTreino):
            _executar(self.raiz, "mla", self.raiz / "inexistente", retomar=True)

    def _sessao_parcial(self, nome):
        pasta = self.raiz / "recusas" / nome
        _executar(self.raiz, nome, pasta, max_passos=2)
        return pasta, pasta / EXPERIMENTOS[nome].checkpoint

    def _alterar(self, caminho, funcao):
        ckpt = torch.load(caminho, map_location="cpu", weights_only=True)
        funcao(ckpt)
        torch.save(ckpt, caminho)

    def test_recusa_checkpoint_de_notebook_codigo_ou_dados_diferentes(self):
        casos = {
            "vanilla": ("execucao", "assinatura_codigo"),
            "moe-ativos": ("especificacao", "assinatura_codigo"),
            "mtp": ("especificacao", "assinatura_codigo"),
        }
        for nome, (secao, chave) in casos.items():
            with self.subTest(experimento=nome):
                exp = EXPERIMENTOS[nome]
                pasta, caminho = self._sessao_parcial(nome)
                original = caminho.read_bytes()

                def definir(valor, secao=secao, chave=chave):
                    if valor is None:
                        return lambda c: c[secao].pop(chave)
                    return lambda c: c[secao].update({chave: valor})

                if nome == "moe-ativos":
                    # O notebook MoE não registrava assinatura de código.
                    self._alterar(caminho, definir(None))
                else:
                    self._alterar(caminho, definir(
                        assinatura_implementacao(self.raiz / exp.notebook)))
                antes = _retrato(pasta)
                with self.assertRaises(ErroTreino) as erro:
                    _executar(self.raiz, nome, pasta, retomar=True)
                self.assertIn("produzido pelo notebook", str(erro.exception))
                self.assertEqual(_retrato(pasta), antes)

                caminho.write_bytes(original)
                self._alterar(caminho, definir("0" * 64))
                with self.assertRaises(ErroTreino) as erro:
                    _executar(self.raiz, nome, pasta, retomar=True)
                self.assertIn("outra versão do train.py", str(erro.exception))

                caminho.write_bytes(original)
                self._alterar(caminho, lambda c, secao=secao: c[secao].update(pytorch="0.0.0"))
                with self.assertRaises(ErroTreino) as erro:
                    _executar(self.raiz, nome, pasta, retomar=True)
                self.assertIn("pytorch: checkpoint=0.0.0", str(erro.exception))

                caminho.write_bytes(original)
                if nome == "vanilla":
                    self._alterar(caminho, lambda c: c["configuracao"].update(dimensao=96))
                else:
                    self._alterar(caminho, lambda c: c["especificacao"].update(semente=7))
                with self.assertRaises(ErroTreino) as erro:
                    _executar(self.raiz, nome, pasta, retomar=True)
                self.assertIn("dados, configuração ou tokenizador", str(erro.exception))

                caminho.write_bytes(original)
                sessao = _executar(self.raiz, nome, pasta, retomar=True, max_passos=1)
                self.assertEqual((sessao.passo_inicial, sessao.passo_final), (2, 3))

    def test_dados_alterados_sao_detectados_antes_do_treino(self):
        def acrescentar(caminho):
            caminho.write_bytes(caminho.read_bytes() + b"Texto novo.")

        def mudar_tokenizador(caminho):
            dados = json.loads(caminho.read_text(encoding="utf-8"))
            dados["normalizer"] = {"type": "Lowercase"}
            caminho.write_text(json.dumps(dados), encoding="utf-8")

        mensagens_moe = {"train.txt": "train.txt difere", "val.txt": "val.txt difere",
                         "tokenizer.json": "O tokenizador difere"}
        alteracoes = {"train.txt": acrescentar, "val.txt": acrescentar,
                      "tokenizer.json": mudar_tokenizador}
        for arquivo, alterar in alteracoes.items():
            caminho = self.raiz / "data" / arquivo
            original = caminho.read_bytes()
            alterar(caminho)
            try:
                for nome in NOMES[1:]:
                    with self.subTest(arquivo=arquivo, experimento=nome, modo="dry-run"), \
                            patch("torch.cuda.is_available", return_value=True), \
                            patch("torch.backends.cuda.is_flash_attention_available",
                                  return_value=True), \
                            contextlib.redirect_stdout(io.StringIO()) as saida:
                        argv = ["--experiment", nome, "--root", str(self.raiz), "--dry-run"]
                        self.assertEqual(cli.main(argv), 1)
                        self.assertIn("conferência dos dados/referência", saida.getvalue())
                        self.assertNotIn("conferidos com a referência", saida.getvalue())
                        if nome.startswith("moe-"):
                            self.assertIn(mensagens_moe[arquivo], saida.getvalue())
                for nome in ("vanilla", "moe-ativos", "moe-totais"):
                    with self.subTest(arquivo=arquivo, experimento=nome, modo="resume"):
                        pasta = self.continuas[nome]
                        antes = _retrato(pasta)
                        with self.assertRaises(ErroTreino) as erro:
                            _executar(self.raiz, nome, pasta, retomar=True)
                        self.assertIn("Retomada recusada", str(erro.exception))
                        self.assertEqual(_retrato(pasta), antes)
            finally:
                caminho.write_bytes(original)

    def test_avaliador_aceita_checkpoints_produzidos(self):
        for nome, pasta in self.continuas.items():
            with self.subTest(experimento=nome):
                saida = self.raiz / "avaliacoes" / nome
                melhor = pasta / EXPERIMENTOS[nome].melhor
                with contextlib.redirect_stdout(io.StringIO()):
                    status = evaluator.main([
                        "--checkpoint", str(melhor), "--root", str(self.raiz),
                        "--device", "cpu", "--precision", "fp32", "--progress", "0",
                        "--check-reference", "--output-dir", str(saida),
                    ])
                self.assertEqual(status, 0)
                resultado = json.loads((saida / "resultados.json").read_text(encoding="utf-8"))
                self.assertTrue(resultado["resultados"][0]["confere_referencia"])

    def test_cli_registra_sessoes_e_duracao_do_comando(self):
        pasta = self.raiz / "cli" / "vanilla"
        executar = functools.partial(protocolo.executar, teste=TESTE)
        original = protocolo.conferir_retomada

        def conferir(experimento, raiz, pasta, teste=None, **opcoes):
            return original(experimento, raiz, pasta, teste=TESTE, **opcoes)

        base = ["--experiment", "vanilla", "--root", str(self.raiz), "--output-dir", str(pasta)]
        with patch("torch.cuda.is_available", return_value=True), \
                patch("torch.backends.cuda.is_flash_attention_available", return_value=True), \
                patch("llm_train.protocolo.executar", executar), \
                patch("llm_train.protocolo.conferir_retomada", conferir), _ambiente_cpu():
            self.assertEqual(cli.main([*base, "--max-steps-session", "2"]), 0)
            self.assertEqual(cli.main([*base, "--resume"]), 0)
            antes = _retrato(pasta)
            self.assertEqual(cli.main([*base, "--resume"]), 0)
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(base), 1)
            self.assertEqual(_retrato(pasta), antes)
        with (pasta / "sessoes_comando.csv").open(encoding="utf-8", newline="") as arquivo:
            linhas = list(csv.DictReader(arquivo))
        self.assertEqual([r["modo"] for r in linhas], ["novo", "retomada"])
        self.assertEqual([r["status"] for r in linhas], ["pausado", "concluido"])
        self.assertEqual([(r["passo_inicial"], r["passo_final"]) for r in linhas],
                         [("0", "2"), ("2", linhas[1]["total_passos"])])
        self.assertTrue(all(float(r["duracao_comando_s"]) > 0 for r in linhas))
        self.assertEqual(linhas[0]["max_steps_session"], "2")

    def test_dry_run_nao_grava(self):
        antes = _retrato(self.raiz)
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            for nome in NOMES:
                cli.main(["--experiment", nome, "--root", str(self.raiz), "--dry-run"])
            cli.main(["--experiment", "moe-ativos", "--root", str(self.raiz), "--dry-run",
                      "--resume", "--output-dir", str(self.continuas["moe-ativos"])])
        self.assertEqual(_retrato(self.raiz), antes)
        self.assertFalse((self.raiz / "execucoes").exists() and
                         any((self.raiz / "execucoes").iterdir()))
        self.assertIn("Orçamento completo", saida.getvalue())


# ---------------------------------------------------------------------------------------
# Interface sem treino


class Interface(unittest.TestCase):
    def test_oito_experimentos_e_fluxos(self):
        self.assertEqual(list(EXPERIMENTOS), NOMES)
        fases = {"vanilla": "fase1", "moe-ativos": "moe", "moe-totais": "moe",
                 "rmsnorm-swiglu": "fase3", "mla": "opcional", "mtp": "opcional",
                 "vocab-8k": "opcional", "vocab-32k": "opcional"}
        modulos = {"fase1": "executar_fase1_3", "fase3": "executar_fase1_3",
                   "moe": "executar_moe", "opcional": "executar_opcionais"}
        for nome, exp in EXPERIMENTOS.items():
            self.assertEqual(exp.fase, fases[nome])
            self.assertEqual(protocolo.modulo_execucao(exp).__name__,
                             f"llm_train.{modulos[exp.fase]}")
            self.assertTrue((RAIZ / exp.notebook).is_file(), exp.notebook)
            self.assertEqual(protocolo.pasta_padrao(RAIZ, exp), RAIZ / "execucoes" / nome)
            self.assertFalse(protocolo.e_pasta_oficial(RAIZ, protocolo.pasta_padrao(RAIZ, exp)))
        self.assertEqual(EXPERIMENTOS["moe-totais"].interno, "treino_3_totais")
        self.assertEqual(EXPERIMENTOS["vocab-8k"].interno, "vocab_8k")

    def test_cli_executa_somente_o_experimento_escolhido(self):
        for nome in NOMES:
            with self.subTest(experimento=nome), tempfile.TemporaryDirectory() as temp, \
                    patch("torch.cuda.is_available", return_value=True), \
                    patch("torch.backends.cuda.is_flash_attention_available",
                          return_value=True), \
                    patch.dict(os.environ), \
                    patch("llm_train.protocolo.executar",
                          return_value=protocolo.ResultadoSessao(0, 1, 1, True)) as executar:
                for variavel in cli.AMBIENTE_FASE4:
                    os.environ.pop(variavel, None)
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cli.main(["--experiment", nome, "--output-dir", temp]), 0)
                executar.assert_called_once()
                args = executar.call_args.args
                self.assertIs(args[0], EXPERIMENTOS[nome])
                self.assertEqual(args[2], Path(temp).resolve())
                self.assertFalse(args[3])
                fase4 = EXPERIMENTOS[nome].fase == "opcional"
                self.assertEqual(os.environ.get("RAYON_NUM_THREADS") == "2", fase4)

    def test_argumentos_invalidos(self):
        with contextlib.redirect_stderr(io.StringIO()):
            for argv in (["--experiment", "gpt2"], [], ["--experiment", "mla",
                                                        "--max-steps-session", "0"]):
                with self.subTest(argv=argv), self.assertRaises(SystemExit):
                    cli.main(argv)

    def test_exige_cuda_com_flash(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch("torch.cuda.is_available", return_value=True), \
                patch("torch.backends.cuda.is_flash_attention_available", return_value=False), \
                patch("llm_train.protocolo.executar") as executar, \
                contextlib.redirect_stderr(io.StringIO()) as erro:
            pasta = Path(temp) / "saida"
            self.assertEqual(cli.main(["--experiment", "vanilla", "--output-dir", str(pasta)]), 1)
            executar.assert_not_called()
            self.assertFalse(pasta.exists())
            self.assertIn("FlashAttention", erro.getvalue())

    def test_dry_run_no_projeto_real_nao_grava(self):
        if not (RAIZ / "data/train.txt").is_file():
            self.skipTest("Corpus oficial ausente.")
        pastas = [RAIZ / "data", RAIZ / "fase-4-opcionais", RAIZ / "execucoes",
                  *(RAIZ / e.pasta_oficial for e in EXPERIMENTOS.values())]

        def retrato():
            return {str(p): (p.stat().st_size, p.stat().st_mtime_ns)
                    for pasta in pastas if pasta.exists() for p in pasta.rglob("*")}

        antes = retrato()
        for nome in NOMES:
            exp = EXPERIMENTOS[nome]
            tokenizador = RAIZ / f"fase-4-opcionais/dados_preparados/{exp.interno}/tokenizer.json"
            # Checkout Windows com core.autocrlf converte o tokenizador preparado para CRLF.
            crlf = tokenizador.is_file() and b"\r\n" in tokenizador.read_bytes()
            with self.subTest(experimento=nome), \
                    patch("torch.cuda.is_available", return_value=True), \
                    patch("torch.backends.cuda.is_flash_attention_available", return_value=True), \
                    contextlib.redirect_stdout(io.StringIO()) as saida:
                self.assertEqual(cli.main(["--experiment", nome, "--dry-run"]), int(crlf))
                self.assertIn("Orçamento: 13,424 passos", saida.getvalue())
                if crlf:
                    self.assertIn("core.autocrlf=false checkout", saida.getvalue())
        # Pasta oficial: retomada encerraria sem passos, mesmo sem GPU.
        with patch("torch.backends.cuda.is_flash_attention_available", return_value=False), \
                contextlib.redirect_stdout(io.StringIO()) as saida:
            pasta = str(RAIZ / EXPERIMENTOS["mla"].pasta_oficial)
            self.assertEqual(cli.main(["--experiment", "mla", "--output-dir", pasta,
                                       "--resume", "--dry-run"]), 0)
            self.assertIn("Orçamento completo", saida.getvalue())
        self.assertEqual(retrato(), antes)

    def test_checkpoints_oficiais_sao_reconhecidos_e_preservados(self):
        """Formatos 4 (fases 1/3), MoE e v2 (fase 4) dos treinos oficiais existentes."""
        for nome, exp in EXPERIMENTOS.items():
            pasta = RAIZ / exp.pasta_oficial
            if not (pasta / exp.checkpoint).is_file() or not (RAIZ / "data/train.txt").is_file():
                continue
            with self.subTest(experimento=nome):
                antes = _retrato(pasta)
                estado = protocolo.inspecionar_checkpoint(exp, RAIZ, pasta)
                self.assertEqual(estado.diferencas_dados, [])
                self.assertTrue(estado.completo)
                self.assertTrue(estado.origem_notebook)
                self.assertTrue(any(d.startswith("assinatura_codigo")
                                    for d in estado.diferencas_ambiente))
                # Se estivesse incompleto, a retomada seria recusada com mensagem específica.
                incompleto = dataclasses.replace(estado, proximo_passo=0)
                self.assertIn("produzido pelo notebook",
                              protocolo.mensagem_recusa(exp, incompleto))
                with contextlib.redirect_stdout(io.StringIO()):
                    sessao = protocolo.executar(exp, RAIZ, pasta, True)
                self.assertTrue(sessao.sem_acao)
                self.assertEqual(_retrato(pasta), antes)


if __name__ == "__main__":
    unittest.main()

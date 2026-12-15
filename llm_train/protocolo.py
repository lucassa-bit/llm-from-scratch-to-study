"""Regras comuns do train.py: experimentos, proteção das pastas, retomada e registro de sessões."""
from __future__ import annotations

import csv
import hashlib
import importlib
from dataclasses import dataclass, field
from pathlib import Path

RAIZ_CODIGO = Path(__file__).resolve().parents[1]
PASTA_VANILLA = Path("fase-1/resultados_fase1_wsl_flash")
PYTORCH_OFICIAL = "2.14.1+cu130"

# Arquivos cujo conteúdo define o comportamento do treino. Mudanças neles impedem a
# retomada de checkpoints anteriores, como a assinatura das células "implementacao".
ARQUIVOS_ASSINATURA = (
    "llm_eval/models.py",
    "llm_train/comum.py",
    "llm_train/fase1_3.py",
    "llm_train/moe.py",
    "llm_train/opcionais.py",
    "llm_train/executar_fase1_3.py",
    "llm_train/executar_moe.py",
    "llm_train/executar_opcionais.py",
)

# Chaves que identificam código/ambiente, não dados nem configuração experimental.
CHAVES_AMBIENTE = {"assinatura_codigo", "pytorch", "usar_amp", "usar_fused", "usar_compile"}

DESCONHECIDO = object()


@dataclass(frozen=True)
class Experimento:
    """Associação entre o nome da CLI, o fluxo do notebook e os arquivos produzidos."""

    nome: str
    fase: str
    interno: str
    pasta_oficial: Path
    checkpoint: str
    melhor: str
    notebook: Path
    artefato_final: str


def _opcional(nome: str, interno: str) -> Experimento:
    return Experimento(
        nome, "opcional", interno, Path(f"fase-4-opcionais/resultados_{interno}"),
        "modelo.pt", "modelo_melhor.pt", Path(f"fase-4-opcionais/gpt_{interno}_fase4.ipynb"),
        "comparacao_vanilla.md",
    )


EXPERIMENTOS: dict[str, Experimento] = {
    e.nome: e
    for e in [
        Experimento(
            "vanilla", "fase1", "vanilla", PASTA_VANILLA, "gpt_corpus.pt",
            "gpt_corpus_melhor.pt", Path("fase-1/gpt_vanilla_fase1.ipynb"), "resumo.json",
        ),
        Experimento(
            "moe-ativos", "moe", "treino_2_ativos", Path("fase-2/resultados_treino_2_ativos"),
            "moe.pt", "moe_melhor.pt", Path("fase-2/gpt_moe_fase2.ipynb"),
            "amostras_oficiais.json",
        ),
        Experimento(
            "moe-totais", "moe", "treino_3_totais", Path("fase-2/resultados_treino_3_totais"),
            "moe.pt", "moe_melhor.pt", Path("fase-2/gpt_moe_fase2.ipynb"),
            "amostras_oficiais.json",
        ),
        Experimento(
            "rmsnorm-swiglu", "fase3", "treino_4_rmsnorm_swiglu",
            Path("fase-3/resultados_treino_4_rmsnorm_swiglu"), "gpt_rmsnorm_swiglu.pt",
            "gpt_rmsnorm_swiglu_melhor.pt", Path("fase-3/gpt_rmsnorm_swiglu_fase3.ipynb"),
            "amostras_comparativas.json",
        ),
        _opcional("mla", "mla"),
        _opcional("mtp", "mtp"),
        _opcional("vocab-8k", "vocab_8k"),
        _opcional("vocab-32k", "vocab_32k"),
    ]
}


class ErroTreino(Exception):
    """Erro de uso ou de compatibilidade, apresentado sem traceback pela CLI."""


@dataclass
class OpcoesTeste:
    """Ajustes usados somente pelos testes automatizados; a CLI não os expõe.

    Permitem modelos pequenos em CPU sem relaxar a interface oficial, que exige CUDA.
    """

    dispositivo: str = "cpu"
    configuracao: dict = field(default_factory=dict)
    tamanho_lote: int = 2
    vocabularios: dict = field(default_factory=dict)


@dataclass
class ResultadoSessao:
    """Posição antes e depois da sessão e se os artefatos finais foram produzidos."""

    passo_inicial: int
    passo_final: int
    total_passos: int
    finalizado: bool
    sem_acao: bool = False


@dataclass
class EstadoCheckpoint:
    """Metadados de um checkpoint existente, comparados aos esperados nesta execução."""

    caminho: Path
    proximo_passo: int
    total_passos: int
    diferencas_dados: list[str]
    diferencas_ambiente: list[str]
    origem_notebook: bool

    @property
    def completo(self) -> bool:
        return self.proximo_passo >= self.total_passos


def assinatura_codigo_train() -> str:
    """SHA-256 dos módulos que definem o treino (fins de linha normalizados)."""
    resumo = hashlib.sha256()
    for relativo in ARQUIVOS_ASSINATURA:
        texto = (RAIZ_CODIGO / relativo).read_bytes().replace(b"\r\n", b"\n")
        resumo.update(relativo.encode("utf-8") + b"\0" + texto + b"\0")
    return resumo.hexdigest()


def modulo_execucao(experimento: Experimento):
    """Importa sob demanda o módulo que executa a fase do experimento."""
    nome = {"fase1": "executar_fase1_3", "fase3": "executar_fase1_3",
            "moe": "executar_moe", "opcional": "executar_opcionais"}[experimento.fase]
    return importlib.import_module(f"llm_train.{nome}")


def pasta_padrao(raiz: Path, experimento: Experimento) -> Path:
    """Saída padrão, separada das pastas oficiais congeladas."""
    return raiz / "execucoes" / experimento.nome


def e_pasta_oficial(raiz: Path, pasta: Path) -> bool:
    """Indica se ``pasta`` é (ou está dentro de) uma pasta de resultados oficiais."""
    pasta = pasta.resolve()
    for experimento in EXPERIMENTOS.values():
        oficial = (raiz / experimento.pasta_oficial).resolve()
        if pasta == oficial or oficial in pasta.parents:
            return True
    return False


def comandos_sugeridos(experimento: Experimento, pasta: Path, explicita: bool) -> tuple[str, str]:
    """Comandos de retomada (desta pasta) e de novo treino independente."""
    base = f"python train.py --experiment {experimento.nome}"
    retomar = base + " --resume" + (f' --output-dir "{pasta}"' if explicita else "")
    return retomar, base + " --output-dir NOVA_PASTA"


def verificar_pasta_saida(experimento: Experimento, raiz: Path, pasta: Path,
                          retomar: bool, explicita: bool = True) -> bool:
    """Valida a pasta conforme o modo; retorna se ela é uma pasta oficial.

    Novo treino exige pasta inexistente ou vazia. Retomada exige o checkpoint do fluxo.
    """
    oficial = e_pasta_oficial(raiz, pasta)
    comando_retomada, comando_novo = comandos_sugeridos(experimento, pasta, explicita)
    if retomar:
        if not (pasta / experimento.checkpoint).is_file():
            raise ErroTreino(
                f"--resume: não há {experimento.checkpoint} em {pasta}.\n"
                f"Para um novo treino, omita --resume e use uma pasta sem resultados: "
                f"{comando_novo}"
            )
        return oficial
    if pasta.exists() and not pasta.is_dir():
        raise ErroTreino(f"A saída indicada não é uma pasta: {pasta}")
    existentes = sorted(p.name for p in pasta.iterdir()) if pasta.is_dir() else []
    if existentes:
        lista = ", ".join(existentes[:6]) + (", ..." if len(existentes) > 6 else "")
        retomada = "" if oficial else f"  Para continuar essa execução: {comando_retomada}\n"
        raise ErroTreino(
            f"A pasta de saída já contém resultados: {pasta}\n"
            f"  Arquivos: {lista}\n{retomada}"
            f"  Para um novo treino independente: {comando_novo}"
        )
    if oficial:
        raise ErroTreino(f"{pasta} é uma pasta de resultados oficiais; use --output-dir.")
    return oficial


def _resumir(valor) -> str:
    texto = str(valor)
    return texto[:12] + "…" if len(texto) == 64 else texto


def inspecionar_checkpoint(experimento: Experimento, raiz: Path, pasta: Path,
                           teste: OpcoesTeste | None = None) -> EstadoCheckpoint:
    """Compara os metadados do checkpoint com os desta execução, sem alterar nada."""
    import torch

    from .comum import assinatura_implementacao

    caminho = pasta / experimento.checkpoint
    modulo = modulo_execucao(experimento)
    try:
        salvo = torch.load(caminho, map_location="cpu", weights_only=True)
    except Exception as erro:
        raise ErroTreino(f"Não foi possível ler {caminho}: {type(erro).__name__}: {erro}") from erro
    atual, passo, total = modulo.metadados_salvos(experimento, salvo)
    del salvo
    try:
        esperado = modulo.metadados_esperados(experimento, raiz, teste)
    except (ValueError, FileNotFoundError) as erro:
        raise ErroTreino(
            f"Retomada recusada: os arquivos atuais não conferem com a referência ({erro}).\n"
            "Restaure os dados e o tokenizador usados no checkpoint; a pasta não foi alterada."
        ) from erro
    diferencas_dados, diferencas_ambiente = [], []
    for chave in sorted(set(atual) | set(esperado)):
        valor_esperado = esperado.get(chave)
        if valor_esperado is DESCONHECIDO or atual.get(chave) == valor_esperado:
            continue
        if chave in CHAVES_AMBIENTE:
            diferencas_ambiente.append(
                f"{chave}: checkpoint={_resumir(atual.get(chave))}, atual={_resumir(valor_esperado)}"
            )
        else:
            diferencas_dados.append(chave)
    assinatura = atual.get("assinatura_codigo")
    notebook = raiz / experimento.notebook
    origem_notebook = assinatura is None or (
        notebook.is_file() and assinatura == assinatura_implementacao(notebook)
    )
    return EstadoCheckpoint(caminho, passo, total, diferencas_dados, diferencas_ambiente,
                            origem_notebook)


def mensagem_recusa(experimento: Experimento, estado: EstadoCheckpoint) -> str:
    """Explica por que a retomada não é fiel e como seguir sem tocar na pasta."""
    nova = f"python train.py --experiment {experimento.nome} --output-dir NOVA_PASTA"
    if estado.diferencas_dados:
        return (
            "Retomada recusada: dados, configuração ou tokenizador diferem do checkpoint "
            f"({', '.join(estado.diferencas_dados)}).\n"
            f"Preserve a pasta e inicie um novo treino: {nova}"
        )
    if estado.origem_notebook:
        return (
            f"Retomada recusada: {estado.caminho.name} foi produzido pelo notebook "
            f"{experimento.notebook.as_posix()} (formato sem a assinatura do train.py).\n"
            "O train.py executa as funções extraídas para módulos, com outra assinatura de "
            "código, e não garante continuação bit a bit desse checkpoint. Conclua-o no "
            f"notebook ou inicie um novo treino independente: {nova}\n"
            "Diferenças: " + "; ".join(estado.diferencas_ambiente)
        )
    return (
        "Retomada recusada: o checkpoint foi produzido por outra versão do train.py ou "
        "outro ambiente.\nDiferenças: " + "; ".join(estado.diferencas_ambiente) +
        f"\nRestaure o mesmo código/ambiente ou inicie um novo treino: {nova}"
    )


def conferir_retomada(experimento: Experimento, raiz: Path, pasta: Path,
                      teste: OpcoesTeste | None = None, explicita: bool = True,
                      informar: bool = True) -> ResultadoSessao | None:
    """Regras de ``--resume`` que não dependem de GPU.

    Retorna um resultado ``sem_acao`` quando o orçamento já está completo e finalizado;
    ``None`` quando a retomada é permitida; levanta ``ErroTreino`` quando é recusada.
    """
    oficial = verificar_pasta_saida(experimento, raiz, pasta, True, explicita)
    estado = inspecionar_checkpoint(experimento, raiz, pasta, teste)
    if estado.diferencas_dados:
        raise ErroTreino(mensagem_recusa(experimento, estado))
    finalizado = (pasta / experimento.artefato_final).is_file()
    if estado.completo and (finalizado or oficial):
        if informar:
            print(
                f"Orçamento completo: {estado.proximo_passo}/{estado.total_passos} passos em "
                f"{pasta}.\nNenhum passo adicional foi executado e nenhum arquivo foi regravado."
            )
        return ResultadoSessao(estado.proximo_passo, estado.proximo_passo,
                               estado.total_passos, finalizado, sem_acao=True)
    if estado.diferencas_ambiente:
        raise ErroTreino(mensagem_recusa(experimento, estado))
    if oficial:
        raise ErroTreino(f"{pasta} contém resultados oficiais e não será modificada.")
    if estado.completo and informar:
        print(
            f"Orçamento completo, mas {experimento.artefato_final} está ausente: "
            "somente a finalização será executada, sem novos passos."
        )
    return None


def executar(experimento: Experimento, raiz: Path, pasta: Path, retomar: bool,
             max_passos_sessao: int | None = None, teste: OpcoesTeste | None = None,
             explicita: bool = True) -> ResultadoSessao:
    """Aplica as regras de pasta/retomada e executa somente o experimento selecionado."""
    if max_passos_sessao is not None and max_passos_sessao <= 0:
        raise ErroTreino("--max-steps-session deve ser um inteiro positivo.")
    if retomar:
        sem_acao = conferir_retomada(experimento, raiz, pasta, teste=teste, explicita=explicita)
        if sem_acao is not None:
            return sem_acao
    else:
        verificar_pasta_saida(experimento, raiz, pasta, False, explicita)
    return modulo_execucao(experimento).executar(
        experimento, raiz, pasta, retomar, max_passos_sessao, teste
    )


CAMPOS_SESSAO = [
    "inicio_utc", "fim_utc", "experimento", "modo", "passo_inicial", "passo_final",
    "total_passos", "max_steps_session", "status", "duracao_comando_s", "dispositivo",
    "pytorch", "comando",
]


def registrar_sessao(pasta: Path, registro: dict) -> None:
    """Acrescenta a sessão a ``sessoes_comando.csv`` com escrita atômica."""
    caminho = pasta / "sessoes_comando.csv"
    linhas = []
    if caminho.is_file():
        with caminho.open(encoding="utf-8", newline="") as arquivo:
            linhas = list(csv.DictReader(arquivo))
    linhas.append({campo: registro.get(campo) for campo in CAMPOS_SESSAO})
    temporario = caminho.with_suffix(".csv.tmp")
    with temporario.open("w", encoding="utf-8", newline="") as arquivo:
        escritor = csv.DictWriter(arquivo, fieldnames=CAMPOS_SESSAO)
        escritor.writeheader()
        escritor.writerows(linhas)
    temporario.replace(caminho)

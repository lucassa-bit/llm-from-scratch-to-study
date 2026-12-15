"""Interface de linha de comando do train.py.

Os argumentos são lidos antes de importar o PyTorch: os notebooks da fase 4 definiam
variáveis de ambiente de threads antes dessa importação.
"""
from __future__ import annotations

import argparse
import os
import shlex
import sys
import warnings
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

from . import protocolo
from .protocolo import EXPERIMENTOS, PASTA_VANILLA, PYTORCH_OFICIAL, ErroTreino

AMBIENTE_FASE4 = {
    "TOKENIZERS_PARALLELISM": "false",
    "RAYON_NUM_THREADS": "2",
    "TORCHINDUCTOR_COMPILE_THREADS": "1",
}


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="train.py",
        description="Reproduz um dos oito treinos da série com o protocolo dos notebooks.",
    )
    p.add_argument("--experiment", required=True, choices=list(EXPERIMENTOS),
                   help="Experimento a executar (somente este é treinado).")
    p.add_argument("--resume", action="store_true",
                   help="Retoma o checkpoint da pasta de saída, conferindo dados e código.")
    p.add_argument("--output-dir", type=Path,
                   help="Pasta da execução; padrão: ROOT/execucoes/EXPERIMENTO.")
    p.add_argument("--max-steps-session", type=int, metavar="N",
                   help="Limita os novos passos desta sessão; o orçamento total não muda.")
    p.add_argument("--dry-run", action="store_true",
                   help="Confere configuração, arquivos e pasta sem treinar nem gravar.")
    p.add_argument("--root", type=Path, default=protocolo.RAIZ_CODIGO,
                   help="Raiz do projeto; padrão: pasta do train.py.")
    return p


def _arquivos_necessarios(experimento) -> list[tuple[str, bool]]:
    """Arquivos lidos pelo fluxo; o booleano indica se a ausência impede a execução."""
    arquivos = [("data/tokenizer.json", True), ("data/train.txt", True), ("data/val.txt", True)]
    if experimento.fase == "fase1":
        arquivos.append(("data/tokens_cache_fase1.pt", False))
        return arquivos
    vanilla = PASTA_VANILLA.as_posix()
    arquivos += [(f"{vanilla}/resumo.json", True), (f"{vanilla}/gpt_corpus.pt", True)]
    if experimento.fase in ("fase3", "opcional"):
        arquivos.append((f"{vanilla}/gpt_corpus_melhor.pt", True))
    if experimento.fase == "fase3":
        arquivos += [(f"{vanilla}/performance.csv", True), (f"{vanilla}/validacao.csv", True)]
    if experimento.fase in ("moe", "opcional"):
        arquivos.append(("data/tokens_cache_fase1.pt", False))
    if experimento.interno in ("vocab_8k", "vocab_32k"):
        pasta = f"fase-4-opcionais/dados_preparados/{experimento.interno}"
        arquivos += [(f"{pasta}/tokenizer.json", False), (f"{pasta}/tokenizer_meta.json", False),
                     (f"{pasta}/tokens_cache.pt", False)]
    return arquivos


def _protocolo_previsto(experimento, raiz: Path):
    """Configuração e orçamento que a execução usaria, lidos sem gravar nada."""
    import torch

    modulo = protocolo.modulo_execucao(experimento)
    esperado = modulo.metadados_esperados(experimento, raiz)
    if experimento.fase == "fase1":
        configuracao = esperado["configuracao"]
        lote, semente = esperado["tamanho_lote"], esperado["semente_inicial"]
        plano = None
        cache = raiz / "data/tokens_cache_fase1.pt"
        if cache.is_file():
            from .comum import chave_tokenizacao
            from .fase1_3 import planejar_orcamento

            salvo = torch.load(cache, map_location="cpu", weights_only=True)
            if salvo.get("chave_tokenizacao") == chave_tokenizacao(
                esperado, esperado["assinatura_tokenizador"]
            ):
                plano = planejar_orcamento(salvo["treino"], configuracao["tamanho_contexto"], lote)
            del salvo
        return configuracao, lote, semente, plano
    if experimento.fase == "fase3":
        referencia = torch.load(raiz / PASTA_VANILLA / "gpt_corpus.pt", map_location="cpu",
                                weights_only=True)
        return (esperado["configuracao"], esperado["tamanho_lote"],
                esperado["semente_inicial"], dict(referencia["plano"]))
    if experimento.fase == "moe":
        configuracao = dict(esperado["configuracao_base"], **esperado["configuracao_moe"])
        return configuracao, esperado["tamanho_lote"], esperado["semente"], esperado["plano"]
    return esperado["configuracao"], esperado["lote"], esperado["semente"], esperado["plano"]


def dry_run(experimento, raiz: Path, pasta: Path, args, explicita: bool) -> int:
    """Relatório sem efeitos colaterais; retorna 0 se o comando poderia executar aqui."""
    import torch

    bloqueios = []
    print(f"Experimento: {experimento.nome} ({experimento.interno})")
    print(f"Fluxo de origem: {experimento.notebook.as_posix()}")
    print(f"Raiz do projeto: {raiz}")
    print(f"Pasta de saída: {pasta}" + ("" if explicita else " (padrão)"))

    cuda = torch.cuda.is_available()
    flash = torch.backends.cuda.is_flash_attention_available()
    print(f"\nAmbiente: PyTorch {torch.__version__} | CUDA: {'sim' if cuda else 'não'} | "
          f"FlashAttention compilado: {'sim' if flash else 'não'}")
    print(f"Treino oficial registrado: Ubuntu/WSL2, CUDA, PyTorch {PYTORCH_OFICIAL}, FP16 + "
          "GradScaler, FlashAttention, AdamW fused, torch.compile.")
    sem_treino = False
    if cuda and flash and str(torch.__version__) != PYTORCH_OFICIAL:
        print(f"Aviso: PyTorch diferente do registrado ({PYTORCH_OFICIAL}); a versão fica "
              "nos metadados da execução.")

    print("\nArquivos:")
    for relativo, obrigatorio in _arquivos_necessarios(experimento):
        existe = (raiz / relativo).is_file()
        rotulo = "ok" if existe else ("ausente" if obrigatorio else "ausente, será gerado")
        print(f"  [{rotulo}] {relativo}")
        if obrigatorio and not existe:
            bloqueios.append(f"arquivo ausente: {relativo}")

    if not any(b.startswith("arquivo ausente") for b in bloqueios):
        try:
            configuracao, lote, semente, plano = _protocolo_previsto(experimento, raiz)
            if experimento.fase == "fase1":
                print("\nHashes atuais de train.txt, val.txt e tokenizer.json: calculados (o "
                      "vanilla define a referência; numa retomada, comparados ao checkpoint).")
            else:
                print("\nHashes atuais de train.txt, val.txt e tokenizer.json e checkpoint "
                      "vanilla: conferidos com a referência.")
            print(f"Configuração: {configuracao}")
            print(f"Lote: {lote} | semente: {semente} | validação: passo 0 e a cada 10% do "
                  "orçamento | checkpoint: a cada 500 passos | clipping 1.0 | AdamW lr 3e-4, "
                  "weight decay 0.1 (tensores 2D+)")
            if plano:
                print(f"Orçamento: {plano['passos']:,} passos | {plano['tokens_planejados']:,} "
                      f"tokens | {plano['tokens_por_passo']:,} tokens por passo")
            else:
                print("Orçamento: definido após a tokenização (cache ausente ou de outra chave).")
            if experimento.interno in ("vocab_8k", "vocab_32k"):
                print("Janelas: sorteadas com a semente da referência; a repetição necessária "
                      "para o orçamento é registrada em especificacao.exposicao.")
                problemas = protocolo.modulo_execucao(experimento).conferir_preparo(
                    experimento, raiz
                )
                if problemas:
                    bloqueios.append(
                        "o tokenizador preparado em fase-4-opcionais/dados_preparados/"
                        f"{experimento.interno} seria recusado pelo fluxo da fase 4: "
                        + "; ".join(problemas)
                    )
                else:
                    print("Tokenizador preparado: aceito (ou será treinado se ausente).")
        except (ErroTreino, ValueError, FileNotFoundError, KeyError) as erro:
            bloqueios.append(f"conferência dos dados/referência: {erro}")

    print("\nSituação da pasta:")
    try:
        oficial = protocolo.verificar_pasta_saida(experimento, raiz, pasta, args.resume, explicita)
        if not args.resume:
            print("  Novo treino permitido (pasta inexistente ou vazia).")
        else:
            estado = protocolo.inspecionar_checkpoint(experimento, raiz, pasta)
            finalizado = (pasta / experimento.artefato_final).is_file()
            print(f"  Checkpoint: passo {estado.proximo_passo} de {estado.total_passos}.")
            if estado.diferencas_dados:
                bloqueios.append(protocolo.mensagem_recusa(experimento, estado))
            elif estado.completo and (finalizado or oficial):
                sem_treino = True
                print("  Orçamento completo: --resume encerraria sem novos passos e sem regravar.")
            elif estado.diferencas_ambiente:
                bloqueios.append(protocolo.mensagem_recusa(experimento, estado))
            elif oficial:
                bloqueios.append("pasta oficial: não será modificada")
            elif estado.completo:
                print(f"  Orçamento completo sem {experimento.artefato_final}: --resume "
                      "executaria somente a finalização.")
            else:
                print("  Retomada fiel possível (dados, configuração e código conferem).")
        if args.max_steps_session:
            print(f"  Sessão limitada a {args.max_steps_session} passo(s) novos; plano, scheduler "
                  "e orçamento total permanecem os do checkpoint.")
    except ErroTreino as erro:
        bloqueios.append(str(erro))

    if not (cuda and flash or sem_treino):
        bloqueios.insert(0, "o treino exige CUDA com FlashAttention, ausente neste ambiente; "
                            "outro backend ou CPU não reproduz o treino oficial")
    if bloqueios:
        print("\nO comando sem --dry-run NÃO executaria neste ambiente:")
        for bloqueio in bloqueios:
            print("  - " + bloqueio.replace("\n", "\n    "))
        return 1
    print("\nTudo conferido. Nenhum arquivo foi criado ou alterado.")
    return 0


def main(argv: list[str] | None = None, inicio: float | None = None) -> int:
    """Executa o comando; retorna o código de saída do processo."""
    inicio = perf_counter() if inicio is None else inicio
    p = parser()
    args = p.parse_args(argv)
    if args.max_steps_session is not None and args.max_steps_session <= 0:
        p.error("--max-steps-session deve ser um inteiro positivo.")
    experimento = EXPERIMENTOS[args.experiment]
    if experimento.fase == "opcional":
        os.environ.update(AMBIENTE_FASE4)

    raiz = args.root.expanduser().resolve()
    explicita = args.output_dir is not None
    pasta = (args.output_dir.expanduser().resolve() if explicita
             else protocolo.pasta_padrao(raiz, experimento))

    if args.dry_run:
        return dry_run(experimento, raiz, pasta, args, explicita)

    import torch

    # A conferência de --resume vem antes da exigência de GPU: um orçamento completo é
    # informado e encerrado sem treinar, em qualquer ambiente.
    if args.resume:
        try:
            sem_acao = protocolo.conferir_retomada(experimento, raiz, pasta, explicita=explicita,
                                                   informar=False)
        except ErroTreino as erro:
            print(f"Erro: {erro}", file=sys.stderr)
            return 1
        if sem_acao is not None:
            print(f"Orçamento completo: {sem_acao.passo_final}/{sem_acao.total_passos} passos em "
                  f"{pasta}.\nNenhum passo adicional foi executado e nenhum arquivo foi regravado.")
            print(f"Duração do comando: {perf_counter() - inicio:.1f} s.")
            return 0

    if not torch.cuda.is_available() or not torch.backends.cuda.is_flash_attention_available():
        print(
            "Erro: o treino oficial exige CUDA com FlashAttention (registrado: WSL2, PyTorch "
            f"{PYTORCH_OFICIAL}). Este ambiente: PyTorch {torch.__version__}, CUDA "
            f"{'disponível' if torch.cuda.is_available() else 'indisponível'}, FlashAttention "
            f"{'compilado' if torch.backends.cuda.is_flash_attention_available() else 'ausente'}.\n"
            "Outro backend ou CPU não reproduz o treino oficial. Use --dry-run para conferir "
            "arquivos e pasta.",
            file=sys.stderr,
        )
        return 1
    warnings.filterwarnings("ignore", message=".*non-interactive.*")

    inicio_utc = datetime.now(UTC).isoformat()
    checkpoint = pasta / experimento.checkpoint
    antes = checkpoint.stat().st_mtime_ns if checkpoint.is_file() else None
    resultado, status, codigo = None, "erro", 1
    try:
        resultado = protocolo.executar(experimento, raiz, pasta, args.resume,
                                       args.max_steps_session, explicita=explicita)
        status = "concluido" if resultado.finalizado else "pausado"
        codigo = 0
    except ErroTreino as erro:
        print(f"Erro: {erro}", file=sys.stderr)
        return 1
    except (ValueError, FileNotFoundError, FileExistsError, RuntimeError) as erro:
        status = f"erro: {type(erro).__name__}: {erro}"
        print(f"Erro: {erro}", file=sys.stderr)
    except KeyboardInterrupt:
        status, codigo = "interrompido", 130
        print("\nInterrompido; o último checkpoint salvo permanece retomável.", file=sys.stderr)

    duracao = perf_counter() - inicio
    if resultado is not None and resultado.sem_acao:
        print(f"Duração do comando: {duracao:.1f} s.")
        return codigo
    # Comandos recusados antes do treino não deixam registro na pasta.
    depois = checkpoint.stat().st_mtime_ns if checkpoint.is_file() else None
    if (resultado is not None or depois != antes) and depois is not None \
            and not protocolo.e_pasta_oficial(raiz, pasta):
        _registrar(experimento, pasta, args, resultado, status, inicio_utc, duracao)

    if resultado is not None and not resultado.finalizado:
        retomada, _ = protocolo.comandos_sugeridos(experimento, pasta, explicita)
        print(f"Sessão encerrada no passo {resultado.passo_final} de {resultado.total_passos}. "
              f"Para continuar: {retomada}")
    return codigo


def _registrar(experimento, pasta, args, resultado, status, inicio_utc, duracao):
    import torch

    if resultado is None:
        modo = "retomada" if args.resume else "novo"
    elif resultado.passo_inicial >= resultado.total_passos:
        modo = "finalizacao"
    else:
        modo = "retomada" if args.resume else "novo"
    protocolo.registrar_sessao(pasta, {
        "inicio_utc": inicio_utc,
        "fim_utc": datetime.now(UTC).isoformat(),
        "experimento": experimento.nome,
        "modo": modo,
        "passo_inicial": resultado.passo_inicial if resultado else None,
        "passo_final": resultado.passo_final if resultado else None,
        "total_passos": resultado.total_passos if resultado else None,
        "max_steps_session": args.max_steps_session,
        "status": status,
        "duracao_comando_s": round(duracao, 3),
        "dispositivo": "cuda",
        "pytorch": str(torch.__version__),
        "comando": shlex.join(["python", "train.py", *sys.argv[1:]]),
    })
    print(f"Duração do comando: {duracao:.1f} s (registrada em sessoes_comando.csv; tempos "
          "de treino e de parede do treino ficam no checkpoint e no resumo).")

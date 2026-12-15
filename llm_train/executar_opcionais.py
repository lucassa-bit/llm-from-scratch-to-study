"""Execução de uma extensão opcional (fase 4: MLA, MTP, BPE 8k, BPE 32k).

Reproduz as células 118-128 dos notebooks ``gpt_<experimento>_fase4.ipynb``, que diferem
entre si apenas no experimento, no tokenizador de preparo e em ``tipo_modelo``. Os testes
sintéticos (``testar_componentes_opcionais`` e ``verificar_pipeline_opcional``) usavam
``fork_rng`` e não alteravam o treino; não são executados pelo comando de treino.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import torch
from tokenizers import Tokenizer

from .comum import (
    assinatura_arquivo,
    assinatura_tokenizador,
    grafico_historico,
    salvar_log,
)
from .opcionais import (
    carregar_ids_opcionais,
    carregar_referencia_opcional,
    criar_execucao_opcional,
    finalizar_opcional,
    gerar_prompts_opcionais,
    medir_cache_mla,
    preparar_ordem_opcional,
    treinar_bpe_opcional,
    treinar_opcional,
)
from .protocolo import (
    DESCONHECIDO,
    PASTA_VANILLA,
    ErroTreino,
    ResultadoSessao,
    assinatura_codigo_train,
)

VOCABULARIOS = {"vocab_8k": 8000, "vocab_32k": 32000}
TIPOS_MODELO = {"mla": "mla", "mtp": "mtp", "vocab_8k": "denso", "vocab_32k": "denso"}
# Os notebooks admitem repetir janelas quando o vocabulário gera menos janelas que o
# orçamento fixo. Nesta série, só o 32k repetiu (6.426 janelas); o 8k não repetiu.
# A contagem fica em especificacao.exposicao.
ADMITIR_REPETICAO_VOCAB = True


def comparar_opcionais(pasta_saida, pasta_vanilla, experimento):
    """Adaptada da célula 87: lê e grava em ``pasta_saida`` (o notebook usava
    ``pasta_fase/resultados_<experimento>``) e imprime a tabela em vez de ``display``.
    """
    fontes = [('Vanilla 16k', Path(pasta_vanilla) / 'resumo.json', False)]
    fontes += [(experimento, Path(pasta_saida) / 'resumo.json', True)]
    pasta_comparacao = Path(pasta_saida)
    resumo_base = json.loads((Path(pasta_vanilla) / 'resumo.json').read_text(encoding='utf-8'))
    hash_base = resumo_base['sha256_checkpoints']['gpt_corpus.pt']
    linhas = []
    for nome, p, opcional in fontes:
        if not p.is_file():
            continue
        r = json.loads(p.read_text(encoding='utf-8'))
        val = r['validacao_melhor']
        if opcional and r['especificacao']['checkpoint_vanilla_sha256'] != hash_base:
            raise ValueError('O experimento usa outra referência vanilla.')
        for arquivo, esperado in r['sha256_checkpoints'].items():
            if assinatura_arquivo(p.parent / arquivo) != esperado:
                raise ValueError(f'Hash divergente: {p.parent / arquivo}')
        linhas.append({'modelo': nome, 'tokens': r['tokens_processados'],
                       'parametros': r['parametros_totais'], 'loss_token': val['loss'],
                       'perplexidade': val['perplexidade'], 'bpb': val['bpb'],
                       'tokens_s': r['tokens_por_segundo_treino'],
                       'pico_mib': r['pico_memoria_alocada_mib']})
    if len({r['tokens'] for r in linhas}) != 1:
        raise ValueError('Orçamentos diferentes na comparação.')
    salvar_log(pasta_comparacao / 'comparacao_vanilla.csv', linhas)
    texto = ['| Modelo | Parâmetros | Tokens | PPL | BPB | Tokens/s | Pico MiB |',
             '|---|---:|---:|---:|---:|---:|---:|']
    for r in linhas:
        texto.append(f"| {r['modelo']} | {r['parametros']} | {r['tokens']} | "
                     f"{r['perplexidade']:.2f} | {r['bpb']:.4f} | {r['tokens_s']:.0f} | "
                     f"{r['pico_mib']:.1f} |")
    tabela = '\n'.join(texto)
    (pasta_comparacao / 'comparacao_vanilla.md').write_text(tabela, encoding='utf-8')
    print(tabela)
    print('Entre tokenizadores diferentes, compare por BPB; perplexidades não são diretamente comparáveis.')
    return linhas


def _tamanho_vocabulario(interno, teste):
    if teste and interno in teste.vocabularios:
        return teste.vocabularios[interno]
    return VOCABULARIOS[interno]


def preparar_referencia(experimento, raiz):
    """Células 118-120 sem gravações: referência vanilla, dados e tokenizador 16k."""
    raiz = Path(raiz)
    pasta_vanilla = raiz / PASTA_VANILLA
    pasta_dados = raiz / "data"
    faltantes = [
        str(arquivo)
        for arquivo in [pasta_dados / "tokenizer.json", pasta_dados / "train.txt",
                        pasta_dados / "val.txt", pasta_vanilla / "resumo.json",
                        pasta_vanilla / "gpt_corpus.pt"]
        if not arquivo.is_file()
    ]
    if faltantes:
        raise FileNotFoundError("Arquivos necessários ausentes: " + ", ".join(faltantes))
    referencia = carregar_referencia_opcional(pasta_vanilla)
    for nome, chave in [("train.txt", "assinatura_treino"), ("val.txt", "assinatura_validacao")]:
        if assinatura_arquivo(pasta_dados / nome) != referencia["execucao"][chave]:
            raise ValueError("Texto diferente do vanilla: " + nome)
    tok_referencia = Tokenizer.from_file(str(pasta_dados / "tokenizer.json"))
    tok_referencia.no_padding()
    tok_referencia.no_truncation()
    if assinatura_tokenizador(tok_referencia) != referencia["tokenizador"]:
        raise ValueError("Tokenizador 16k diferente do vanilla.")
    pasta_preparo = raiz / "fase-4-opcionais" / "dados_preparados" / (
        "referencia_16k" if experimento.interno in ("mla", "mtp") else experimento.interno
    )
    return referencia, pasta_vanilla, pasta_dados, tok_referencia, pasta_preparo


def _configuracao(referencia, interno, tamanho_vocabulario):
    cfg = dict(referencia["configuracao"])
    cfg.update(tamanho_vocabulario=tamanho_vocabulario, tipo_modelo=TIPOS_MODELO[interno],
               dimensao_latente=64)
    return cfg


def _comparavel(especificacao):
    # Exposição e janelas dependem da tokenização completa; o executor confere a
    # especificação inteira antes de treinar.
    spec = {k: v for k, v in especificacao.items() if k != "exposicao"}
    spec["plano"] = {k: v for k, v in spec["plano"].items() if k != "janelas_disponiveis"}
    return spec


def metadados_salvos(experimento, salvo):
    """Especificação comparável, posição e orçamento de um checkpoint opcional."""
    especificacao = salvo.get("especificacao")
    if not isinstance(especificacao, dict) or especificacao.get("versao") != 2 \
            or "estado" not in salvo:
        raise ErroTreino(f"{experimento.checkpoint} não está no formato v2 da fase 4.")
    return (_comparavel(especificacao), salvo["estado"]["proximo_passo"],
            especificacao["plano"]["passos"])


def metadados_esperados(experimento, raiz, teste=None):
    """Especificação (sem exposição) que esta execução gravaria; não treina BPE."""
    referencia, _, _, tok_referencia, pasta_preparo = preparar_referencia(experimento, raiz)
    interno = experimento.interno
    if interno in ("mla", "mtp"):
        tokenizador = tok_referencia
    elif (pasta_preparo / "tokenizer.json").is_file():
        tokenizador = Tokenizer.from_file(str(pasta_preparo / "tokenizer.json"))
        tokenizador.no_padding()
        tokenizador.no_truncation()
    else:
        tokenizador = None
    tamanho = (tokenizador.get_vocab_size(with_added_tokens=True) if tokenizador
               else _tamanho_vocabulario(interno, teste))
    spec = {
        'versao': 2, 'experimento': interno,
        'configuracao': _configuracao(referencia, interno, tamanho),
        'checkpoint_vanilla_sha256': referencia['checkpoint_vanilla_sha256'],
        'plano': dict(referencia['plano']), 'scheduler': dict(referencia['scheduler']),
        'lote': referencia['execucao']['tamanho_lote'],
        'semente': referencia['execucao']['semente_inicial'],
        'tokenizador_sha256': assinatura_tokenizador(tokenizador) if tokenizador else DESCONHECIDO,
        'dados': {k: referencia['execucao'][k] for k in ['assinatura_treino', 'assinatura_validacao']},
        'assinatura_codigo': assinatura_codigo_train(), 'pytorch': str(torch.__version__),
        'objetivo': 'media_CE_t1_t2_t3' if interno == 'mtp' else 'CE_t1',
    }
    return _comparavel(spec)


def conferir_preparo(experimento, raiz, teste=None):
    """Reproduz, sem gravar, a aceitação do tokenizador preparado por ``treinar_bpe_opcional``.

    Retorna a lista de problemas; vazia se o tokenizador existente seria reutilizado ou se
    ainda não há preparo (então ele seria treinado).
    """
    import tokenizers as pacote_tokenizers

    if experimento.interno not in VOCABULARIOS:
        return []
    referencia, _, pasta_dados, _, pasta_preparo = preparar_referencia(experimento, raiz)
    arquivo, meta = pasta_preparo / "tokenizer.json", pasta_preparo / "tokenizer_meta.json"
    if not arquivo.is_file():
        return []
    esperado = {
        "vocabulario": _tamanho_vocabulario(experimento.interno, teste),
        "sha256_train": assinatura_arquivo(pasta_dados / "train.txt"),
        "tokenizador_referencia": referencia["tokenizador"],
        "tokenizers": pacote_tokenizers.__version__, "min_frequency": 2,
    }
    try:
        dados = json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, ValueError) as erro:
        return [f"{meta} ilegível: {erro}"]
    problemas = [
        f"{chave}: preparado={dados['especificacao'].get(chave)!r}, atual={valor!r}"
        for chave, valor in esperado.items() if dados["especificacao"].get(chave) != valor
    ]
    if assinatura_arquivo(arquivo) != dados.get("sha256"):
        conteudo = arquivo.read_bytes()
        if hashlib.sha256(conteudo.replace(b"\r\n", b"\n")).hexdigest() == dados.get("sha256"):
            relativo = arquivo.relative_to(Path(raiz)).as_posix()
            problemas.append(
                f"{relativo} está com fins de linha CRLF (conversão do git, core.autocrlf); "
                "o conteúdo com LF confere. Restaure sem conversão: "
                f"git -c core.autocrlf=false checkout -- {relativo}"
            )
        else:
            problemas.append(f"hash de {arquivo.name} difere do registrado em {meta.name}")
    return problemas


def executar(experimento, raiz, pasta_saida, retomar, max_passos_sessao=None, teste=None):
    """Treina (ou retoma) a extensão e, com o orçamento completo, produz os artefatos finais."""
    interno = experimento.interno
    dispositivo = torch.device(teste.dispositivo if teste else "cuda")
    referencia, pasta_vanilla, pasta_dados, tok_referencia, pasta_preparo = preparar_referencia(
        experimento, raiz
    )
    if interno in ("mla", "mtp"):
        tokenizador = tok_referencia
        usar_cache_original = True
    else:
        tokenizador = treinar_bpe_opcional(pasta_dados, pasta_preparo,
                                           _tamanho_vocabulario(interno, teste), referencia)
        usar_cache_original = False
    ids_treino, ids_validacao = carregar_ids_opcionais(
        pasta_dados, pasta_preparo, tokenizador, referencia,
        usar_cache_original=usar_cache_original,
    )
    ordem, exposicao = preparar_ordem_opcional(ids_treino, referencia, interno,
                                               ADMITIR_REPETICAO_VOCAB)
    print('Vocabulário:', tokenizador.get_vocab_size(with_added_tokens=True))
    print('Exposição:', json.dumps(exposicao, ensure_ascii=False, indent=2))
    if exposicao['janelas_repetidas']:
        print('Serão repetidas janelas para alcançar o orçamento fixo; a exposição está registrada acima.')

    cfg = _configuracao(referencia, interno, tokenizador.get_vocab_size(with_added_tokens=True))
    if not retomar and (Path(pasta_saida) / 'modelo.pt').is_file():
        raise FileExistsError('Já existe checkpoint. Use outra pasta para um novo treino.')
    execucao_opcional = criar_execucao_opcional(
        interno, pasta_saida, cfg, tokenizador, ids_treino, ids_validacao, ordem, exposicao,
        referencia, assinatura_codigo_train(), dispositivo,
    )
    passo_inicial = execucao_opcional['estado']['proximo_passo']
    treinar_opcional(execucao_opcional, (pasta_dados / 'val.txt').stat().st_size,
                     limite_passos=max_passos_sessao, permitir_cpu_teste=bool(teste))
    resumo_opcional = finalizar_opcional(execucao_opcional)
    st = execucao_opcional['estado']
    total = execucao_opcional['especificacao']['plano']['passos']
    if resumo_opcional is None:
        return ResultadoSessao(passo_inicial, st['proximo_passo'], total, False)

    grafico_historico(('Treino t+1', [r['loss_treino_acumulada'] for r in st['historico']]),
                      caminho=execucao_opcional['pasta_saida'] / 'treino.png',
                      tokens=[r['tokens'] for r in st['historico']])
    grafico_historico(('Validação', [r['loss'] for r in st['validacoes']]),
                      caminho=execucao_opcional['pasta_saida'] / 'validacao.png',
                      tokens=[r['tokens'] for r in st['validacoes']])
    if interno == 'mla':
        medir_cache_mla(execucao_opcional, pasta_vanilla)
    gerar_prompts_opcionais(execucao_opcional)
    comparar_opcionais(execucao_opcional['pasta_saida'], pasta_vanilla, interno)
    return ResultadoSessao(passo_inicial, st['proximo_passo'], total, True)

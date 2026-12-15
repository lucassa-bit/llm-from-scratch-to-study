# ruff: noqa: I001
"""Extensões opcionais (fase 4) copiadas literalmente de ``fase-4-opcionais/gpt_*_fase4.ipynb``.

Os quatro notebooks compartilham estas definições. ``tests/test_train.py`` confere a
identidade por AST com cada um deles. ``comparar_opcionais`` está adaptada em
``executar_opcionais.py`` por depender da pasta fixa ``resultados_<experimento>``. Não editar.
"""
import gc
import hashlib
import json
import math
import random
from contextlib import nullcontext
from pathlib import Path
from statistics import median
from time import perf_counter

import torch
from tokenizers import Tokenizer, models, pre_tokenizers, trainers
from torch.nn.attention import SDPBackend, sdpa_kernel

from llm_eval.models import AtencaoLatente, DatasetTokens, GptOpcional, GptPequeno

from .comum import (
    LotesRetomaveis,
    WarmupCosine,
    assinatura_arquivo,
    assinatura_tokenizador,
    contexto_amp,
    criar_otimizador,
    definir_semente,
    gerar_tokens,
    salvar_json,
    salvar_log,
    sincronizar,
)


def carregar_referencia_opcional(pasta):
    resumo = json.loads((Path(pasta) / 'resumo.json').read_text(encoding='utf-8'))
    caminho = Path(pasta) / 'gpt_corpus.pt'
    if assinatura_arquivo(caminho) != resumo['sha256_checkpoints'][caminho.name]:
        raise ValueError('Hash do vanilla diferente do registrado.')
    c = torch.load(caminho, map_location='cpu', weights_only=True)
    ref = {'resumo': resumo, 'configuracao': dict(c['configuracao']),
        'execucao': c['execucao'], 'plano': c['plano'], 'ordem': c['ordem_treino'].clone(),
        'tokenizador': c['assinatura_tokenizador'],
        'scheduler': c['estado_scheduler']['configuracao'],
        'checkpoint_vanilla_sha256': resumo['sha256_checkpoints']['gpt_corpus.pt']}
    del c
    return ref


def treinar_bpe_opcional(pasta_dados, destino, tamanho, referencia):
    from tokenizers import AddedToken
    import tokenizers as pacote_tokenizers
    destino = Path(destino); destino.mkdir(parents=True, exist_ok=True)
    original = Tokenizer.from_file(str(Path(pasta_dados) / 'tokenizer.json'))
    original.no_padding(); original.no_truncation()
    especificacao = {'vocabulario': tamanho,
        'sha256_train': assinatura_arquivo(Path(pasta_dados) / 'train.txt'),
        'tokenizador_referencia': referencia['tokenizador'],
        'tokenizers': pacote_tokenizers.__version__, 'min_frequency': 2}
    arquivo = destino / 'tokenizer.json'; meta = destino / 'tokenizer_meta.json'
    if arquivo.is_file():
        dados = json.loads(meta.read_text(encoding='utf-8'))
        if dados['especificacao'] != especificacao or assinatura_arquivo(arquivo) != dados['sha256']:
            raise ValueError('Tokenizador existente difere da preparação esperada. Preserve a pasta e use outra.')
        return Tokenizer.from_file(str(arquivo))
    configuracao = json.loads(original.to_str())
    especiais = [AddedToken(t['content'], single_word=t['single_word'],
        lstrip=t['lstrip'], rstrip=t['rstrip'], normalized=t['normalized'], special=t['special'])
        for t in configuracao['added_tokens'] if t['special']]
    tok = Tokenizer(models.BPE())
    if original.normalizer is not None:
        tok.normalizer = original.normalizer
    tok.pre_tokenizer = original.pre_tokenizer
    tok.post_processor = original.post_processor
    tok.decoder = original.decoder
    trainer = trainers.BpeTrainer(vocab_size=tamanho, min_frequency=2,
        special_tokens=especiais, initial_alphabet=pre_tokenizers.ByteLevel.alphabet(), show_progress=True)
    print(f'Treinando BPE {tamanho} somente em train.txt...', flush=True)
    tok.train([str(Path(pasta_dados) / 'train.txt')], trainer)
    tok.no_padding(); tok.no_truncation()
    if tok.get_vocab_size(with_added_tokens=True) != tamanho:
        raise ValueError('O corpus não produziu o tamanho de vocabulário solicitado.')
    tok.save(str(arquivo))
    salvar_json(meta, {'especificacao': especificacao, 'sha256': assinatura_arquivo(arquivo)})
    return tok


def carregar_ids_opcionais(pasta_dados, pasta_preparo, tok, referencia, usar_cache_original=False):
    from array import array
    import gc

    tok.no_padding(); tok.no_truncation()
    assinatura = assinatura_tokenizador(tok)
    chave = {'assinatura_treino': referencia['execucao']['assinatura_treino'],
        'assinatura_validacao': referencia['execucao']['assinatura_validacao'],
        'limite_caracteres': -1, 'tokenizador': assinatura}
    local = Path(pasta_preparo) / 'tokens_cache.pt'
    candidatos = ([Path(pasta_dados) / 'tokens_cache_fase1.pt'] if usar_cache_original else []) + [local]
    for p in candidatos:
        if p.is_file():
            c = torch.load(p, map_location='cpu', weights_only=True)
            if c.get('chave_tokenizacao') == chave:
                print('Cache validado:', p, flush=True)
                return c['treino'].long(), c['validacao'].long()
            del c
            gc.collect()

    # Dividir somente em uma fronteira que o proprio tokenizador trata
    # como token especial. Nao cortar texto por caracteres arbitrarios.
    separador = '<|endoftext|>'
    cfg = json.loads(tok.to_str())
    especial = next((x for x in cfg['added_tokens'] if x['content'] == separador), None)
    if (cfg['normalizer'] is not None or especial is None or
        not especial['special'] or especial['lstrip'] or especial['rstrip'] or
        especial['single_word'] or especial['normalized'] or
        cfg['pre_tokenizer'] != {'type': 'ByteLevel', 'add_prefix_space': False,
                                 'trim_offsets': True, 'use_regex': True}):
        raise ValueError('Preparacao por documentos requer o ByteLevel e o separador especial da referencia.')

    def trechos_documentos(caminho):
        pendente = ''
        with Path(caminho).open(encoding='utf-8', newline='') as f:
            while True:
                bloco = f.read(1024 * 1024)
                if not bloco:
                    break
                pendente += bloco
                while True:
                    posicao = pendente.find(separador)
                    if posicao < 0:
                        break
                    fim = posicao + len(separador)
                    yield pendente[:fim]
                    pendente = pendente[fim:]
                if len(pendente) > 16 * 1024 * 1024:
                    raise ValueError('Trecho maior que 16M caracteres sem separador. Confira train.txt/val.txt.')
        if pendente:
            yield pendente

    valores = []
    for nome in ['train.txt', 'val.txt']:
        print('Tokenizando por documentos, com memoria limitada:', nome, flush=True)
        ids = array('q')
        assert ids.itemsize == 8
        for numero, trecho in enumerate(trechos_documentos(Path(pasta_dados) / nome), start=1):
            encoding = tok.encode(trecho, add_special_tokens=False)
            ids.extend(encoding.ids)
            del encoding
            if numero % 500 == 0:
                print(f'{nome}: {numero:,} trechos | {len(ids):,} tokens', flush=True)
        if not ids:
            raise ValueError(f'Arquivo vazio: {nome}')
        valores.append(torch.frombuffer(ids, dtype=torch.long).clone())
        print(f'{nome} concluido: {len(ids):,} tokens', flush=True)
        del ids
        gc.collect()
    local.parent.mkdir(parents=True, exist_ok=True)
    temporario = local.with_suffix('.pt.tmp')
    torch.save({'chave_tokenizacao': chave, 'treino': valores[0], 'validacao': valores[1]}, temporario)
    temporario.replace(local)
    return tuple(valores)


def preparar_ordem_opcional(ids, referencia, experimento, permitir_repeticao):
    contexto = referencia['configuracao']['tamanho_contexto']
    lote = referencia['execucao']['tamanho_lote']
    passos = referencia['plano']['passos']
    disponiveis = len(DatasetTokens(ids, contexto, contexto))
    necessarias = passos * lote
    if disponiveis < 1:
        raise ValueError('Corpus sem janela completa.')
    if experimento in ['mla', 'mtp']:
        if disponiveis != referencia['plano']['janelas_disponiveis']:
            raise ValueError('Número de janelas diferente do vanilla.')
        ordem = referencia['ordem'].clone()
    else:
        if necessarias > disponiveis and not permitir_repeticao:
            raise ValueError('Vocabulário exige novo ciclo para alcançar o orçamento. Veja ADMITIR_REPETICAO_VOCAB e o README.')
        gerador = torch.Generator().manual_seed(referencia['execucao']['semente_inicial'])
        partes = []; restante = necessarias
        while restante:
            parte = torch.randperm(disponiveis, generator=gerador)[:min(restante, disponiveis)]
            partes.append(parte); restante -= len(parte)
        ordem = torch.cat(partes)
    exposicao = {'tokens_disponiveis': len(ids), 'janelas_disponiveis': disponiveis,
        'janelas_consumidas': len(ordem), 'janelas_unicas': int(ordem.unique().numel()),
        'janelas_repetidas': len(ordem) - int(ordem.unique().numel()),
        'epocas_equivalentes_janelas': len(ordem) / disponiveis,
        'ordem_sha256': hashlib.sha256(ordem.numpy().tobytes()).hexdigest()}
    assert len(ordem) == necessarias
    return ordem, exposicao


def lotes_opcionais(e, proximo_passo=0):
    cfg = e['especificacao']['configuracao']; lote = e['especificacao']['lote']
    classe = DatasetMultitoken if cfg['tipo_modelo'] == 'mtp' else DatasetTokens
    treino = classe(e['ids_treino'], cfg['tamanho_contexto'], cfg['tamanho_contexto'])
    validacao = DatasetTokens(e['ids_validacao'], cfg['tamanho_contexto'], cfg['tamanho_contexto'], incluir_cauda=True)
    def argumentos():
        return {'num_workers': 0, 'pin_memory': e['dispositivo'].type == 'cuda',
                'generator': torch.Generator().manual_seed(917)}
    return (torch.utils.data.DataLoader(treino, batch_sampler=LotesRetomaveis(e['ordem'], lote, proximo_passo), **argumentos()),
            torch.utils.data.DataLoader(validacao, batch_size=lote, shuffle=False, **argumentos()))


def calcular_perdas_opcionais(modelo, x, alvos, mtp):
    if mtp:
        logits = modelo(x, retornar_auxiliares=True)
        perdas = [torch.nn.functional.cross_entropy(p.flatten(0, 1), alvos[:, i].flatten(), ignore_index=-100)
                  for i, p in enumerate(logits)]
    else:
        logits = modelo(x)
        perdas = [torch.nn.functional.cross_entropy(logits.flatten(0, 1), alvos.flatten(), ignore_index=-100)]
    return sum(perdas) / len(perdas), perdas


@torch.no_grad()
def avaliar_opcional(modelo, loader, dispositivo, bytes_utf8):
    estava = modelo.training; modelo.eval()
    nll = 0.0; n = 0
    try:
        with sdpa_kernel(SDPBackend.FLASH_ATTENTION) if dispositivo.type == 'cuda' else nullcontext():
            for x, y in loader:
                quantidade = int((y != -100).sum())
                x, y = x.to(dispositivo), y.to(dispositivo)
                with contexto_amp(dispositivo, dispositivo.type == 'cuda'):
                    logits = modelo(x)
                    erro = torch.nn.functional.cross_entropy(logits.flatten(0, 1), y.flatten(), ignore_index=-100, reduction='sum')
                nll += erro.item(); n += quantidade
    finally:
        modelo.train(estava)
    if not n or not math.isfinite(nll):
        raise FloatingPointError('Avaliação vazia/não finita.')
    return {'tokens_avaliados': n, 'nll_nats': nll, 'loss': nll/n,
        'perplexidade': math.exp(nll/n) if nll/n < 709 else float('inf'),
        'bytes_utf8': bytes_utf8, 'bpb': nll/(bytes_utf8*math.log(2))}


def restaurar_aleatoriedade(checkpoint):
    if "rng_python" in checkpoint:
        random.setstate(checkpoint["rng_python"])
    if "rng_cpu" in checkpoint:
        torch.set_rng_state(checkpoint["rng_cpu"])
    estados = checkpoint.get("rng_cuda", [])
    if estados and torch.cuda.is_available():
        if len(estados) != torch.cuda.device_count():
            raise ValueError("Quantidade de GPUs mudou.")
        torch.cuda.set_rng_state_all(estados)


def criar_execucao_opcional(experimento, pasta_saida, cfg, tok, ids_treino, ids_val,
                           ordem, exposicao, referencia, assinatura_codigo, dispositivo):
    spec = {'versao': 2, 'experimento': experimento, 'configuracao': cfg,
        'checkpoint_vanilla_sha256': referencia['checkpoint_vanilla_sha256'],
        'plano': dict(referencia['plano'], janelas_disponiveis=exposicao['janelas_disponiveis']), 'scheduler': dict(referencia['scheduler']),
        'lote': referencia['execucao']['tamanho_lote'], 'semente': referencia['execucao']['semente_inicial'],
        'tokenizador_sha256': assinatura_tokenizador(tok),
        'dados': {k: referencia['execucao'][k] for k in ['assinatura_treino', 'assinatura_validacao']},
        'exposicao': exposicao, 'assinatura_codigo': assinatura_codigo, 'pytorch': str(torch.__version__),
        'objetivo': 'media_CE_t1_t2_t3' if experimento == 'mtp' else 'CE_t1'}
    pasta_saida = Path(pasta_saida); pasta_saida.mkdir(parents=True, exist_ok=True)
    c = None
    if (pasta_saida / 'modelo.pt').is_file():
        c = torch.load(pasta_saida / 'modelo.pt', map_location='cpu', weights_only=True)
        if c['especificacao'] != spec or not torch.equal(c['ordem'], ordem):
            raise ValueError('Checkpoint incompatível. Preserve a pasta e use outra execução.')
    definir_semente(spec['semente'])
    modelo = GptOpcional(**cfg).to(dispositivo)
    opt = criar_otimizador(modelo, fused=dispositivo.type == 'cuda', lr=spec['scheduler']['lr_max'])
    sch = WarmupCosine(opt, **spec['scheduler'])
    scaler = torch.amp.GradScaler('cuda', enabled=dispositivo.type == 'cuda')
    st = {'proximo_passo': 0, 'tokens': 0, 'nll_treino': 0.0,
        'soma_loss_aux': [0.0, 0.0], 'alvos_auxiliares': [0, 0],
        'tempo_treino_s': 0.0, 'tempo_parede_s': 0.0, 'pico_mib': 0.0,
        'updates_ignorados_amp': 0, 'historico': [], 'validacoes': [], 'melhor_loss': None}
    if c:
        modelo.load_state_dict(c['modelo'], strict=True); opt.load_state_dict(c['otimizador'])
        sch.load_state_dict(c['scheduler']); scaler.load_state_dict(c['scaler']); st = c['estado']
        if sch.proximo_passo != st['proximo_passo']:
            raise ValueError('Scheduler e posição diferentes.')
        restaurar_aleatoriedade(c)
        del c
    print('Experimento:', experimento, '| próximo passo (base zero):', st['proximo_passo'])
    print('Parâmetros:', sum(p.numel() for p in modelo.parameters()))
    return {'modelo': modelo, 'opt': opt, 'scheduler': sch, 'scaler': scaler, 'estado': st,
        'especificacao': spec, 'pasta_saida': pasta_saida, 'tokenizador': tok,
        'ids_treino': ids_treino, 'ids_validacao': ids_val, 'ordem': ordem, 'dispositivo': dispositivo}


def salvar_opcional(e, melhor=False):
    p = e['pasta_saida'] / ('modelo_melhor.pt' if melhor else 'modelo.pt')
    temp = p.with_suffix('.pt.tmp')
    torch.save({'especificacao': e['especificacao'], 'estado': e['estado'], 'ordem': e['ordem'],
        'modelo': e['modelo'].state_dict(), 'otimizador': e['opt'].state_dict(),
        'scheduler': e['scheduler'].state_dict(), 'scaler': e['scaler'].state_dict(),
        'tokenizador_json': e['tokenizador'].to_str(), 'rng_python': random.getstate(),
        'rng_cpu': torch.get_rng_state(), 'rng_cuda': torch.cuda.get_rng_state_all() if torch.cuda.is_available() else []}, temp)
    temp.replace(p)
    salvar_log(e['pasta_saida'] / 'performance.csv', e['estado']['historico'])
    salvar_log(e['pasta_saida'] / 'validacao.csv', e['estado']['validacoes'])


def treinar_opcional(e, bytes_validacao, limite_passos=None, permitir_cpu_teste=False):
    d=e['dispositivo']; st=e['estado']; spec=e['especificacao']; total=spec['plano']['passos']
    if d.type!='cuda' and not permitir_cpu_teste: raise RuntimeError('Treino oficial exige CUDA.')
    if d.type=='cuda' and not torch.backends.cuda.is_flash_attention_available(): raise RuntimeError('Flash indisponível.')
    assert st['tokens']==st['proximo_passo']*spec['plano']['tokens_por_passo']
    assert e['scheduler'].proximo_passo==st['proximo_passo']
    if st['proximo_passo']>=total: print('Orçamento concluído.'); return
    fim=min(total, st['proximo_passo']+limite_passos) if limite_passos else total
    modelo=torch.compile(e['modelo'], fullgraph=True) if d.type=='cuda' else e['modelo']
    treino, val=lotes_opcionais(e, st['proximo_passo']); it=iter(treino)
    marcas={math.ceil(total*i/10) for i in range(1,11)}
    t0=perf_counter(); parede_anterior=st['tempo_parede_s']; mtp=spec['configuracao']['tipo_modelo']=='mtp'
    def salvar(melhor=False):
        st['tempo_parede_s']=parede_anterior+perf_counter()-t0
        salvar_opcional(e)
        if melhor: salvar_opcional(e,True)
    def validar():
        m=avaliar_opcional(modelo,val,d,bytes_validacao)
        st['validacoes'].append({'passo':st['proximo_passo'],'tokens':st['tokens'],**m})
        melhor=st['melhor_loss'] is None or m['loss']<st['melhor_loss']
        if melhor:st['melhor_loss']=m['loss']
        print(f"Validação {st['proximo_passo']} | loss {m['loss']:.4f} | PPL {m['perplexidade']:.2f} | BPB {m['bpb']:.4f}",flush=True)
        salvar(melhor)
        if d.type=='cuda':torch.cuda.reset_peak_memory_stats()
    if not st['validacoes']:validar()
    modelo.train()
    if d.type=='cuda':torch.cuda.reset_peak_memory_stats()
    while st['proximo_passo']<fim:
        inicio=perf_counter(); x,y=next(it);x=x.to(d,non_blocking=True);y=y.to(d,non_blocking=True)
        opt=e['opt'];sc=e['scaler'];lr=opt.param_groups[0]['lr'];opt.zero_grad(set_to_none=True)
        with sdpa_kernel(SDPBackend.FLASH_ATTENTION) if d.type=='cuda' else nullcontext():
            with contexto_amp(d,d.type=='cuda'):
                loss,perdas=calcular_perdas_opcionais(modelo,x,y,mtp)
            if not torch.isfinite(loss).item():raise FloatingPointError('Loss não finita.')
            escala=sc.get_scale();sc.scale(loss).backward();sc.unscale_(opt)
            torch.nn.utils.clip_grad_norm_(e['modelo'].parameters(),1.0);sc.step(opt);sc.update()
        e['scheduler'].step(); valores=[p.item() for p in perdas]
        if mtp:
            for j in range(2):
                n=int((y[:,j+1]!=-100).sum());st['alvos_auxiliares'][j]+=n
                st['soma_loss_aux'][j]+=valores[j+1]*n
        sincronizar(d);st['tempo_treino_s']+=perf_counter()-inicio
        n=spec['plano']['tokens_por_passo'];st['tokens']+=n;st['proximo_passo']+=1
        st['nll_treino']+=valores[0]*n;st['updates_ignorados_amp']+=int(sc.get_scale()<escala)
        if d.type=='cuda':st['pico_mib']=max(st['pico_mib'],torch.cuda.max_memory_allocated()/1024**2)
        passo=st['proximo_passo']
        if passo%50==0 or passo in marcas or passo==fim:
            row={'passo':passo,'tokens':st['tokens'],'lr':lr,'loss_treino_acumulada':st['nll_treino']/st['tokens'],
                'loss_objetivo_lote':sum(valores)/len(valores),'loss_t1_lote':valores[0],
                'loss_t2_lote':valores[1] if mtp else None,'loss_t3_lote':valores[2] if mtp else None,
                'tokens_s_treino':st['tokens']/st['tempo_treino_s'],'pico_memoria_mib':st['pico_mib']}
            st['historico'].append(row)
            print(f"Treino {passo}/{total} | loss t+1 {valores[0]:.4f} | {row['tokens_s_treino']:.0f} tokens/s",flush=True)
        if passo in marcas:validar()
        elif passo%500==0 or passo==fim:salvar()
    print('Sessão encerrada:',st['proximo_passo'],'passos;',st['tokens'],'tokens principais.')


def finalizar_opcional(e):
    st=e['estado'];spec=e['especificacao']
    if st['proximo_passo']!=spec['plano']['passos']:
        print('Orçamento ainda não concluído; resumo final não produzido.');return None
    total=sum(p.numel() for p in e['modelo'].parameters())
    auxiliares=sum(p.numel() for p in e['modelo'].cabecas_auxiliares.parameters()) if spec['configuracao']['tipo_modelo']=='mtp' else 0
    resumo={'experimento':spec['experimento'],'especificacao':spec,'tokens_processados':st['tokens'],
        'parametros_totais':total,'parametros_ativos_treino':total,
        'parametros_ativos_inferencia':total-auxiliares,
        'alvos_auxiliares':st['alvos_auxiliares'],
        'validacao_melhor':min(st['validacoes'],key=lambda r:r['loss']),
        'tempo_treino_s':st['tempo_treino_s'],'tempo_parede_s':st['tempo_parede_s'],
        'tokens_por_segundo_treino':st['tokens']/st['tempo_treino_s'],
        'pico_memoria_alocada_mib':st['pico_mib'],'updates_ignorados_amp':st['updates_ignorados_amp'],
        'sha256_checkpoints':{f:assinatura_arquivo(e['pasta_saida']/f) for f in ['modelo.pt','modelo_melhor.pt']}}
    salvar_json(e['pasta_saida']/'resumo.json',resumo)
    print(json.dumps(resumo,ensure_ascii=False,indent=2));return resumo


@torch.no_grad()
def forward_cache_opcional(modelo, ids, cache=None):
    """Inferência causal: prefill completo ou um token com passado; sem janela móvel."""
    if modelo.training: raise ValueError('Cache exige modelo.eval().')
    inicio=0 if cache is None else cache['comprimento']
    if cache is not None and ids.shape[1]!=1: raise ValueError('Após prefill, informe um token por chamada.')
    if inicio+ids.shape[1]>modelo.embedding_posicoes.num_embeddings: raise ValueError('Cache excede as posições aprendidas.')
    pos=torch.arange(inicio,inicio+ids.shape[1],device=ids.device)
    h=modelo.dropout_embedding(modelo.embedding_tokens(ids)+modelo.embedding_posicoes(pos))
    novos=[]
    blocos=list(modelo.transformer) if isinstance(modelo.transformer,torch.nn.Sequential) else [modelo.transformer]
    for numero,bloco in enumerate(blocos):
        x=bloco.norm_atencao(h);a=bloco.atencao
        anterior=None if cache is None else cache['blocos'][numero]
        if isinstance(a,AtencaoLatente):
            q=a.cabecas(a.camada_linear_query(x));c=a.comprimir_kv(x)
            if anterior is not None:c=torch.cat([anterior['latente'],c],dim=1)
            # Absorve a expansão K na query e aplica expansão V após a atenção.
            # Assim o decode não materializa K/V expandidos para todo o passado.
            wk=a.expandir_key.weight.reshape(a.qtd_cabecas,a.dimensao_por_cabeca,-1)
            wv=a.expandir_value.weight.reshape(a.qtd_cabecas,a.dimensao_por_cabeca,-1)
            q=torch.einsum('bhtd,hdl->bhtl',q,wk)
            k=c[:,None].expand(-1,a.qtd_cabecas,-1,-1);v=k
            novo={'latente':c}
        else:
            b,t=x.shape[:2]
            q=a.ajustando_cabecas(a.camada_linear_query(x),b,t)
            k=a.ajustando_cabecas(a.camada_linear_key(x),b,t)
            v=a.ajustando_cabecas(a.camada_linear_value(x),b,t)
            if anterior is not None:
                k=torch.cat([anterior['k'],k],dim=2);v=torch.cat([anterior['v'],v],dim=2)
            novo={'k':k,'v':v}
        # Query única após prefill enxerga todo o passado, inclusive a posição atual.
        y=torch.nn.functional.scaled_dot_product_attention(q,k,v,is_causal=cache is None,
            dropout_p=0.0,scale=a.dimensao_por_cabeca**-0.5)
        if isinstance(a,AtencaoLatente):y=torch.einsum('bhtl,hdl->bhtd',y,wv)
        y=a.saida_linear(y.transpose(1,2).reshape(x.shape))
        h=h+bloco.dropout_residual(y)
        h=h+bloco.dropout_residual(bloco.mlp(bloco.norm_mlp(h)))
        novos.append(novo)
    return modelo.projecao_logits(modelo.layer_norm(h)),{'comprimento':inicio+ids.shape[1],'blocos':novos}


def bytes_cache_opcional(cache):
    return sum(t.numel()*t.element_size() for bloco in cache['blocos'] for t in bloco.values())


def carregar_melhor_opcional(e):
    resumo=json.loads((e['pasta_saida']/'resumo.json').read_text(encoding='utf-8'))
    p=e['pasta_saida']/'modelo_melhor.pt'
    if assinatura_arquivo(p)!=resumo['sha256_checkpoints'][p.name]:raise ValueError('Hash divergente.')
    c=torch.load(p,map_location='cpu',weights_only=True)
    m=GptOpcional(**c['especificacao']['configuracao']);m.load_state_dict(c['modelo'],strict=True)
    del c
    return m.to(e['dispositivo']).eval()


@torch.no_grad()
def medir_cache_mla(e,pasta_vanilla):
    if e['especificacao']['configuracao']['tipo_modelo']!='mla':return
    if e['dispositivo'].type!='cuda':print('Medição de cache/latência GPU pendente.');return
    resumo=json.loads((Path(pasta_vanilla)/'resumo.json').read_text(encoding='utf-8'))
    p=Path(pasta_vanilla)/'gpt_corpus_melhor.pt'
    if assinatura_arquivo(p)!=resumo['sha256_checkpoints'][p.name]:raise ValueError('Hash do melhor vanilla difere.')
    with torch.random.fork_rng(devices=[torch.cuda.current_device()]):
        c=torch.load(p,map_location='cpu',weights_only=True)
        base=GptPequeno(**c['configuracao']);base.load_state_dict(c['estado_modelo']);del c
        base=base.cuda().eval();mla=carregar_melhor_opcional(e)
        entradas=e['ids_validacao'][:256].reshape(1,-1).cuda()
        linhas=[];tempos=[]
        for nome,modelo in [('Vanilla',base),('MLA conjunta',mla)]:
            for comprimento in [32,64,128,256]:
                with torch.autocast('cuda',dtype=torch.float16),sdpa_kernel(SDPBackend.FLASH_ATTENTION):
                    logits,cache=forward_cache_opcional(modelo,entradas[:,:comprimento])
                linhas.append({'modelo':nome,'batch':1,'tokens_cache':comprimento,'dtype':'fp16',
                    'bytes_cache_persistente':bytes_cache_opcional(cache)})
                del logits,cache
            for repeticao in range(4):
                gc.collect();torch.cuda.empty_cache();antes=torch.cuda.memory_allocated();torch.cuda.reset_peak_memory_stats()
                with torch.autocast('cuda',dtype=torch.float16),sdpa_kernel(SDPBackend.FLASH_ATTENTION):
                    logits,cache=forward_cache_opcional(modelo,entradas[:,:32])
                    torch.cuda.synchronize();inicio=perf_counter()
                    for j in range(32,96):logits,cache=forward_cache_opcional(modelo,entradas[:,j:j+1],cache)
                    torch.cuda.synchronize();tempo=perf_counter()-inicio
                if repeticao:
                    tempos.append({'modelo':nome,'repeticao':repeticao,'prefill':32,'decode_tokens':64,
                        'tempo_decode_s':tempo,'tokens_s_decode':64/tempo,
                        'cache_final_bytes':bytes_cache_opcional(cache),
                        'pico_incremental_mib':(torch.cuda.max_memory_allocated()-antes)/1024**2})
                del logits,cache
        salvar_log(e['pasta_saida']/'cache_bytes.csv',linhas)
        salvar_log(e['pasta_saida']/'cache_latencia.csv',tempos)
        for nome in ['Vanilla','MLA conjunta']:
            valores=[r['tokens_s_decode'] for r in tempos if r['modelo']==nome]
            print(nome,'decode mediano:',median(valores),'tokens/s')
        del base,mla,entradas
    gc.collect();torch.cuda.empty_cache()
    print('Cache persistente e pico incremental separados. Não interpretar cache como VRAM total.')


def gerar_prompts_opcionais(e):
    modelo=carregar_melhor_opcional(e);saida=[]
    # A função geral de geração usa o tokenizador global da execução selecionada.
    with torch.random.fork_rng(devices=[torch.cuda.current_device()] if e['dispositivo'].type=='cuda' else []):
        for i,prompt in enumerate(['Nos últimos anos,','Este trabalho tem como objetivo','No contexto brasileiro,']):
            entrada=torch.tensor([e['tokenizador'].encode(prompt,add_special_tokens=False).ids],device=e['dispositivo'])
            for modo in ['gulosa','amostragem']:
                torch.manual_seed(42+i+(100 if modo=='amostragem' else 0))
                ids=gerar_tokens(modelo,entrada,60,e['especificacao']['configuracao']['tamanho_contexto'],
                    temperatura=.9 if modo=='amostragem' else 1.,top_k=20 if modo=='amostragem' else 1,
                    top_p=.9 if modo=='amostragem' else None)
                texto=e['tokenizador'].decode(ids[0,entrada.shape[1]:].tolist())
                saida.append({'prompt':prompt,'modo':modo,'novos_tokens':60,'semente':42+i+(100 if modo=='amostragem' else 0),'continuacao':texto})
                print(prompt,modo,'\n',texto,'\n')
    salvar_json(e['pasta_saida']/'amostras_oficiais.json',saida)
    del modelo;gc.collect()
    if e['dispositivo'].type=='cuda':torch.cuda.empty_cache()
    return saida


class DatasetMultitoken(DatasetTokens):
    def __getitem__(self, indice):
        x, _ = super().__getitem__(indice)
        inicio = indice * self.passo
        alvos = []
        for deslocamento in [1, 2, 3]:
            y = self.ids[inicio + deslocamento:inicio + deslocamento + self.tamanho_contexto]
            y = torch.nn.functional.pad(y, (0, self.tamanho_contexto - len(y)), value=-100)
            alvos.append(y)
        return x, torch.stack(alvos)

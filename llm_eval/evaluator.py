"""CLI, integridade, tokenização e métricas da avaliação independente."""
from __future__ import annotations

import argparse
from array import array
from contextlib import nullcontext
import csv
from datetime import datetime, timezone
import gc
import hashlib
import json
import math
from pathlib import Path
import sys
from time import perf_counter

import torch
from torch.nn.attention import SDPBackend, sdpa_kernel
from tokenizers import Tokenizer
import tokenizers

from .models import DatasetTokens, GptPequeno, GptMoE, GptRmsNormSwiGLU, GptOpcional

MODELS = {
    'vanilla': 'fase-1/resultados_fase1_wsl_flash/gpt_corpus_melhor.pt',
    'moe-ativos': 'fase-2/resultados_treino_2_ativos/moe_melhor.pt',
    'moe-totais': 'fase-2/resultados_treino_3_totais/moe_melhor.pt',
    'rmsnorm-swiglu': 'fase-3/resultados_treino_4_rmsnorm_swiglu/gpt_rmsnorm_swiglu_melhor.pt',
    'mla': 'fase-4-opcionais/resultados_mla/modelo_melhor.pt',
    'mtp': 'fase-4-opcionais/resultados_mtp/modelo_melhor.pt',
    'vocab-8k': 'fase-4-opcionais/resultados_vocab_8k/modelo_melhor.pt',
    'vocab-32k': 'fase-4-opcionais/resultados_vocab_32k/modelo_melhor.pt',
}


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def require_hash(actual, expected, label):
    if not isinstance(expected, str) or len(expected) != 64:
        raise ValueError(f'SHA-256 esperado ausente/inválido: {label}')
    if actual.lower() != expected.lower():
        raise ValueError(f'SHA-256 diferente: {label}. Esperado {expected}; recebido {actual}.')


def load_checkpoint(path, summary_path=None, expected_hash=None):
    """Valida bytes ANTES de desserializar; nunca permite pickle irrestrito."""
    path = Path(path).resolve()
    summary_path = Path(summary_path).resolve() if summary_path else path.parent / 'resumo.json'
    summary = json.loads(summary_path.read_text(encoding='utf-8')) if summary_path.is_file() else {}
    registered = summary.get('sha256_checkpoints', {}).get(path.name)
    if expected_hash and registered:
        require_hash(expected_hash, registered, 'hash informado versus resumo')
    actual = sha256(path)
    require_hash(actual, expected_hash or registered, str(path))
    checkpoint = torch.load(path, map_location='cpu', weights_only=True)
    if not isinstance(checkpoint, dict):
        raise ValueError('Checkpoint precisa ser um dicionário da série.')
    spec = checkpoint.get('especificacao')
    if summary.get('especificacao') is not None and summary['especificacao'] != spec:
        raise ValueError('Especificação do checkpoint diferente do resumo.')
    if summary.get('configuracao') is not None and summary['configuracao'] != checkpoint.get('configuracao'):
        raise ValueError('Configuração do checkpoint diferente do resumo.')
    return checkpoint, summary, actual


def build_model(checkpoint):
    spec = checkpoint.get('especificacao', {})
    if 'configuracao_moe' in spec:
        cfg = dict(spec['configuracao_base'])
        model = GptMoE(cfg, **spec['configuracao_moe'])
        kind = 'moe'
        state = checkpoint['modelo']
    else:
        cfg = dict(spec.get('configuracao', checkpoint.get('configuracao', {})))
        kind = cfg.get('tipo_modelo', 'vanilla')
        if kind == 'rmsnorm_swiglu':
            model = GptRmsNormSwiGLU(**cfg)
        elif kind in ('mla', 'mtp', 'denso'):
            model = GptOpcional(**cfg)
        elif kind == 'vanilla':
            model = GptPequeno(**cfg)
        else:
            raise ValueError(f'Arquitetura não suportada: {kind}')
        state = checkpoint.get('estado_modelo', checkpoint.get('modelo'))
    if not state:
        raise ValueError('Checkpoint sem pesos.')
    model.load_state_dict(state, strict=True)
    return model, cfg, kind


def expected_signatures(checkpoint):
    spec = checkpoint.get('especificacao', {})
    execution = checkpoint.get('execucao', {})
    tokenizer_hash = spec.get('tokenizador_sha256') or spec.get('assinatura_tokenizador') or checkpoint.get('assinatura_tokenizador')
    data_hash = spec.get('dados', {}).get('assinatura_validacao') or spec.get('assinatura_validacao') or execution.get('assinatura_validacao')
    return tokenizer_hash, data_hash


def load_tokenizer(checkpoint, root, override=None):
    spec = checkpoint.get('especificacao', {})
    experiment = spec.get('experimento', '')
    if override:
        path = Path(override).resolve()
    elif experiment in ('vocab_8k', 'vocab_32k'):
        path = root / 'fase-4-opcionais/dados_preparados' / experiment / 'tokenizer.json'
    else:
        path = root / 'data/tokenizer.json'
    embedded = checkpoint.get('tokenizador_json')
    if path.is_file():
        tok = Tokenizer.from_file(str(path))
        origin = str(path)
    elif embedded:
        tok = Tokenizer.from_str(embedded)
        origin = 'tokenizador_json do checkpoint'
    else:
        raise FileNotFoundError(f'Tokenizador não encontrado: {path}. Use --tokenizer.')
    tok.no_padding()
    tok.no_truncation()
    digest = hashlib.sha256(tok.to_str().encode('utf-8')).hexdigest()
    expected, _ = expected_signatures(checkpoint)
    require_hash(digest, expected, 'assinatura serializada do tokenizador')
    return tok, digest, origin


def document_chunks(path, separator='<|endoftext|>'):
    """Preserva CRLF e divide apenas após um token especial indivisível."""
    pending = ''
    with Path(path).open(encoding='utf-8', newline='') as f:
        while block := f.read(1024 * 1024):
            pending += block
            while (index := pending.find(separator)) >= 0:
                end = index + len(separator)
                yield pending[:end]
                pending = pending[end:]
            if len(pending) > 16 * 1024 * 1024:
                raise ValueError('Mais de 16M caracteres sem separador; use --tokenization full ou confira os dados.')
    if pending:
        yield pending


def supports_documents(tok):
    cfg = json.loads(tok.to_str())
    special = next((x for x in cfg['added_tokens'] if x['content'] == '<|endoftext|>'), None)
    return (cfg['normalizer'] is None and special is not None and special['special']
            and not any(special[k] for k in ('lstrip', 'rstrip', 'single_word', 'normalized'))
            and cfg['pre_tokenizer'] == {'type': 'ByteLevel', 'add_prefix_space': False,
                                          'trim_offsets': True, 'use_regex': True})


def tokenize_text(path, tok, mode='auto'):
    by_document = supports_documents(tok)
    if mode == 'documents' and not by_document:
        raise ValueError('Tokenizador não permite divisão segura por documentos.')
    if mode == 'full' or (mode == 'auto' and not by_document):
        with Path(path).open(encoding='utf-8', newline='') as f:
            text = f.read()
        ids = torch.tensor(tok.encode(text, add_special_tokens=False).ids, dtype=torch.long)
        actual_mode = 'full'
    else:
        values = array('q')
        if values.itemsize != 8:
            raise RuntimeError('A plataforma precisa oferecer array de inteiros de 64 bits.')
        for chunk in document_chunks(path):
            values.extend(tok.encode(chunk, add_special_tokens=False).ids)
        ids = torch.frombuffer(values, dtype=torch.long).clone() if values else torch.empty(0, dtype=torch.long)
        actual_mode = 'documents'
    if len(ids) < 2:
        raise ValueError('Texto precisa produzir ao menos dois tokens.')
    return ids, actual_mode


def execution_options(device, precision, backend):
    if precision == 'auto':
        precision = 'fp16' if device.type == 'cuda' else 'fp32'
    if precision == 'fp16' and device.type != 'cuda':
        raise ValueError('FP16 requer CUDA; use --precision fp32 na CPU.')
    flash_ok = torch.backends.cuda.is_flash_attention_available()
    if backend == 'auto':
        backend = 'flash' if device.type == 'cuda' and precision == 'fp16' and flash_ok else 'math'
    if backend == 'flash' and (device.type != 'cuda' or precision != 'fp16'):
        raise ValueError('Backend flash requer CUDA e --precision fp16.')
    if backend == 'flash' and not flash_ok:
        raise ValueError('Este PyTorch não foi compilado com FlashAttention; use --backend math.')
    return precision, backend


@torch.inference_mode()
def evaluate_model(model, ids, context, batch_size, device, precision, backend, reduction='sum', progress=50):
    dataset = DatasetTokens(ids, context, context, incluir_cauda=True)
    loader = torch.utils.data.DataLoader(dataset, batch_size=batch_size, shuffle=False, num_workers=0)
    model.eval()
    total_nll = 0.0
    count = 0
    started = perf_counter()
    attention = SDPBackend.FLASH_ATTENTION if backend == 'flash' else SDPBackend.MATH
    with sdpa_kernel(attention):
        for step, (x, y) in enumerate(loader, 1):
            valid = int((y != -100).sum())
            x, y = x.to(device), y.to(device)
            amp = torch.autocast('cuda', dtype=torch.float16) if precision == 'fp16' else nullcontext()
            with amp:
                output = model(x)
                logits = output[0] if isinstance(output, tuple) else output
                loss = torch.nn.functional.cross_entropy(logits.flatten(0, 1), y.flatten(),
                                                         ignore_index=-100, reduction=reduction)
            value = loss.item()
            total_nll += value * valid if reduction == 'mean' else value
            count += valid
            if progress and (step % progress == 0 or step == len(loader)):
                print(f'Avaliação {step}/{len(loader)} | {count:,} alvos | loss {total_nll/count:.6f}', flush=True)
    if count != len(ids)-1:
        raise RuntimeError('Cobertura incompleta dos alvos, incluindo a cauda.')
    if not math.isfinite(total_nll):
        raise FloatingPointError('NLL não finita.')
    loss = total_nll/count
    return {'tokens_avaliados': count, 'nll_nats': total_nll, 'loss': loss,
            'perplexidade': math.exp(loss) if loss < 709 else None,
            'tempo_avaliacao_s': perf_counter()-started}


def evaluate_checkpoint(path, args, label):
    print(f'\nModelo: {label} | checkpoint: {path}', flush=True)
    checkpoint, summary, digest = load_checkpoint(path, args.summary, args.expected_sha256)
    spec = checkpoint.get('especificacao', {})
    cfg_saved = spec.get('configuracao_base', spec.get('configuracao', checkpoint.get('configuracao', {})))
    tok, tok_hash, tok_source = load_tokenizer(checkpoint, args.root, args.tokenizer)
    if tok.get_vocab_size(with_added_tokens=True) != cfg_saved['tamanho_vocabulario']:
        raise ValueError('Vocabulário não corresponde à arquitetura do checkpoint.')
    data_path = args.data or args.root / 'data' / f'{args.split}.txt'
    data_path = data_path.resolve()
    data_hash = sha256(data_path)
    _, expected_val = expected_signatures(checkpoint)
    if args.split == 'val':
        require_hash(data_hash, expected_val, 'texto de validação')
    byte_count = data_path.stat().st_size
    if not byte_count:
        raise ValueError('Texto vazio.')
    ids, tokenization_mode = tokenize_text(data_path, tok, args.tokenization)
    if int(ids.min()) < 0 or int(ids.max()) >= cfg_saved['tamanho_vocabulario']:
        raise ValueError('ID fora do vocabulário do modelo.')
    model, cfg, kind = build_model(checkpoint)
    num_parameters = sum(p.numel() for p in model.parameters())
    if summary.get('parametros_totais') is not None and summary['parametros_totais'] != num_parameters:
        raise ValueError('Número de parâmetros diferente do resumo.')
    batch_size = args.batch_size or spec.get('tamanho_lote') or spec.get('lote') or checkpoint.get('execucao', {}).get('tamanho_lote', 8)
    device = torch.device(('cuda' if torch.cuda.is_available() else 'cpu') if args.device == 'auto' else args.device)
    if device.type == 'cuda' and not torch.cuda.is_available():
        raise ValueError('CUDA indisponível neste ambiente.')
    precision, backend = execution_options(device, args.precision, args.backend)
    if backend == 'flash' and not cfg.get('usar_sdpa', True):
        raise ValueError('Checkpoint usa atenção manual; --backend flash não se aplica.')
    # Os checkpoints carregados são FP32; autocast reproduz a precisão do notebook.
    model.to(device)
    # Formatos 4 (fases 1/3) usam mean*contagem; MoE/opcionais usam soma.
    reduction = 'mean' if 'estado_modelo' in checkpoint else 'sum'
    result = evaluate_model(model, ids, cfg['tamanho_contexto'], batch_size, device,
                            precision, backend, reduction, args.progress)
    result.update({'modelo': label, 'arquitetura': kind, 'split': args.split,
                   'checkpoint': str(Path(path).resolve()), 'checkpoint_sha256': digest,
                   'tokenizador': tok_source, 'tokenizador_sha256': tok_hash,
                   'dados': str(data_path), 'dados_sha256': data_hash, 'bytes_utf8': byte_count,
                   'bpb': result['nll_nats']/(byte_count*math.log(2)),
                   'parametros_totais': num_parameters, 'contexto': cfg['tamanho_contexto'],
                   'tamanho_lote': batch_size, 'precisao': precision, 'backend': backend,
                   'dispositivo': str(device), 'tokenizacao': tokenization_mode,
                   'reducao_nll': reduction, 'pytorch': str(torch.__version__),
                   'tokenizers': tokenizers.__version__, 'configuracao': cfg,
                   'avaliado_em_utc': datetime.now(timezone.utc).isoformat()})
    reference = summary.get('validacao_melhor')
    best = 'melhor' in Path(path).stem and digest == summary.get('sha256_checkpoints', {}).get(Path(path).name)
    if args.split == 'val' and reference and best:
        result['referencia_validacao'] = {k: reference[k] for k in ('loss', 'perplexidade', 'bpb')}
        result['delta_bpb_referencia'] = result['bpb']-reference['bpb']
        result['confere_referencia'] = abs(result['delta_bpb_referencia']) <= args.tolerance
    elif args.check_reference:
        raise ValueError('--check-reference requer validação e melhor checkpoint identificado no resumo.')
    print(f"Loss {result['loss']:.6f} | PPL {result['perplexidade']} | BPB {result['bpb']:.6f}", flush=True)
    del model, checkpoint, ids
    gc.collect()
    if device.type == 'cuda':
        torch.cuda.empty_cache()
    return result


def save_results(directory, results, errors):
    payload = {'resultados': results, 'erros': errors}
    temporary = directory/'resultados.json.tmp'
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf-8')
    temporary.replace(directory/'resultados.json')
    fields = ['modelo', 'split', 'loss', 'perplexidade', 'bpb', 'tokens_avaliados', 'bytes_utf8',
              'checkpoint_sha256', 'tokenizador_sha256', 'dados_sha256', 'precisao', 'backend',
              'tempo_avaliacao_s', 'delta_bpb_referencia', 'confere_referencia']
    with (directory/'resultados.csv.tmp').open('w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(results)
    (directory/'resultados.csv.tmp').replace(directory/'resultados.csv')


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    selection = p.add_mutually_exclusive_group(required=True)
    selection.add_argument('--model', choices=MODELS)
    selection.add_argument('--checkpoint', type=Path)
    selection.add_argument('--all', action='store_true', help='Avalia os oito melhores checkpoints sequencialmente.')
    p.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1], help='Raiz do projeto; padrão: pasta de evaluate.py.')
    p.add_argument('--split', choices=('val', 'test'), default='val')
    p.add_argument('--data', type=Path, help='Texto UTF-8; padrão: ROOT/data/SPLIT.txt.')
    p.add_argument('--tokenizer', type=Path, help='Tokenizador de um checkpoint; assinatura deve conferir.')
    p.add_argument('--summary', type=Path, help='Resumo de um checkpoint; padrão: resumo.json ao lado do peso.')
    p.add_argument('--expected-sha256', help='Hash explícito quando não houver entrada no resumo.')
    p.add_argument('--device', choices=('auto', 'cpu', 'cuda'), default='auto')
    p.add_argument('--precision', choices=('auto', 'fp32', 'fp16'), default='auto')
    p.add_argument('--backend', choices=('auto', 'flash', 'math'), default='auto')
    p.add_argument('--tokenization', choices=('auto', 'documents', 'full'), default='auto')
    p.add_argument('--batch-size', type=int, help='Padrão: lote registrado, normalmente 8.')
    p.add_argument('--progress', type=int, default=50, help='Intervalo de progresso; zero desativa.')
    p.add_argument('--check-reference', action='store_true', help='Retorna erro se BPB de validação divergir da referência além da tolerância.')
    p.add_argument('--tolerance', type=float, default=1e-4, help='Tolerância absoluta de BPB para --check-reference.')
    p.add_argument('--output-dir', type=Path, help='Pasta nova/vazia; padrão: ROOT/avaliacoes/SPLIT_DATA_UTC.')
    return p


def main(argv=None):
    p = parser()
    args = p.parse_args(argv)
    args.root = args.root.expanduser().resolve()
    if args.batch_size is not None and args.batch_size <= 0:
        p.error('--batch-size deve ser positivo.')
    if args.progress < 0 or not math.isfinite(args.tolerance) or args.tolerance < 0:
        p.error('--progress e --tolerance devem ser não negativos e finitos.')
    if args.all and (args.tokenizer or args.summary or args.expected_sha256):
        p.error('--all não aceita --tokenizer, --summary ou --expected-sha256 compartilhados.')
    if args.check_reference and args.split != 'val':
        p.error('--check-reference só pode comparar validação.')
    selected = list(MODELS.items()) if args.all else [(args.model, MODELS[args.model])] if args.model else [('checkpoint', args.checkpoint)]
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ')
    directory = (args.output_dir or args.root/'avaliacoes'/f'{args.split}_{stamp}').resolve()
    if directory.exists() and any(directory.iterdir()):
        p.error(f'Pasta de saída precisa estar vazia: {directory}')
    directory.mkdir(parents=True, exist_ok=True)
    results, errors = [], []
    for label, relative in selected:
        path = Path(relative)
        if not path.is_absolute():
            path = args.root/path
        try:
            result = evaluate_checkpoint(path, args, label)
            results.append(result)
            if args.check_reference and not result['confere_referencia']:
                errors.append({'modelo': label, 'erro': 'BPB fora da tolerância da referência.'})
        except (OSError, ValueError, RuntimeError, KeyError, TypeError, FloatingPointError) as e:
            print(f'ERRO [{label}]: {e}', file=sys.stderr, flush=True)
            errors.append({'modelo': label, 'erro': str(e)})
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        save_results(directory, results, errors)
    print(f'Resultados: {directory}')
    return 1 if errors else 0

"""Testes com modelos pequenos; não requer os pesos nem o corpus oficiais."""

import hashlib
import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import torch
from tokenizers import Tokenizer, decoders, models, pre_tokenizers, trainers

from llm_eval.evaluator import (
    MODELS,
    build_model,
    document_chunks,
    evaluate_model,
    execution_options,
    load_checkpoint,
    load_tokenizer,
    main,
    sha256,
    tokenize_text,
)
from llm_eval.models import (
    DatasetTokens,
    GptMoE,
    GptOpcional,
    GptPequeno,
    GptRmsNormSwiGLU,
)

torch.set_num_threads(1)


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "data").mkdir()
        self.data = self.root / "data/val.txt"
        self.data.write_bytes("O gato dorme.\r\nA ação continua.".encode("utf-8"))
        self.tok = Tokenizer(
            models.WordLevel(
                {
                    "[UNK]": 0,
                    "O": 1,
                    "gato": 2,
                    "dorme": 3,
                    ".": 4,
                    "A": 5,
                    "ação": 6,
                    "continua": 7,
                },
                unk_token="[UNK]",
            )
        )
        self.tok.pre_tokenizer = pre_tokenizers.Whitespace()
        self.tok.save(str(self.root / "data/tokenizer.json"))
        self.tok_hash = hashlib.sha256(self.tok.to_str().encode()).hexdigest()
        self.cfg = dict(
            tamanho_vocabulario=8,
            tamanho_contexto=4,
            dimensao=8,
            qtd_cabecas=2,
            qtd_blocos=2,
            dropout=0.1,
            usar_sdpa=True,
        )

    def fixture(self, label):
        path = self.root / MODELS[label]
        path.parent.mkdir(parents=True, exist_ok=True)
        if label.startswith("moe-"):
            moe = dict(
                dimensao_interna=7 if label == "moe-ativos" else 3,
                qtd_especialistas=4,
                top_k=2,
            )
            model = GptMoE(self.cfg, **moe)
            spec = dict(
                configuracao_base=self.cfg,
                configuracao_moe=moe,
                assinatura_tokenizador=self.tok_hash,
                assinatura_validacao=sha256(self.data),
                tamanho_lote=2,
            )
            ckpt = dict(especificacao=spec, modelo=model.state_dict())
        elif label in ("vanilla", "rmsnorm-swiglu"):
            cfg = dict(self.cfg)
            if label == "vanilla":
                model = GptPequeno(**cfg)
            else:
                cfg.update(
                    tipo_modelo="rmsnorm_swiglu", dimensao_interna=11, epsilon_rms=1e-5
                )
                model = GptRmsNormSwiGLU(**cfg)
            ckpt = dict(
                configuracao=cfg,
                estado_modelo=model.state_dict(),
                assinatura_tokenizador=self.tok_hash,
                execucao=dict(assinatura_validacao=sha256(self.data), tamanho_lote=2),
            )
        else:
            kind = label if label in ("mla", "mtp") else "denso"
            cfg = dict(self.cfg, tipo_modelo=kind, dimensao_latente=2)
            model = GptOpcional(**cfg)
            spec = dict(
                configuracao=cfg,
                experimento=label.replace("-", "_"),
                lote=2,
                tokenizador_sha256=self.tok_hash,
                dados={"assinatura_validacao": sha256(self.data)},
            )
            ckpt = dict(
                especificacao=spec,
                modelo=model.state_dict(),
                tokenizador_json=self.tok.to_str(),
            )
        torch.save(ckpt, path)
        summary = {
            "sha256_checkpoints": {path.name: sha256(path)},
            "parametros_totais": sum(p.numel() for p in model.parameters()),
        }
        if "especificacao" in ckpt:
            summary["especificacao"] = ckpt["especificacao"]
        else:
            summary["configuracao"] = ckpt["configuracao"]
        (path.parent / "resumo.json").write_text(json.dumps(summary))
        return path, ckpt, model

    def test_eight_models_through_cli(self):
        for label in MODELS:
            self.fixture(label)
        output = self.root / "out"
        status = main(
            [
                "--all",
                "--root",
                str(self.root),
                "--device",
                "cpu",
                "--progress",
                "0",
                "--output-dir",
                str(output),
            ]
        )
        self.assertEqual(status, 0)
        report = json.loads((output / "resultados.json").read_text())
        self.assertEqual(len(report["resultados"]), 8)
        self.assertEqual(report["erros"], [])
        for result in report["resultados"]:
            self.assertEqual(
                result["tokens_avaliados"],
                len(self.tok.encode(self.data.read_bytes().decode()).ids) - 1,
            )
            self.assertAlmostEqual(
                result["bpb"],
                result["nll_nats"] / (len(self.data.read_bytes()) * math.log(2)),
            )
        self.assertTrue((output / "resultados.csv").is_file())

    def test_state_dict_roundtrip_and_causal_forward(self):
        for label in MODELS:
            with self.subTest(label=label):
                _, ckpt, model = self.fixture(label)
                restored, _, _ = build_model(ckpt)
                model.eval()
                restored.eval()
                x = torch.tensor([[1, 2, 3, 4]])

                def logits(m, x):
                    o = m(x)
                    return o[0] if isinstance(o, tuple) else o

                with torch.no_grad():
                    torch.testing.assert_close(
                        logits(model, x), logits(restored, x), rtol=0, atol=0
                    )
                    changed = x.clone()
                    changed[:, -1] = 7
                    torch.testing.assert_close(
                        logits(restored, x)[:, :-1], logits(restored, changed)[:, :-1]
                    )

    def test_tail_has_each_target_once(self):
        for n in (2, 4, 5, 6, 9, 12):
            ids = torch.arange(n)
            ds = DatasetTokens(ids, 4, 4, incluir_cauda=True)
            targets = torch.cat([y[y != -100] for _, y in ds])
            torch.testing.assert_close(targets, ids[1:])

    def test_uniform_logits_known_metrics(self):
        model = GptPequeno(**self.cfg)
        for p in model.parameters():
            p.data.zero_()
        result = evaluate_model(
            model,
            torch.tensor([1, 2, 3, 4, 5, 6]),
            4,
            2,
            torch.device("cpu"),
            "fp32",
            "math",
            progress=0,
        )
        self.assertEqual(result["tokens_avaliados"], 5)
        self.assertAlmostEqual(result["loss"], math.log(8), places=6)
        self.assertAlmostEqual(result["perplexidade"], 8, places=5)

    def test_bad_checkpoint_hash_rejected_before_load(self):
        path, _, _ = self.fixture("vanilla")
        with patch("llm_eval.evaluator.torch.load") as load:
            with self.assertRaises(ValueError):
                load_checkpoint(path, expected_hash="0" * 64)
            load.assert_not_called()

    def test_wrong_tokenizer_rejected(self):
        _, ckpt, _ = self.fixture("vanilla")
        ckpt["assinatura_tokenizador"] = "0" * 64
        with self.assertRaises(ValueError):
            load_tokenizer(ckpt, self.root)

    def test_wrong_validation_text_rejected(self):
        self.fixture("vanilla")
        self.data.write_text("Outro texto")
        self.assertEqual(
            main(["--model", "vanilla", "--root", str(self.root), "--progress", "0"]), 1
        )

    def test_summary_configuration_mismatch(self):
        path, _, _ = self.fixture("vanilla")
        summary = json.loads((path.parent / "resumo.json").read_text())
        summary["configuracao"]["dimensao"] = 16
        (path.parent / "resumo.json").write_text(json.dumps(summary))
        with self.assertRaises(ValueError):
            load_checkpoint(path)

    def test_test_split_and_reference_check(self):
        path, _, _ = self.fixture("vanilla")
        (self.root / "data/test.txt").write_text("A ação continua.", encoding="utf-8")
        out = self.root / "ref"
        self.assertEqual(
            main(
                [
                    "--checkpoint",
                    str(path),
                    "--root",
                    str(self.root),
                    "--progress",
                    "0",
                    "--output-dir",
                    str(out),
                ]
            ),
            0,
        )
        metric = json.loads((out / "resultados.json").read_text())["resultados"][0]
        summary = json.loads((path.parent / "resumo.json").read_text())
        summary["validacao_melhor"] = {
            k: metric[k] for k in ("loss", "perplexidade", "bpb")
        }
        (path.parent / "resumo.json").write_text(json.dumps(summary))
        self.assertEqual(
            main(
                [
                    "--model",
                    "vanilla",
                    "--root",
                    str(self.root),
                    "--check-reference",
                    "--progress",
                    "0",
                ]
            ),
            0,
        )
        self.assertEqual(
            main(
                [
                    "--model",
                    "vanilla",
                    "--root",
                    str(self.root),
                    "--split",
                    "test",
                    "--progress",
                    "0",
                ]
            ),
            0,
        )

    def test_document_tokenization_matches_whole_with_crlf(self):
        tok = Tokenizer(models.BPE(unk_token="[UNK]"))
        tok.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False)
        tok.decoder = decoders.ByteLevel()
        texts = ["ação\r\n<|endoftext|>Olá, mundo!<|endoftext|>fim"]
        tok.train_from_iterator(
            texts,
            trainers.BpeTrainer(
                vocab_size=300,
                special_tokens=["[UNK]", "<|endoftext|>"],
                initial_alphabet=pre_tokenizers.ByteLevel.alphabet(),
            ),
        )
        self.data.write_bytes(texts[0].encode())
        a, _ = tokenize_text(self.data, tok, "full")
        b, mode = tokenize_text(self.data, tok, "documents")
        torch.testing.assert_close(a, b)
        self.assertEqual(mode, "documents")
        self.assertEqual("".join(document_chunks(self.data)), texts[0])

    def test_reference_divergence_returns_error_and_saves_metrics(self):
        path, _, _ = self.fixture("vanilla")
        summary = json.loads((path.parent / "resumo.json").read_text())
        summary["validacao_melhor"] = {"loss": 0.0, "perplexidade": 1.0, "bpb": 0.0}
        (path.parent / "resumo.json").write_text(json.dumps(summary))
        out = self.root / "bad-ref"
        self.assertEqual(
            main(
                [
                    "--model",
                    "vanilla",
                    "--root",
                    str(self.root),
                    "--check-reference",
                    "--progress",
                    "0",
                    "--output-dir",
                    str(out),
                ]
            ),
            1,
        )
        report = json.loads((out / "resultados.json").read_text())
        self.assertEqual(len(report["resultados"]), 1)
        self.assertFalse(report["resultados"][0]["confere_referencia"])
        self.assertEqual(len(report["erros"]), 1)

    def test_all_missing_models_are_reported_without_success(self):
        self.fixture("vanilla")
        out = self.root / "partial"
        self.assertEqual(
            main(
                [
                    "--all",
                    "--root",
                    str(self.root),
                    "--progress",
                    "0",
                    "--output-dir",
                    str(out),
                ]
            ),
            1,
        )
        report = json.loads((out / "resultados.json").read_text())
        self.assertEqual(len(report["resultados"]), 1)
        self.assertEqual(len(report["erros"]), 7)

    def test_precision_backend_and_argument_restrictions(self):
        self.assertEqual(
            execution_options(torch.device("cpu"), "auto", "auto"), ("fp32", "math")
        )
        with self.assertRaises(ValueError):
            execution_options(torch.device("cpu"), "fp16", "auto")
        with self.assertRaises(SystemExit):
            main(["--all", "--tokenizer", "x.json"])
        with self.assertRaises(SystemExit):
            main(["--all", "--split", "test", "--check-reference"])

    def test_no_overwrite_results(self):
        folder = self.root / "already"
        folder.mkdir()
        (folder / "keep.txt").write_text("original")
        with self.assertRaises(SystemExit):
            main(["--all", "--output-dir", str(folder)])
        self.assertEqual((folder / "keep.txt").read_text(), "original")


if __name__ == "__main__":
    unittest.main()

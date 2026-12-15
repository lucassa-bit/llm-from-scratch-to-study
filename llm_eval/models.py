"""Arquiteturas extraídas das definições dos notebooks congelados.

Não importa nem executa células dos notebooks.
"""

import torch

class AtencaoMultiplasCabecasVetorizada(torch.nn.Module):
    def __init__(
        self,
        dimensao_entrada,
        dimensao_saida=0,
        qtd_cabecas=1,
        usar_sdpa=True,
        dropout=0.0,
    ):
        super().__init__()

        self.dimensao_entrada = dimensao_entrada
        self.usar_sdpa = usar_sdpa
        self.dropout_atencao = torch.nn.Dropout(dropout)
        self.dimensao_saida = (
            dimensao_entrada if dimensao_saida <= 0 else dimensao_saida
        )

        if qtd_cabecas <= 0:
            raise ValueError("A quantidade de cabeças precisa ser maior que zero.")

        if self.dimensao_saida % qtd_cabecas != 0:
            raise ValueError(
                "A dimensão de saída precisa ser divisível pela quantidade de cabeças."
            )

        self.qtd_cabecas = qtd_cabecas
        self.dimensao_por_cabeca = self.dimensao_saida // self.qtd_cabecas

        self.camada_linear_query = torch.nn.Linear(
            self.dimensao_entrada, self.dimensao_saida, bias=False
        )
        self.camada_linear_key = torch.nn.Linear(
            self.dimensao_entrada, self.dimensao_saida, bias=False
        )
        self.camada_linear_value = torch.nn.Linear(
            self.dimensao_entrada, self.dimensao_saida, bias=False
        )
        self.saida_linear = torch.nn.Linear(
            self.dimensao_saida, self.dimensao_saida, bias=True
        )

    def forward(self, x):
        exemplos = x.shape[0]
        tokens = x.shape[1]

        queries = self.ajustando_cabecas(self.camada_linear_query(x), exemplos, tokens)
        keys = self.ajustando_cabecas(self.camada_linear_key(x), exemplos, tokens)
        values = self.ajustando_cabecas(self.camada_linear_value(x), exemplos, tokens)

        if self.usar_sdpa:
            contextos = torch.nn.functional.scaled_dot_product_attention(
                queries,
                keys,
                values,
                is_causal=True,
                dropout_p=self.dropout_atencao.p if self.training else 0.0,
            )
        else:
            _, contextos = self.atencao_causal(queries, keys, values)

        contextos = contextos.transpose(1, 2).reshape(
            [exemplos, tokens, self.dimensao_saida]
        )

        return self.saida_linear(contextos)

    def ajustando_cabecas(self, atencao, exemplos, tokens):
        atencao_reshaped = atencao.reshape(
            [exemplos, tokens, self.qtd_cabecas, self.dimensao_por_cabeca]
        )
        atencao_reshaped_transposed = atencao_reshaped.transpose(1, 2)
        return atencao_reshaped_transposed

    def calcular_pontuacoes(self, queries, keys):
        dimensao = keys.shape[-1] ** 0.5
        transposed_keys = keys.transpose(-2, -1)
        return (queries @ transposed_keys) / dimensao

    def aplicar_mascara_causal(self, pontuacoes):
        mascara_causal = (
            torch.ones(
                pontuacoes.shape[-2], pontuacoes.shape[-1], device=pontuacoes.device
            )
            .triu(diagonal=1)
            .bool()
        )
        return pontuacoes.masked_fill(mascara_causal, float("-inf"))

    def calcular_pesos(self, pontuacoes_mascaradas):
        return torch.softmax(pontuacoes_mascaradas, dim=-1)

    def combinar_values(self, pesos, values):
        return pesos @ values

    def atencao_causal(self, queries, keys, values):
        tensor_pe = self.calcular_pontuacoes(queries, keys)
        pontuacoes_mascaradas = self.aplicar_mascara_causal(tensor_pe)
        pesos = self.calcular_pesos(pontuacoes_mascaradas)
        contextos = self.combinar_values(self.dropout_atencao(pesos), values)
        return pesos, contextos

class LayerNorm(torch.nn.Module):
    def __init__(self, qtd_componentes):
        super().__init__()
        self.qtd_componentes = qtd_componentes
        self.epsilon = 1e-5
        self.vetor_escala = torch.nn.Parameter(torch.ones(qtd_componentes))
        self.vetor_deslocamento = torch.nn.Parameter(torch.zeros(qtd_componentes))

    def forward(self, x):
        normalizado = self.normalizacao(x)
        resultado = self.vetor_escala * normalizado + self.vetor_deslocamento
        return resultado

    def normalizacao(self, vetor, eixo=-1):
        media = vetor.mean(dim=eixo, keepdim=True)
        var = vetor.var(unbiased=False, dim=eixo, keepdim=True)
        normalizacao = (vetor - media) / (var + self.epsilon) ** 0.5
        return normalizacao

class MLP(torch.nn.Module):
    def __init__(self, dimensao):
        super().__init__()
        self.dimensao = dimensao
        self.expansao = torch.nn.Linear(dimensao, 4 * dimensao)
        self.ativacao = torch.nn.GELU(approximate="tanh")
        self.projecao_saida = torch.nn.Linear(4 * dimensao, dimensao)

    def forward(self, x):
        expansao_vetor = self.expansao(x)
        ativacao_vetor = self.ativacao(expansao_vetor)
        projecao_saida_vetor = self.projecao_saida(ativacao_vetor)
        return projecao_saida_vetor

class BlocoTransformer(torch.nn.Module):
    def __init__(self, dimensao, qtd_cabecas, usar_sdpa=True, dropout=0.1):
        super().__init__()
        self.norm_atencao = LayerNorm(dimensao)
        self.atencao = AtencaoMultiplasCabecasVetorizada(
            dimensao, dimensao, qtd_cabecas, usar_sdpa=usar_sdpa, dropout=dropout
        )
        self.norm_mlp = LayerNorm(dimensao)
        self.mlp = MLP(dimensao)
        self.dropout_residual = torch.nn.Dropout(dropout)

    def forward(self, x):
        entrada = self.norm_atencao(x)
        entrada_normalizada = self.atencao(entrada)
        residual_atencao = x + self.dropout_residual(entrada_normalizada)
        residual_normalizada = self.norm_mlp(residual_atencao)
        saida_mlp = self.mlp(residual_normalizada)
        saida_bloco = residual_atencao + self.dropout_residual(saida_mlp)
        return saida_bloco

class GptPequeno(torch.nn.Module):
    def __init__(
        self,
        tamanho_vocabulario,
        tamanho_contexto,
        dimensao,
        qtd_cabecas,
        qtd_blocos=1,
        dropout=0.1,
        usar_sdpa=True,
    ):
        super().__init__()
        inteiros = (
            tamanho_vocabulario,
            tamanho_contexto,
            dimensao,
            qtd_cabecas,
            qtd_blocos,
        )
        if any(
            isinstance(v, bool) or not isinstance(v, int) or v <= 0 for v in inteiros
        ):
            raise ValueError(
                "Vocabulário, contexto, dimensão, cabeças e blocos devem ser inteiros positivos."
            )
        if dimensao % qtd_cabecas or not 0 <= dropout < 1:
            raise ValueError(
                "Dimensão deve ser divisível pelas cabeças; dropout deve estar em [0, 1)."
            )
        self.configuracao = dict(
            tamanho_vocabulario=tamanho_vocabulario,
            tamanho_contexto=tamanho_contexto,
            dimensao=dimensao,
            qtd_cabecas=qtd_cabecas,
            qtd_blocos=qtd_blocos,
            dropout=dropout,
            usar_sdpa=usar_sdpa,
        )
        self.embedding_tokens = torch.nn.Embedding(tamanho_vocabulario, dimensao)
        self.embedding_posicoes = torch.nn.Embedding(tamanho_contexto, dimensao)
        self.dropout_embedding = torch.nn.Dropout(dropout)
        # Um bloco mantém os nomes do checkpoint antigo; vários usam Sequential.
        blocos = [
            BlocoTransformer(dimensao, qtd_cabecas, usar_sdpa, dropout)
            for _ in range(qtd_blocos)
        ]
        self.transformer = (
            blocos[0] if qtd_blocos == 1 else torch.nn.Sequential(*blocos)
        )
        self.layer_norm = LayerNorm(dimensao)
        self.projecao_logits = torch.nn.Linear(
            dimensao, tamanho_vocabulario, bias=False
        )
        # Inicialização padrão dos construtores, alinhada ao GPTModel do livro.

    @staticmethod
    def inicializar_pesos(modulo):
        if isinstance(modulo, (torch.nn.Linear, torch.nn.Embedding)):
            torch.nn.init.normal_(modulo.weight, mean=0.0, std=0.02)
            if isinstance(modulo, torch.nn.Linear) and modulo.bias is not None:
                torch.nn.init.zeros_(modulo.bias)

    def forward(self, x):
        if x.ndim != 2 or not 0 < x.shape[1] <= self.embedding_posicoes.num_embeddings:
            raise ValueError(
                "Entrada deve ter formato [lote, tokens], com 1 <= tokens <= tamanho_contexto."
            )
        embeddings_tokens = self.embedding_tokens(x)
        indices_posicoes = torch.arange(x.shape[1], device=x.device)
        embeddings_posicoes = self.embedding_posicoes(indices_posicoes)
        entrada_transformer = self.dropout_embedding(
            embeddings_tokens + embeddings_posicoes
        )
        saida_transformer = self.transformer(entrada_transformer)
        saida_normalizada = self.layer_norm(saida_transformer)
        return self.projecao_logits(saida_normalizada)

class DatasetTokens(torch.utils.data.Dataset):
    def __init__(self, ids, tamanho_contexto, passo, incluir_cauda=False):
        super().__init__()
        if tamanho_contexto <= 0 or passo <= 0:
            raise ValueError("Contexto e passo devem ser positivos.")
        self.ids = torch.as_tensor(ids, dtype=torch.long)
        self.tamanho_contexto = tamanho_contexto
        self.passo = passo
        self.incluir_cauda = incluir_cauda
        if self.ids.ndim != 1:
            raise ValueError("Os IDs devem ser unidimensionais.")

    def __len__(self):
        limite = len(self.ids) - (1 if self.incluir_cauda else self.tamanho_contexto)
        return len(range(0, max(0, limite), self.passo))

    def __getitem__(self, index):
        if not 0 <= index < len(self):
            raise IndexError(index)
        posicao_inicial = index * self.passo
        fim = min(posicao_inicial + self.tamanho_contexto, len(self.ids) - 1)
        entrada = self.ids[posicao_inicial:fim]
        alvo = self.ids[posicao_inicial + 1:fim + 1]
        if len(entrada) < self.tamanho_contexto:
            entrada = torch.nn.functional.pad(entrada, (0, self.tamanho_contexto - len(entrada)), value=0)
            alvo = torch.nn.functional.pad(alvo, (0, self.tamanho_contexto - len(alvo)), value=-100)
        return entrada, alvo

class Especialista(torch.nn.Module):
    def __init__(self, dimensao, dimensao_interna):
        super().__init__()
        self.camadas = torch.nn.Sequential(
            torch.nn.Linear(dimensao, dimensao_interna),
            torch.nn.GELU(approximate="tanh"),
            torch.nn.Linear(dimensao_interna, dimensao),
        )

    def forward(self, x):
        return self.camadas(x)

class CamadaMoE(torch.nn.Module):
    def __init__(
        self,
        dimensao,
        dimensao_interna,
        qtd_especialistas=8,
        top_k=2,
    ):
        super().__init__()

        if not 1 <= top_k <= qtd_especialistas:
            raise ValueError("top_k deve estar entre 1 e qtd_especialistas.")

        self.dimensao = dimensao
        self.qtd_especialistas = qtd_especialistas
        self.top_k = top_k

        self.roteador = torch.nn.Linear(
            dimensao, qtd_especialistas, bias=False
        )
        self.especialistas = torch.nn.ModuleList([
            Especialista(dimensao, dimensao_interna)
            for _ in range(qtd_especialistas)
        ])

    def forward(self, x):
        # Entrada: [lote, contexto, dimensão].
        formato_original = x.shape
        tokens = x.reshape(-1, self.dimensao)

        # Mantém o cálculo das probabilidades do roteador em FP32.
        with torch.autocast(device_type=x.device.type, enabled=False):
            logits_roteador = self.roteador(tokens.float())
            probabilidades = torch.softmax(logits_roteador, dim=-1)

        pesos, indices = probabilidades.topk(self.top_k, dim=-1)
        pesos = pesos / pesos.sum(dim=-1, keepdim=True)

        saida = torch.zeros_like(tokens)

        # Cada especialista recebe somente os tokens encaminhados a ele.
        for numero, especialista in enumerate(self.especialistas):
            posicoes_tokens, posicoes_topk = torch.where(indices == numero)

            entradas = tokens.index_select(0, posicoes_tokens)
            respostas = especialista(entradas)

            pesos_selecionados = pesos[
                posicoes_tokens, posicoes_topk
            ].unsqueeze(-1)

            contribuicoes = respostas * pesos_selecionados.to(
                respostas.dtype
            )
            saida = saida.index_add(
                0, posicoes_tokens, contribuicoes.to(saida.dtype)
            )

        contagens = torch.nn.functional.one_hot(
            indices,
            num_classes=self.qtd_especialistas,
        ).sum(dim=(0, 1))

        # Adaptação do balanceamento Switch para top-k:
        # fração dos encaminhamentos, normalizada por tokens × k.
        fracao_encaminhamentos = contagens.float() / (
            tokens.shape[0] * self.top_k
        )
        probabilidade_media = probabilidades.mean(dim=0)

        loss_balanceamento = self.qtd_especialistas * (
            fracao_encaminhamentos * probabilidade_media
        ).sum()

        return (
            saida.reshape(formato_original),
            loss_balanceamento,
            contagens,
        )

class GptMoE(GptPequeno):
    def __init__(
        self,
        configuracao_base,
        dimensao_interna,
        qtd_especialistas=8,
        top_k=2,
    ):
        super().__init__(**configuracao_base)

        self.configuracao_moe = {
            "dimensao_interna": dimensao_interna,
            "qtd_especialistas": qtd_especialistas,
            "top_k": top_k,
        }

        # Reutiliza os blocos existentes e substitui apenas seus MLPs.
        blocos = (
            list(self.transformer)
            if isinstance(self.transformer, torch.nn.Sequential)
            else [self.transformer]
        )

        for bloco in blocos:
            bloco.mlp = CamadaMoE(
                dimensao=configuracao_base["dimensao"],
                dimensao_interna=dimensao_interna,
                qtd_especialistas=qtd_especialistas,
                top_k=top_k,
            )

    def forward(self, x):
        if x.ndim != 2 or not 0 < x.shape[1] <= (
            self.embedding_posicoes.num_embeddings
        ):
            raise ValueError("Entrada ou tamanho de contexto inválido.")

        posicoes = torch.arange(x.shape[1], device=x.device)

        estados = self.dropout_embedding(
            self.embedding_tokens(x)
            + self.embedding_posicoes(posicoes)
        )

        blocos = (
            self.transformer
            if isinstance(self.transformer, torch.nn.Sequential)
            else [self.transformer]
        )

        losses_auxiliares = []
        contagens_por_bloco = []

        for bloco in blocos:
            atencao = bloco.atencao(bloco.norm_atencao(estados))
            estados = estados + bloco.dropout_residual(atencao)

            resposta_moe, loss_auxiliar, contagens = bloco.mlp(
                bloco.norm_mlp(estados)
            )
            estados = estados + bloco.dropout_residual(resposta_moe)

            losses_auxiliares.append(loss_auxiliar)
            contagens_por_bloco.append(contagens)

        logits = self.projecao_logits(self.layer_norm(estados))

        # Convenção: média da loss auxiliar dos quatro blocos.
        loss_balanceamento = torch.stack(losses_auxiliares).mean()
        utilizacao = torch.stack(contagens_por_bloco)

        return logits, loss_balanceamento, utilizacao

class RMSNorm(torch.nn.Module):
    def __init__(self, dimensao, epsilon=1e-5):
        super().__init__()
        self.epsilon = epsilon
        self.vetor_escala = torch.nn.Parameter(torch.ones(dimensao))

    def forward(self, x):
        # Acumulação FP32: evita overflow no quadrado durante o AMP.
        valores = x.float()
        inverso_rms = torch.rsqrt(valores.square().mean(dim=-1, keepdim=True) + self.epsilon)
        return (valores * inverso_rms * self.vetor_escala.float()).to(x.dtype)

class MLPSwiGLU(torch.nn.Module):
    def __init__(self, dimensao, dimensao_interna):
        super().__init__()
        # Preservamos biases nas projeções, como no MLP vanilla.
        self.expansao = torch.nn.Linear(dimensao, dimensao_interna)
        self.porta = torch.nn.Linear(dimensao, dimensao_interna)
        self.projecao_saida = torch.nn.Linear(dimensao_interna, dimensao)

    def forward(self, x):
        valores = self.expansao(x)
        controle = torch.nn.functional.silu(self.porta(x))
        return self.projecao_saida(valores * controle)

class GptRmsNormSwiGLU(GptPequeno):
    def __init__(self, tamanho_vocabulario, tamanho_contexto, dimensao, qtd_cabecas,
                 qtd_blocos=4, dropout=0.1, usar_sdpa=True, dimensao_interna=683,
                 epsilon_rms=1e-5, tipo_modelo='rmsnorm_swiglu'):
        if tipo_modelo != 'rmsnorm_swiglu' or dimensao_interna <= 0:
            raise ValueError('Configuração de RMSNorm/SwiGLU inválida.')
        super().__init__(tamanho_vocabulario, tamanho_contexto, dimensao, qtd_cabecas,
                         qtd_blocos=qtd_blocos, dropout=dropout, usar_sdpa=usar_sdpa)
        blocos = list(self.transformer) if isinstance(self.transformer, torch.nn.Sequential) else [self.transformer]
        for bloco in blocos:
            bloco.norm_atencao = RMSNorm(dimensao, epsilon_rms)
            bloco.norm_mlp = RMSNorm(dimensao, epsilon_rms)
            bloco.mlp = MLPSwiGLU(dimensao, dimensao_interna)
        self.layer_norm = RMSNorm(dimensao, epsilon_rms)
        self.configuracao.update(dimensao_interna=dimensao_interna,
                                epsilon_rms=epsilon_rms, tipo_modelo=tipo_modelo)

class AtencaoLatente(torch.nn.Module):
    """Compressão KV conjunta; adaptação sem RoPE para o GPT com posições aprendidas."""
    def __init__(self, dimensao, cabecas, latente, dropout=0.1):
        super().__init__()
        if dimensao % cabecas or not 0 < latente <= dimensao:
            raise ValueError('Dimensão latente/cabeças inválida.')
        self.qtd_cabecas = cabecas
        self.dimensao_por_cabeca = dimensao // cabecas
        self.dimensao_saida = dimensao
        self.camada_linear_query = torch.nn.Linear(dimensao, dimensao, bias=False)
        self.comprimir_kv = torch.nn.Linear(dimensao, latente, bias=False)
        self.expandir_key = torch.nn.Linear(latente, dimensao, bias=False)
        self.expandir_value = torch.nn.Linear(latente, dimensao, bias=False)
        self.saida_linear = torch.nn.Linear(dimensao, dimensao, bias=True)
        self.dropout_atencao = torch.nn.Dropout(dropout)

    def cabecas(self, x):
        return x.reshape(x.shape[0], x.shape[1], self.qtd_cabecas,
                         self.dimensao_por_cabeca).transpose(1, 2)

    def forward(self, x):
        c = self.comprimir_kv(x)
        q = self.cabecas(self.camada_linear_query(x))
        k = self.cabecas(self.expandir_key(c))
        v = self.cabecas(self.expandir_value(c))
        y = torch.nn.functional.scaled_dot_product_attention(
            q, k, v, is_causal=True,
            dropout_p=self.dropout_atencao.p if self.training else 0.0)
        return self.saida_linear(y.transpose(1, 2).reshape(x.shape))

class GptOpcional(GptPequeno):
    def __init__(self, tamanho_vocabulario, tamanho_contexto, dimensao, qtd_cabecas,
                 qtd_blocos=4, dropout=0.1, usar_sdpa=True, tipo_modelo='mla',
                 dimensao_latente=64):
        if tipo_modelo not in ['mla', 'mtp', 'denso']:
            raise ValueError('Tipo de modelo desconhecido.')
        super().__init__(tamanho_vocabulario, tamanho_contexto, dimensao,
                         qtd_cabecas, qtd_blocos, dropout, usar_sdpa)
        self.tipo_modelo = tipo_modelo
        if tipo_modelo == 'mla':
            for bloco in self.transformer if isinstance(self.transformer, torch.nn.Sequential) else [self.transformer]:
                antiga = bloco.atencao
                nova = AtencaoLatente(dimensao, qtd_cabecas, dimensao_latente, dropout)
                # Projeções compartilhadas começam iguais às da construção vanilla.
                nova.camada_linear_query = antiga.camada_linear_query
                nova.saida_linear = antiga.saida_linear
                bloco.atencao = nova
        if tipo_modelo == 'mtp':
            self.cabecas_auxiliares = torch.nn.ModuleList([
                torch.nn.Linear(dimensao, tamanho_vocabulario, bias=False)
                for _ in range(2)])
        self.configuracao.update(tipo_modelo=tipo_modelo, dimensao_latente=dimensao_latente)

    def forward(self, x, retornar_auxiliares=False):
        if x.ndim != 2 or not 0 < x.shape[1] <= self.embedding_posicoes.num_embeddings:
            raise ValueError('Entrada/contexto inválido.')
        pos = torch.arange(x.shape[1], device=x.device)
        h = self.dropout_embedding(self.embedding_tokens(x) + self.embedding_posicoes(pos))
        h = self.layer_norm(self.transformer(h))
        logits = self.projecao_logits(h)
        if retornar_auxiliares:
            if self.tipo_modelo != 'mtp':
                raise ValueError('Cabeças auxiliares existem apenas em MTP.')
            return logits, self.cabecas_auxiliares[0](h), self.cabecas_auxiliares[1](h)
        return logits

"""Chave de acesso da NF-e / NFC-e: leitura e conferência.

A chave tem 44 dígitos e carrega, dentro dela, quase tudo que está impresso na
cara da nota: estado, mês de emissão, CNPJ do emitente, modelo, série e número.
O 44º dígito é um verificador calculado sobre os 43 anteriores.

Para que isso serve aqui
------------------------
Duas coisas, ambas no momento em que a nota entra no sistema:

1. **Pegar erro de digitação na hora.** Quem digita 44 dígitos erra. O dígito
   verificador acusa a troca de um dígito antes de a nota virar um registro
   errado no histórico -- e antes de qualquer tentativa de consulta externa.

2. **Identificar a nota.** A chave é única por documento, então é por ela que
   se descobre que uma nota já foi lançada, sem depender de comparar itens.

O módulo não fala HTTP e não acessa banco: devolve o que achou e o que está
errado, e quem chama decide o que fazer. Mesma divisão de ``matching.py``.

Limite conhecido: CNPJ alfanumérico
-----------------------------------
A Nota Técnica do CNPJ alfanumérico mantém as 44 posições, mas admite letras
nas 12 primeiras posições do CNPJ e muda o cálculo do verificador (os
caracteres passam por uma conversão antes da soma). Este módulo trata apenas
chaves inteiramente numéricas: uma chave com letra é recusada como
``not_numeric``, de propósito, em vez de ser calculada pela regra errada e
declarada inválida sem motivo. Quando aparecer uma chave dessas, é aqui que a
regra nova entra.

O dígito verificador foi conferido contra os casos de teste da ``nfelib`` e
contra a implementação do crate ``dfe``: pesos 2 a 9 cíclicos, da direita para
a esquerda, e resto 0 ou 1 gerando dígito 0.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Modelos de documento fiscal eletrônico que interessam.
MODEL_NFE = "55"
MODEL_NFCE = "65"
MODELS = {MODEL_NFE: "NF-e", MODEL_NFCE: "NFC-e"}

# Códigos de UF do IBGE, que são as duas primeiras posições da chave.
UF_BY_CODE = {
    "11": "RO", "12": "AC", "13": "AM", "14": "RR", "15": "PA", "16": "AP",
    "17": "TO", "21": "MA", "22": "PI", "23": "CE", "24": "RN", "25": "PB",
    "26": "PE", "27": "AL", "28": "SE", "29": "BA", "31": "MG", "32": "ES",
    "33": "RJ", "35": "SP", "41": "PR", "42": "SC", "43": "RS", "50": "MS",
    "51": "MT", "52": "GO", "53": "DF",
}

LENGTH = 44

# Problemas possíveis. São códigos estáveis para a interface traduzir; a
# mensagem em português fica em ``PROBLEM_MESSAGES`` logo abaixo.
EMPTY = "empty"
LENGTH_PROBLEM = "length"
NOT_NUMERIC = "not_numeric"
CHECK_DIGIT = "check_digit"
UNKNOWN_UF = "unknown_uf"
UNKNOWN_MODEL = "unknown_model"
BAD_MONTH = "bad_month"

PROBLEM_MESSAGES = {
    EMPTY: "Informe a chave de acesso.",
    LENGTH_PROBLEM: f"A chave de acesso tem {LENGTH} dígitos.",
    NOT_NUMERIC: "A chave de acesso só tem dígitos.",
    CHECK_DIGIT: "A chave de acesso não confere: algum dígito está trocado.",
    UNKNOWN_UF: "A chave não começa com um código de estado válido.",
    UNKNOWN_MODEL: "A chave não é de NF-e nem de NFC-e.",
    BAD_MONTH: "O mês de emissão na chave não existe.",
}

# Separadores que aparecem quando a chave é copiada do DANFE, que a imprime em
# grupos de quatro. Tirar espaço, ponto, traço e barra evita recusar uma chave
# certa só pela forma como foi colada.
_SEPARATORS = re.compile(r"[\s.\-/]+")


def check_digit_for(body: str) -> str:
    """Dígito verificador dos 43 primeiros dígitos, por módulo 11."""
    weight = 2
    total = 0
    for digit in reversed(body):
        total += int(digit) * weight
        weight = 2 if weight == 9 else weight + 1
    rest = total % 11
    return "0" if rest in (0, 1) else str(11 - rest)


@dataclass(frozen=True)
class AccessKey:
    """Os campos que a chave carrega, já separados."""

    digits: str
    uf_code: str
    year: int
    month: int
    cnpj: str
    model: str
    series: str
    number: str
    emission_type: str
    random_code: str
    check_digit: str

    @property
    def uf(self) -> str | None:
        return UF_BY_CODE.get(self.uf_code)

    @property
    def model_name(self) -> str | None:
        return MODELS.get(self.model)

    @property
    def is_nfce(self) -> bool:
        return self.model == MODEL_NFCE

    def formatted(self) -> str:
        """Em grupos de quatro, como o DANFE imprime."""
        return " ".join(self.digits[i : i + 4] for i in range(0, LENGTH, 4))

    def payload(self) -> dict:
        return {
            "digits": self.digits,
            "formatted": self.formatted(),
            "uf": self.uf,
            "year": self.year,
            "month": self.month,
            "cnpj": self.cnpj,
            "model": self.model,
            "model_name": self.model_name,
            "series": self.series,
            "number": self.number,
        }


@dataclass(frozen=True)
class KeyCheck:
    """O que a conferência achou.

    ``key`` vem preenchida sempre que a chave tinha 44 dígitos, mesmo que o
    verificador não feche: os campos ainda servem para mostrar à pessoa o que
    ela digitou ("isso aqui diz nota de SP, de março") e ajudam a achar o erro.
    Quem decide se aceita é quem chama, olhando ``valid``.
    """

    key: AccessKey | None
    problems: tuple[str, ...] = ()

    @property
    def valid(self) -> bool:
        return not self.problems

    def messages(self) -> tuple[str, ...]:
        return tuple(PROBLEM_MESSAGES[problem] for problem in self.problems)


def parse(raw: str | None) -> KeyCheck:
    """Lê uma chave de acesso e diz o que está errado nela.

    Aceita a chave com os separadores do DANFE. Devolve todos os problemas
    encontrados, não só o primeiro, para a tela poder explicar de uma vez.
    """
    text = _SEPARATORS.sub("", raw or "")
    if not text:
        return KeyCheck(None, (EMPTY,))
    if not text.isdigit():
        # Vem antes do tamanho: "44 caracteres, um deles letra" é um problema
        # de conteúdo, e dizer "tem que ter 44 dígitos" confundiria.
        return KeyCheck(None, (NOT_NUMERIC,))
    if len(text) != LENGTH:
        return KeyCheck(None, (LENGTH_PROBLEM,))

    key = AccessKey(
        digits=text,
        uf_code=text[0:2],
        # A chave guarda o ano com dois dígitos. O modelo eletrônico começou em
        # 2006, então não há ambiguidade de século a resolver por enquanto.
        year=2000 + int(text[2:4]),
        month=int(text[4:6]),
        cnpj=text[6:20],
        model=text[20:22],
        series=text[22:25],
        number=text[25:34],
        emission_type=text[34:35],
        random_code=text[35:43],
        check_digit=text[43:44],
    )

    problems: list[str] = []
    if key.check_digit != check_digit_for(text[:43]):
        problems.append(CHECK_DIGIT)
    if key.uf is None:
        problems.append(UNKNOWN_UF)
    if key.model not in MODELS:
        problems.append(UNKNOWN_MODEL)
    if not 1 <= key.month <= 12:
        problems.append(BAD_MONTH)

    return KeyCheck(key, tuple(problems))

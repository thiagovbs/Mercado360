"""Associação de linha fiscal a item genérico.

O problema: a nota diz ``ARROZ TIO JOAO TP1 5KG`` e a lista diz ``Arroz``. Este
módulo decide se os dois são a mesma coisa, e com que segurança.

A REGRA CENTRAL, e o motivo dela
--------------------------------
Semelhança de texto **nunca** associa sozinha. Ela sugere; quem confirma é a
pessoa. Só evidência aprendida -- GTIN, código da loja, ou uma descrição que já
foi confirmada antes -- associa automaticamente.

O motivo é concreto. ``LEITE CONDENSADO`` e ``Leite`` são textualmente quase
idênticos: um contém o outro inteiro. Qualquer medida de similaridade por
tokens dá nota altíssima para esse par, e associar automaticamente colocaria
leite condensado na conta do leite para sempre, em silêncio. Distinguir
``CONDENSADO`` (muda o produto) de ``TIO JOAO`` (é só a marca) exige saber
quais palavras são marca -- conhecimento que o sistema não tem no primeiro uso
e que só o histórico da própria família constrói.

Então o sistema começa perguntando e vai ficando quieto: cada confirmação vira
um alias, e o que foi perguntado uma vez não se pergunta de novo.

Os limiares abaixo são chutes informados. O documento pede calibração com notas
reais, e nenhuma nota real passou por aqui ainda.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Iterable, Sequence

from rapidfuzz import fuzz

# --------------------------------------------------------------------------
# Limiares. NAO CALIBRADOS -- ver docstring do módulo.
# --------------------------------------------------------------------------

# Semelhança contra um alias já confirmado. Alto porque aqui a comparação é
# entre duas descrições fiscais completas, de formato parecido: "ARROZ TIO JOAO
# TP1 5KG" contra "ARROZ TIO JOAO TP1 2KG" é a mesma compra em outra embalagem.
ALIAS_AUTO = 90

# Distância mínima para o segundo colocado. Dois aliases empatados significam
# que a descrição serve para ambos, e aí a máquina não tem o que decidir.
ALIAS_MARGIN = 6

# Piso para virar sugestão. Abaixo disso não se oferece nada: sugestão ruim
# custa mais caro que nenhuma, porque a pessoa passa a conferir todas.
SUGGEST = 70

MAX_SUGGESTIONS = 3

HIGH = "high"
AMBIGUOUS = "ambiguous"
NONE = "none"

# --------------------------------------------------------------------------
# Unidades
# --------------------------------------------------------------------------

UNIT_ALIASES = {
    "KG": "kg", "KGS": "kg", "QUILO": "kg",
    "G": "g", "GR": "g", "GRS": "g", "GRAMAS": "g",
    "L": "l", "LITRO": "l", "LITROS": "l",
    "ML": "ml",
    "UN": "un", "UND": "un", "UNID": "un", "UNIDADE": "un",
    "DZ": "dz", "DUZIA": "dz",
    "PCT": "pct", "PACOTE": "pct",
    "CX": "cx", "CAIXA": "cx",
    "FD": "fd", "FARDO": "fd",
}

# Conversões confiáveis, para comparar preço depois. O documento é explícito:
# normalizar só quando a conversão for confiável, e manter desconhecido como
# desconhecido. Por isso "pct", "cx", "dz", "fd" e "un" não convertem.
TO_BASE = {
    "kg": (Decimal(1), "kg"),
    "g": (Decimal(1) / Decimal(1000), "kg"),
    "l": (Decimal(1), "l"),
    "ml": (Decimal(1) / Decimal(1000), "l"),
}

_UNIT_PATTERN = "|".join(sorted(UNIT_ALIASES, key=len, reverse=True))
_MEASURE_RE = re.compile(
    r"(?<![A-Z0-9])(\d+(?:[.,]\d+)?)\s*(" + _UNIT_PATTERN + r")(?![A-Z])"
)

# --------------------------------------------------------------------------
# Abreviações
# --------------------------------------------------------------------------
#
# Só entram as que têm UMA leitura possível num supermercado. As ambíguas
# ficam de fora de propósito: expandir errado é pior que não expandir, porque
# o texto original some e o erro vira permanente.
#
#   LT    litro ou lata
#   SAB   sabão ou sabonete
#   COND  condensado ou condicionador  (LEITE COND x COND CAPILAR)
#   MAC   macarrão ou maçã
#   PO    pó, mas também pedaço de outros nomes
#
ABBREVIATIONS = {
    "ABSOR": "absorvente",
    "ACHOC": "achocolatado",
    "ACUC": "acucar",
    "ALC": "alcool",
    "AMAC": "amaciante",
    "AMEND": "amendoim",
    "BISC": "biscoito",
    "CERV": "cerveja",
    "CHOC": "chocolate",
    "CREM": "creme",
    "DESN": "desnatado",
    "DESOD": "desodorante",
    "DET": "detergente",
    "FAR": "farinha",
    "FARIN": "farinha",
    "FEIJ": "feijao",
    "HIG": "higienico",
    "INT": "integral",
    "IOG": "iogurte",
    "IOGU": "iogurte",
    "LING": "linguica",
    "LIQ": "liquido",
    "MANT": "manteiga",
    "MARG": "margarina",
    "MOLH": "molho",
    "MUSS": "mussarela",
    "NEUTR": "neutro",
    "PAP": "papel",
    "PRES": "presunto",
    "REFRI": "refrigerante",
    "REFRIG": "refrigerante",
    "REQ": "requeijao",
    "SALS": "salsicha",
    "SAN": "sanitaria",
    "SUC": "suco",
    "TEMP": "tempero",
    "TOM": "tomate",
}


def strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


@dataclass(frozen=True)
class Measure:
    quantity: Decimal
    unit: str

    def to_base(self) -> tuple[Decimal, str] | None:
        """Quantidade em kg ou l, ou ``None`` se não houver conversão confiável."""
        factor = TO_BASE.get(self.unit)
        if factor is None:
            return None
        return (self.quantity * factor[0], factor[1])


@dataclass(frozen=True)
class Normalized:
    text: str
    tokens: tuple[str, ...]
    measure: Measure | None

    @property
    def head(self) -> str:
        return self.tokens[0] if self.tokens else ""


def normalize(description: str) -> Normalized:
    """Reduz uma descrição fiscal à forma usada nas comparações.

    A medida é EXTRAÍDA, não descartada: ela não deve pesar na semelhança
    (``5KG`` contra ``2KG`` é o mesmo produto), mas serve para comparar preço
    por quilo depois.
    """
    raw = strip_accents(description or "").upper()

    measure: Measure | None = None
    found = _MEASURE_RE.search(raw)
    if found:
        quantity: Decimal | None
        try:
            quantity = Decimal(found.group(1).replace(",", "."))
        except InvalidOperation:
            quantity = None
        unit = UNIT_ALIASES.get(found.group(2))
        if quantity is not None and unit:
            measure = Measure(quantity, unit)

    # Fora a medida, some tudo que não for letra ou número.
    without_measure = _MEASURE_RE.sub(" ", raw)
    cleaned = re.sub(r"[^A-Z0-9]+", " ", without_measure)

    tokens: list[str] = []
    for token in cleaned.split():
        # Unidade solta, sem número antes, não descreve o produto.
        if token in UNIT_ALIASES:
            continue
        tokens.append(ABBREVIATIONS.get(token, token).lower())

    return Normalized(" ".join(tokens), tuple(tokens), measure)


# --------------------------------------------------------------------------
# Entradas e saída
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class FiscalLine:
    """Uma linha da nota, como ela veio."""

    description: str
    gtin: str | None = None
    store_cnpj: str | None = None
    internal_code: str | None = None


@dataclass(frozen=True)
class Alias:
    """Associação já confirmada pela família."""

    generic_name: str
    normalized_desc: str
    gtin: str | None = None
    store_cnpj: str | None = None
    internal_code: str | None = None


@dataclass(frozen=True)
class Suggestion:
    generic_name: str
    score: int
    reason: str


@dataclass(frozen=True)
class MatchResult:
    confidence: str
    generic_name: str | None
    reason: str
    suggestions: tuple[Suggestion, ...] = field(default=())
    measure: Measure | None = None

    @property
    def is_automatic(self) -> bool:
        return self.confidence == HIGH


def _digits(value: str | None) -> str | None:
    if not value:
        return None
    only = re.sub(r"\D", "", value)
    return only or None


def _decide(matched: Sequence[Alias], reason: str, measure: Measure | None) -> MatchResult:
    """Resolve uma evidência exata, tratando o caso de ela apontar para dois lugares.

    O banco tem restrições de unicidade que deveriam impedir o mesmo GTIN, o
    mesmo par loja+código ou a mesma descrição apontarem para genéricos
    diferentes na mesma família. "Deveriam" não basta: se acontecer, devolver
    silenciosamente o primeiro da lista escolheria por ordem de leitura do
    banco, que é arbitrária. Melhor perguntar.
    """
    nomes = {a.generic_name for a in matched}
    if len(nomes) == 1:
        return MatchResult(HIGH, matched[0].generic_name, reason, measure=measure)
    return MatchResult(
        AMBIGUOUS,
        None,
        reason + "_conflict",
        tuple(Suggestion(nome, 100, reason) for nome in sorted(nomes))[:MAX_SUGGESTIONS],
        measure,
    )


def _rank(scored: Iterable[Suggestion]) -> tuple[Suggestion, ...]:
    """Ordena por nota e deixa UMA entrada por item genérico.

    O mesmo nome costuma chegar por dois caminhos -- um alias antigo e o nome
    que está na lista agora -- com notas diferentes. Mostrar "Arroz" duas vezes
    na tela de revisão não ajuda ninguém a escolher; vale a melhor evidência.
    """
    best: dict[str, Suggestion] = {}
    for suggestion in scored:
        current = best.get(suggestion.generic_name)
        if current is None or suggestion.score > current.score:
            best[suggestion.generic_name] = suggestion
    ordered = sorted(best.values(), key=lambda s: (-s.score, s.generic_name))
    return tuple(ordered[:MAX_SUGGESTIONS])


def match(
    line: FiscalLine,
    aliases: Sequence[Alias] = (),
    planned_items: Sequence[str] = (),
) -> MatchResult:
    """Decide a que item genérico esta linha fiscal pertence.

    ``planned_items`` são os nomes livres que estão na lista da família. Eles
    só geram SUGESTÃO, nunca associação automática: "Leite" na lista casa com
    "LEITE CONDENSADO" na nota com nota máxima, e não é a mesma compra.
    """
    norm = normalize(line.description)
    gtin = _digits(line.gtin)
    cnpj = _digits(line.store_cnpj)
    code = (line.internal_code or "").strip() or None

    # 1. GTIN. É o código global do produto: se já foi associado, é ele mesmo.
    if gtin:
        por_gtin = [a for a in aliases if _digits(a.gtin) == gtin]
        if por_gtin:
            return _decide(por_gtin, "gtin", norm.measure)

    # 2. Código interno da loja. Só vale dentro do mesmo estabelecimento: o
    #    código 7 de um mercado não tem relação com o código 7 de outro.
    if cnpj and code:
        por_codigo = [
            a
            for a in aliases
            if _digits(a.store_cnpj) == cnpj and (a.internal_code or "") == code
        ]
        if por_codigo:
            return _decide(por_codigo, "store_code", norm.measure)

    # 3. Descrição idêntica a uma já confirmada.
    if norm.text:
        por_descricao = [a for a in aliases if a.normalized_desc == norm.text]
        if por_descricao:
            return _decide(por_descricao, "alias_exact", norm.measure)

    if not norm.text:
        return MatchResult(NONE, None, "empty", measure=norm.measure)

    # 4. Semelhança contra aliases. Duas descrições fiscais completas, de
    #    formato parecido -- token_sort compara o conjunto inteiro, sem
    #    premiar quem apenas contém o outro.
    alias_scores = [
        Suggestion(
            alias.generic_name,
            int(fuzz.token_sort_ratio(norm.text, alias.normalized_desc)),
            "alias_fuzzy",
        )
        for alias in aliases
        if alias.normalized_desc
    ]
    ranked_aliases = _rank(alias_scores)

    if ranked_aliases and ranked_aliases[0].score >= ALIAS_AUTO:
        leader = ranked_aliases[0]
        # O segundo colocado só atrapalha se apontar para OUTRO item genérico.
        rival = next(
            (s for s in ranked_aliases[1:] if s.generic_name != leader.generic_name),
            None,
        )
        if rival is None or (leader.score - rival.score) >= ALIAS_MARGIN:
            return MatchResult(
                HIGH, leader.generic_name, "alias_fuzzy", ranked_aliases, norm.measure
            )

    # 5. Semelhança contra os nomes da lista. Aqui o candidato é curto
    #    ("Arroz") e a descrição é longa, então token_set é o certo: ele
    #    ignora os tokens sobrando da marca. É também por isso que o
    #    resultado não passa de sugestão.
    item_scores = [
        Suggestion(
            name,
            int(fuzz.token_set_ratio(norm.text, normalize(name).text)),
            "item_fuzzy",
        )
        for name in planned_items
        if normalize(name).text
    ]

    everything = _rank(list(alias_scores) + list(item_scores))
    above = tuple(s for s in everything if s.score >= SUGGEST)

    if above:
        return MatchResult(AMBIGUOUS, None, above[0].reason, above, norm.measure)

    return MatchResult(NONE, None, "no_match", measure=norm.measure)

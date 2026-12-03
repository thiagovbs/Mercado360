"""Sugestão e aprendizado da associação entre nota fiscal e item genérico.

São três operações, e juntas formam o ciclo que o documento descreve:

* ``POST .../match``    pergunta: a que item pertencem estas linhas da nota?
* ``POST .../aliases``  responde: esta descrição é este item. Vira memória.
* ``DELETE .../aliases/<id>`` desfaz uma resposta errada.

A regra de decisão mora em :mod:`app.matching`, não aqui. Este módulo só faz a
ponte com o banco, e a razão de ser separado é que a regra precisa continuar
testável sem subir aplicação nem banco nenhum.
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from .errors import BadRequest, NotFound
from .extensions import db
from .matching import Alias as MatchAlias
from .matching import FiscalLine, match, normalize
from .models import ItemAlias, ShoppingItem
from .security import login_required, require_membership

bp = Blueprint("aliases", __name__, url_prefix="/api/v1")

# Uma nota de supermercado grande passa de 60 linhas; 400 cobre com folga e
# impede que um corpo absurdo vire trabalho de normalização à toa.
MAX_LINES = 400


def _json() -> dict:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise BadRequest("Corpo da requisição inválido.")
    return data


def _text(value, limit: int) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()[:limit]
    return cleaned or None


def _load_aliases(household_id: str) -> tuple[list[ItemAlias], list[MatchAlias]]:
    rows = (
        db.session.query(ItemAlias)
        .filter(ItemAlias.household_id == household_id)
        .all()
    )
    return rows, [
        MatchAlias(
            generic_name=row.generic_name,
            normalized_desc=row.normalized_desc,
            gtin=row.gtin,
            store_cnpj=row.store_cnpj,
            internal_code=row.internal_code,
        )
        for row in rows
    ]


def _planned_names(household_id: str) -> list[str]:
    """Nomes que estão na lista agora, sem repetir.

    Só geram sugestão. Ver o porquê em :mod:`app.matching`.
    """
    rows = (
        db.session.query(ShoppingItem.name)
        .filter(
            ShoppingItem.household_id == household_id,
            ShoppingItem.deleted_at.is_(None),
        )
        .all()
    )
    vistos: dict[str, str] = {}
    for (name,) in rows:
        limpo = (name or "").strip()
        if limpo:
            vistos.setdefault(limpo.casefold(), limpo)
    return list(vistos.values())


@bp.post("/households/<household_id>/match")
@login_required
def suggest(household_id: str):
    """Classifica linhas de uma nota contra a memória da família.

    Não grava nada. O cliente mostra o resultado, a pessoa revisa, e só o que
    ela confirmar volta como alias.
    """
    require_membership(household_id)
    data = _json()

    raw_lines = data.get("lines")
    if not isinstance(raw_lines, list) or not raw_lines:
        raise BadRequest("Envie ao menos uma linha em 'lines'.")
    if len(raw_lines) > MAX_LINES:
        raise BadRequest(f"No máximo {MAX_LINES} linhas por requisição.")

    store_cnpj = _text(data.get("store_cnpj"), 20)

    _, aliases = _load_aliases(household_id)
    planned = _planned_names(household_id)

    results = []
    for index, raw in enumerate(raw_lines):
        if not isinstance(raw, dict):
            raise BadRequest(f"Linha {index} inválida.")
        description = _text(raw.get("description"), 400) or ""
        line = FiscalLine(
            description=description,
            gtin=_text(raw.get("gtin"), 20),
            # O CNPJ pode vir por linha ou valer para a nota inteira.
            store_cnpj=_text(raw.get("store_cnpj"), 20) or store_cnpj,
            internal_code=_text(raw.get("internal_code"), 40),
        )
        resultado = match(line, aliases, planned)
        measure = resultado.measure
        base = measure.to_base() if measure else None
        results.append(
            {
                "index": index,
                "description": description,
                "confidence": resultado.confidence,
                "generic_name": resultado.generic_name,
                "reason": resultado.reason,
                "suggestions": [
                    {
                        "generic_name": s.generic_name,
                        "score": s.score,
                        "reason": s.reason,
                    }
                    for s in resultado.suggestions
                ],
                "measure": (
                    {
                        "quantity": str(measure.quantity),
                        "unit": measure.unit,
                        "base_quantity": str(base[0]) if base else None,
                        "base_unit": base[1] if base else None,
                    }
                    if measure
                    else None
                ),
            }
        )

    return jsonify({"results": results})


@bp.post("/households/<household_id>/aliases")
@login_required
def confirm(household_id: str):
    """Grava a resposta da pessoa.

    É um upsert por descrição normalizada: confirmar de novo a mesma descrição
    com outro genérico CORRIGE a associação em vez de criar uma segunda linha
    contraditória. É assim que o documento pede que a correção alimente o
    aprendizado.
    """
    require_membership(household_id)
    data = _json()

    generic_name = _text(data.get("generic_name"), 200)
    description = _text(data.get("description"), 400)
    if not generic_name:
        raise BadRequest("Informe o item genérico.")
    if not description:
        raise BadRequest("Informe a descrição da nota.")

    normalized = normalize(description).text
    if not normalized:
        raise BadRequest("A descrição não tem nada aproveitável.")

    gtin = _text(data.get("gtin"), 14)
    store_cnpj = _text(data.get("store_cnpj"), 14)
    internal_code = _text(data.get("internal_code"), 40)
    source = "auto" if data.get("source") == "auto" else "confirmed"

    row = (
        db.session.query(ItemAlias)
        .filter(
            ItemAlias.household_id == household_id,
            ItemAlias.normalized_desc == normalized,
        )
        .one_or_none()
    )

    if row is None:
        row = ItemAlias(
            household_id=household_id,
            generic_name=generic_name,
            normalized_desc=normalized,
            original_desc=description,
            gtin=gtin,
            store_cnpj=store_cnpj,
            internal_code=internal_code,
            source=source,
        )
        db.session.add(row)
        created = True
    else:
        row.generic_name = generic_name
        row.original_desc = description
        # Códigos só substituem quando vieram; uma confirmação feita a partir
        # de uma nota sem GTIN não deve apagar o GTIN aprendido antes.
        if gtin:
            row.gtin = gtin
        if store_cnpj:
            row.store_cnpj = store_cnpj
        if internal_code:
            row.internal_code = internal_code
        row.source = source
        row.hits = (row.hits or 0) + 1
        created = False

    db.session.commit()
    return jsonify(row.payload()), (201 if created else 200)


@bp.get("/households/<household_id>/aliases")
@login_required
def listing(household_id: str):
    require_membership(household_id)
    rows, _ = _load_aliases(household_id)
    rows.sort(key=lambda r: (r.generic_name.casefold(), r.normalized_desc))
    return jsonify({"aliases": [row.payload() for row in rows]})


@bp.delete("/households/<household_id>/aliases/<alias_id>")
@login_required
def forget(household_id: str, alias_id: str):
    """Esquece uma associação.

    Exclusão física de propósito, ao contrário dos itens da lista: alias não
    sincroniza para aparelho nenhum, então não existe o problema de um
    dispositivo offline nunca descobrir que a linha sumiu.
    """
    require_membership(household_id)
    row = (
        db.session.query(ItemAlias)
        .filter(ItemAlias.household_id == household_id, ItemAlias.id == alias_id)
        .one_or_none()
    )
    if row is None:
        raise NotFound("Associação não encontrada.")
    db.session.delete(row)
    db.session.commit()
    return jsonify({"deleted": alias_id})

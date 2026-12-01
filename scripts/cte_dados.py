#!/usr/bin/env python3
"""Converte a coleta bruta do painel ROC (scripts/cte_coleta.js) em cte.json,
o arquivo lido por cte.html.

    python3 scripts/cte_dados.py <cte_bruto.json> [saida=cte.json]

As respostas do Power BI vêm no formato compactado "DSR" (linhas com bits de
repetição/nulo e dicionários de valores); decode() devolve linhas simples.
As datas do modelo são horário de Brasília gravado como época "UTC ingênua".
"""
import json, os, sys, datetime
from collections import defaultdict

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = ("CT-e", "CT-e OS")


def decode(body):
    data = body["results"][0]["result"]["data"]
    ds = data["dsr"]["DS"][0]
    dicts = ds.get("ValueDicts", {})
    schema, prev, out = None, None, []
    for r in ds["PH"][0].get("DM0", []):
        if "S" in r:
            schema = r["S"]
        rep, nul = r.get("R", 0), r.get("Ø", 0)
        vals = list(r.get("C", []))
        row = []
        for i, s in enumerate(schema):
            if rep >> i & 1:
                v = prev[i]
            elif nul >> i & 1:
                v = None
            else:
                v = vals.pop(0)
                if s.get("DN") is not None and isinstance(v, int):
                    v = dicts[s["DN"]][v]
            row.append(v)
        prev = row
        out.append(row)
    return out


def dt(ms):
    return datetime.datetime(1970, 1, 1) + datetime.timedelta(milliseconds=ms)


def dia(ms):
    return dt(ms).date().isoformat()


def iso_br(ms):
    return dt(ms).replace(microsecond=0).isoformat() + "-03:00"


def main(bruto, saida):
    raw = json.load(open(bruto, encoding="utf-8"))
    q = {k: decode(v) for k, v in raw["consultas"].items()}

    ult_emissao_ms, carga_ms = q["carga"][0]
    dia_parcial = dia(ult_emissao_ms)

    # série diária (sem o dia em andamento)
    diario = defaultdict(lambda: [0, 0])
    for d, doc, n in q["diario"]:
        diario[dia(d)][DOCS.index(doc)] += n or 0
    acum = {doc: sum(v[i] for v in diario.values()) for i, doc in enumerate(DOCS)}
    serie = [[d, v[0], v[1]] for d, v in sorted(diario.items()) if d < dia_parcial]

    totais = {doc: n for doc, n in q["totais_modelo"] if doc}

    # destaque de CBS por dia e enquadramento
    regimes = ["Não Optante", "Optante SN", "Optante MEI", "Não se aplica"]
    por_dia = defaultdict(lambda: {doc: {r: [0, 0] for r in regimes} for doc in DOCS})
    for d, doc, reg, ind, n in q["destaque_dia"]:
        if reg in regimes:
            por_dia[dia(d)][doc][reg][0 if ind == "COM DESTAQUE" else 1] += n or 0
    dias30 = sorted(por_dia)
    destaque_dia = [[d] + [x for r in regimes for x in por_dia[d]["CT-e"][r]] for d in dias30]
    regime_tot = {doc: {r: [sum(por_dia[d][doc][r][i] for d in dias30) for i in (0, 1)] for r in regimes} for doc in DOCS}

    comparativo = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for doc, reg, ind, n in q["destaque_modelos"]:
        comparativo[doc][reg][0 if ind == "COM DESTAQUE" else 1] += n or 0

    uf = defaultdict(lambda: [0, 0])
    for doc, u, ind, n in q["uf"]:
        if doc == "CT-e" and u:
            uf[u][0 if ind == "COM DESTAQUE" else 1] += n or 0
    autorizador = defaultdict(lambda: [0, 0])
    for doc, a, ind, n in q["autorizador"]:
        if doc == "CT-e" and a:
            autorizador[a][0 if ind == "COM DESTAQUE" else 1] += n or 0

    faixas = ["DESTACANDO 100%", "DESTACANDO PARCIAL", "NÃO DESTACANDO"]
    estab = defaultdict(lambda: [0, 0, 0])
    for doc, ind, n in q["estab"]:
        if doc and ind in faixas:
            estab[doc][faixas.index(ind)] += n or 0
    estab_total = [0, 0, 0]
    for ind, n in q["estab_total"]:
        if ind in faixas:
            estab_total[faixas.index(ind)] += n or 0

    out = {
        "fonte": {
            "nome": "Receita Federal · Registro de Operações de Consumo (ROC), plataforma RTC",
            "url": raw["painel"],
        },
        "coletado_em": raw["coletado_em"],
        "atualizacao_painel": iso_br(carga_ms),
        "ultima_emissao": iso_br(ult_emissao_ms),
        "acumulado": {"desde": serie[0][0] if serie else None, "ate": ult_emissao_ms and iso_br(ult_emissao_ms),
                       "cte": acum["CT-e"], "cte_os": acum["CT-e OS"], "por_modelo": totais},
        "diario": {"colunas": ["data", "cte", "cte_os"], "linhas": serie},
        "destaque_30d": {
            "periodo": [dias30[0], dias30[-1]] if dias30 else None,
            "regimes": regimes,
            "colunas": ["data"] + [f"{r}|{c}" for r in regimes for c in ("com", "sem")],
            "linhas_cte": destaque_dia,
            "por_regime": regime_tot,
            "por_modelo": {doc: dict(v) for doc, v in comparativo.items()},
        },
        "uf_30d": sorted([[u, *v] for u, v in uf.items()], key=lambda x: -(x[1] + x[2])),
        "autorizador_30d": sorted([[a, *v] for a, v in autorizador.items()], key=lambda x: -(x[1] + x[2])),
        "estabelecimentos_30d": {"faixas": faixas, "por_modelo": dict(estab), "total": estab_total},
    }
    # conferências simples
    assert out["diario"]["linhas"], "série diária vazia"
    assert abs(acum["CT-e"] - totais.get("CT-e", acum["CT-e"])) == 0, "total diário não bate com o acumulado"
    assert len(out["uf_30d"]) >= 20, "poucas UFs"

    with open(saida, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    print(json.dumps({"saida": saida, "dias": len(serie), "cte_acumulado": acum["CT-e"],
                      "atualizacao_painel": out["atualizacao_painel"]}, ensure_ascii=False))


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else os.path.join(RAIZ, "cte.json"))

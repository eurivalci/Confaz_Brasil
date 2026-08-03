#!/usr/bin/env python3
"""
Pipeline Fase 1a — Coletor Siconfi (STN) → Data API estática /v1
================================================================
Coleta o RREO Anexo 03 das 27 UFs na API aberta do Siconfi, extrai as séries
mensais de ICMS/IPVA/ITCMD, valida, e publica JSONs versionados com checksum
em ./dist/v1/ — prontos para servir via GitHub Pages / S3 + CDN.

O Painel CONFAZ v6 consome estes arquivos quando DATA_API estiver configurada.

Fontes:
  - Siconfi:  https://apidatalake.tesouro.gov.br/ords/siconfi/tt/rreo  (JSON aberto, sem chave)
  - BCB/SGS:  IPCA acumulado 12m (série 13522)

Regras de engenharia:
  - Parser por rótulo (nunca por posição de coluna)
  - Teste de contrato + bandas de sanidade ANTES de publicar (falhou → não publica)
  - Proveniência e checksum SHA-256 em manifest.json
  - Retry com backoff; nenhuma dependência além de `requests`
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

# ── Configuração ──────────────────────────────────────────────────────────────
SICONFI = "https://apidatalake.tesouro.gov.br/ords/siconfi/tt/rreo"
BCB_IPCA_12M = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.13522/dados/ultimos/1?formato=json"
ANEXO = "RREO-Anexo 03"  # Demonstrativo da RCL — receitas mês a mês (últimos 12 meses)
CONTAS = ("ICMS", "IPVA", "ITCMD")

UF_IBGE = {
    "RO": 11, "AC": 12, "AM": 13, "RR": 14, "PA": 15, "AP": 16, "TO": 17,
    "MA": 21, "PI": 22, "CE": 23, "RN": 24, "PB": 25, "PE": 26, "AL": 27,
    "SE": 28, "BA": 29, "MG": 31, "ES": 32, "RJ": 33, "SP": 35,
    "PR": 41, "SC": 42, "RS": 43, "MS": 50, "MT": 51, "GO": 52, "DF": 53,
}

DIST = Path(__file__).parent / "dist" / "v1"
TIMEOUT = 30
MAX_RETRY = 3
# Bandas de sanidade (R$/mês, nacional) — bloqueiam publicação de dado absurdo
ICMS_NACIONAL_MIN, ICMS_NACIONAL_MAX = 15e9, 90e9
MIN_UFS_OK = 25  # tolera até 2 UFs com RREO atrasado


# ── HTTP com retry ────────────────────────────────────────────────────────────
def get_json(url: str, params: dict | None = None) -> dict | list:
    last: Exception | None = None
    for attempt in range(1, MAX_RETRY + 1):
        try:
            r = requests.get(url, params=params, timeout=TIMEOUT,
                             headers={"Accept": "application/json"})
            r.raise_for_status()
            return r.json()
        except Exception as e:  # noqa: BLE001 — retry genérico deliberado
            last = e
            wait = 2 ** attempt
            print(f"  retry {attempt}/{MAX_RETRY} em {wait}s — {e}", file=sys.stderr)
            time.sleep(wait)
    raise RuntimeError(f"falha definitiva em {url}: {last}")


# ── Siconfi ───────────────────────────────────────────────────────────────────
def rreo(uf_ibge: int, ano: int, periodo: int) -> list[dict]:
    j = get_json(SICONFI, {
        "an_exercicio": ano,
        "nr_periodo": periodo,
        "co_tipo_demonstrativo": "RREO",
        "no_anexo": ANEXO,
        "id_ente": uf_ibge,
    })
    return j.get("items", []) if isinstance(j, dict) else []


def descobrir_ultimo_periodo() -> tuple[int, int]:
    """Último bimestre publicado, sondando SP (35) do mais recente para trás."""
    ref = datetime.now(timezone.utc) - timedelta(days=45)
    ano, per = ref.year, max(1, (ref.month + 1) // 2)
    candidatos = []
    y, p = ano, per
    for _ in range(8):
        candidatos.append((y, p))
        y, p = (y, p - 1) if p > 1 else (y - 1, 6)
    for y, p in candidatos:
        if rreo(UF_IBGE["SP"], y, p):
            print(f"· último RREO publicado: {p}º bimestre/{y}")
            return y, p
    raise RuntimeError("nenhum RREO encontrado nos últimos 8 bimestres")


def mapa_meses(ano: int, periodo: int) -> dict[str, tuple[int, int]]:
    """Rótulo de coluna '<MR-k>' → (ano, mês). MR = último mês do bimestre."""
    mr_ano, mr_mes = ano, periodo * 2
    out: dict[str, tuple[int, int]] = {}
    for k in range(12):
        a, m = mr_ano, mr_mes - k
        while m <= 0:
            a, m = a - 1, m + 12
        out[f"<MR-{k}>" if k else "<MR>"] = (a, m)
    return out


_RE_COL = re.compile(r"^<MR(?:-(\d+))?>$")


def extrair_series(items: list[dict], ano: int, periodo: int) -> dict[str, dict[tuple[int, int], float]]:
    """{conta: {(ano, mes): valor}} — parser por rótulo, tolerante a ruído."""
    mm = mapa_meses(ano, periodo)
    series: dict[str, dict[tuple[int, int], float]] = {c: {} for c in CONTAS}
    for it in items:
        conta = str(it.get("conta", "")).strip().upper()
        if conta not in series:
            continue
        col = str(it.get("coluna", "")).strip()
        if not _RE_COL.match(col):
            continue  # ignora TOTAL, PREVISÃO etc. — meses apenas
        try:
            valor = float(it.get("valor"))
        except (TypeError, ValueError):
            continue
        chave = mm.get(col)
        if chave and valor >= 0:
            series[conta][chave] = valor
    return series


# ── Coleta principal ──────────────────────────────────────────────────────────
def coletar() -> dict:
    ano, periodo = descobrir_ultimo_periodo()
    por_uf: dict[str, dict] = {}
    falhas: list[str] = []

    for uf, cod in sorted(UF_IBGE.items()):
        try:
            items = rreo(cod, ano, periodo)
            if not items:  # RREO da UF ainda não homologado → tenta bimestre anterior
                y2, p2 = (ano, periodo - 1) if periodo > 1 else (ano - 1, 6)
                items = rreo(cod, y2, p2)
                series = extrair_series(items, y2, p2)
            else:
                series = extrair_series(items, ano, periodo)
            if not series["ICMS"]:
                raise ValueError("conta ICMS ausente no anexo")
            por_uf[uf] = series
            print(f"  ✓ {uf}: {len(series['ICMS'])} meses de ICMS")
        except Exception as e:  # noqa: BLE001
            falhas.append(uf)
            print(f"  ✗ {uf}: {e}", file=sys.stderr)
        time.sleep(0.4)  # cortesia com a API pública

    return {"ano": ano, "periodo": periodo, "por_uf": por_uf, "falhas": falhas}


def consolidar_nacional(por_uf: dict[str, dict]) -> dict[str, dict[str, list]]:
    """Soma UFs → {'icms_mensal': {ano: [12 valores|None]}, idem ipva/itcmd}."""
    out: dict[str, dict[int, list]] = {}
    for conta in CONTAS:
        acc: dict[tuple[int, int], float] = {}
        cobertura: dict[tuple[int, int], int] = {}
        for series in por_uf.values():
            for chave, v in series[conta].items():
                acc[chave] = acc.get(chave, 0.0) + v
                cobertura[chave] = cobertura.get(chave, 0) + 1
        anos: dict[int, list] = {}
        for (a, m), v in acc.items():
            if cobertura[(a, m)] >= MIN_UFS_OK:  # só publica mês com cobertura quase completa
                anos.setdefault(a, [None] * 12)[m - 1] = round(v, 2)
        out[f"{conta.lower()}_mensal"] = {str(a): meses for a, meses in sorted(anos.items())}
    return out


# ── Validação (bloqueia publicação) ───────────────────────────────────────────
def validar(coleta: dict, nacional: dict) -> None:
    erros: list[str] = []
    n_ok = len(coleta["por_uf"])
    if n_ok < MIN_UFS_OK:
        erros.append(f"apenas {n_ok}/27 UFs coletadas (mínimo {MIN_UFS_OK})")
    for ano_str, meses in nacional.get("icms_mensal", {}).items():
        for i, v in enumerate(meses):
            if v is not None and not (ICMS_NACIONAL_MIN <= v <= ICMS_NACIONAL_MAX):
                erros.append(f"ICMS nacional {i+1:02d}/{ano_str} fora da banda: R$ {v/1e9:.1f} bi")
    if not nacional.get("icms_mensal"):
        erros.append("série nacional de ICMS vazia")
    if erros:
        print("\n✗ VALIDAÇÃO FALHOU — nada será publicado:", file=sys.stderr)
        for e in erros:
            print(f"  - {e}", file=sys.stderr)
        sys.exit(1)
    print(f"✓ validação: {n_ok}/27 UFs · bandas de sanidade OK")


# ── Índices (BCB) ─────────────────────────────────────────────────────────────
def coletar_ipca() -> dict | None:
    try:
        j = get_json(BCB_IPCA_12M)
        row = j[-1]
        return {"ipca_12m": float(str(row["valor"]).replace(",", ".")), "referencia": row["data"]}
    except Exception as e:  # noqa: BLE001 — IPCA é acessório, não bloqueia
        print(f"  ! IPCA indisponível: {e}", file=sys.stderr)
        return None


# ── Publicação ────────────────────────────────────────────────────────────────
def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def escrever(nome: str, payload: dict) -> Path:
    DIST.mkdir(parents=True, exist_ok=True)
    p = DIST / nome
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return p


def publicar(coleta: dict, nacional: dict, ipca: dict | None) -> None:
    agora = datetime.now(timezone.utc).isoformat(timespec="seconds")
    base = {"fonte": "siconfi:rreo-anexo03", "gerado_em": agora,
            "ultimo_periodo": f"P{coleta['periodo']}/{coleta['ano']}"}

    arquivos = [escrever("nacional.json", {**base, **nacional})]

    for uf, series in coleta["por_uf"].items():
        payload: dict = dict(base, uf=uf)
        for conta in CONTAS:
            anos: dict[int, list] = {}
            for (a, m), v in series[conta].items():
                anos.setdefault(a, [None] * 12)[m - 1] = round(v, 2)
            payload[f"{conta.lower()}_mensal"] = {str(a): ms for a, ms in sorted(anos.items())}
        arquivos.append(escrever(f"uf/{uf}.json", payload))

    anos_nac = sorted(nacional["icms_mensal"].keys())
    arquivos.append(escrever("periodos.json", {**base, "anos": anos_nac,
        "meses_por_ano": {a: [i + 1 for i, v in enumerate(nacional["icms_mensal"][a]) if v is not None]
                          for a in anos_nac}}))
    if ipca:
        arquivos.append(escrever("indices.json", {**base, "fonte": "bcb:sgs-13522", **ipca}))

    manifest = {"versao": "v1", "gerado_em": agora,
                "ultimo_periodo": base["ultimo_periodo"],
                "ufs_ok": sorted(coleta["por_uf"].keys()),
                "ufs_falha": coleta["falhas"],
                "checksums": {str(p.relative_to(DIST)): sha256(p) for p in arquivos}}
    escrever("manifest.json", manifest)
    print(f"✓ publicado: {len(arquivos)+1} arquivos em {DIST}")


def main() -> None:
    print("═══ Pipeline Fase 1a — Siconfi → Data API v1 ═══")
    coleta = coletar()
    nacional = consolidar_nacional(coleta["por_uf"])
    validar(coleta, nacional)
    publicar(coleta, nacional, coletar_ipca())
    print("═══ concluído sem erros ═══")


if __name__ == "__main__":
    main()

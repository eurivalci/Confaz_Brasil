# Pipeline Fase 1a — Siconfi → Data API estática

Coleta o **RREO Anexo 03** das 27 UFs na API aberta do Siconfi (Tesouro Nacional),
extrai séries mensais de **ICMS, IPVA e ITCMD**, valida e publica uma *Data API*
estática em `/v1/*.json` — consumida pelo **Painel CONFAZ v6**.

Custo: **R$ 0** (GitHub Actions + Pages). Sem servidor, sem chave de API.

## Como publicar (5 passos)

1. Crie um repositório (ex.: `confaz-dados`) e envie estes arquivos:
   ```
   collector.py
   .github/workflows/dados.yml
   README.md
   ```
2. No repositório: **Settings → Pages → Source: GitHub Actions**.
3. Rode o workflow manualmente uma vez: **Actions → "Coleta Siconfi → Data API v1" → Run workflow**.
4. Confira a publicação em `https://SEU-USUARIO.github.io/confaz-dados/v1/manifest.json`.
5. No `index.html` do painel, configure:
   ```js
   const DATA_API='https://SEU-USUARIO.github.io/confaz-dados';
   ```
   Pronto — o botão **Atualizar** passa a sincronizar as séries reais do Siconfi,
   e os períodos do painel se expandem automaticamente quando novos meses chegarem.

## Teste local

```bash
pip install requests
python collector.py        # gera ./dist/v1/*.json
python -m http.server -d dist 8080   # serve localmente p/ testar com DATA_API='http://localhost:8080'
```

## Contrato publicado (`/v1`)

| Arquivo | Conteúdo |
|---|---|
| `manifest.json` | versão, timestamp, último período, UFs ok/falha, SHA-256 de cada arquivo |
| `nacional.json` | `icms_mensal/ipva_mensal/itcmd_mensal` → `{ano: [12 valores em R$, null se não publicado]}` |
| `uf/{UF}.json` | mesmas séries por estado |
| `periodos.json` | anos e meses disponíveis (alimenta os selects dinâmicos do painel) |
| `indices.json` | IPCA acumulado 12m (BCB/SGS 13522) |

## Garantias de engenharia

- **Parser por rótulo**, nunca por posição — resiste a mudanças de layout do anexo.
- **Validação bloqueante**: mínimo 25/27 UFs, bandas de sanidade no ICMS nacional
  (R$ 15–90 bi/mês). Falhou → `exit 1` → **nada é publicado** e o Actions notifica.
- **Cobertura mínima por mês**: um mês só entra na série nacional com ≥25 UFs somadas
  (evita mês "meio vazio" parecer queda de arrecadação).
- **Proveniência**: todo arquivo carrega `fonte` e `gerado_em`; integridade via SHA-256 no manifest.
- **Retry com backoff** e pausa de cortesia entre chamadas à API pública.

## Evolução (ver blueprint-backend-dados.html)

- **1b**: scraper do boletim CONFAZ (granularidade mensal por tributo) com fallback p/ Siconfi.
- **2**: PostgreSQL + FastAPI sob o mesmo contrato `/v1` — o painel não muda.
- **3**: ingestão autenticada de dados de bancos (conciliação e benchmark).

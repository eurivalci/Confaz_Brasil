# Painel CONFAZ — Arrecadação Estadual

Dashboard de arrecadação estadual brasileira com dados do CONFAZ.

## Deploy rápido na Vercel

```bash
# 1. Clone ou faça upload deste projeto
# 2. Instale a CLI da Vercel
npm i -g vercel

# 3. Deploy
vercel

# Ou conecte o repositório GitHub em vercel.com/new
```

## Estrutura
```
confaz-dashboard/
├── public/
│   └── index.html     ← Dashboard completo (single-file)
├── vercel.json        ← Configuração Vercel
├── package.json
└── README.md
```

## Funcionalidades
- Drill-down em cascata: Nacional → Região → Estado → Tributo
- Upload de planilha com arrecadação por banco (campos: ano, UF, tributo, banco, valor)
- Filtros por tributo, região, estado, período e banco
- Exportação CSV e XLSX completos
- Todas as receitas: ICMS, IPVA, ITCMD, Taxas, Dívida Ativa, FECP, Multas

## Formato esperado da planilha (arrecadação por banco)
| ano  | uf | tributo | banco    | valor_bi |
|------|----|---------|----------|----------|
| 2025 | SP | ICMS    | Bradesco | 18.42    |

Colunas aceitas (qualquer ordem, nomes flexíveis):
- `ano` / `year` / `exercicio`
- `uf` / `estado` / `state`
- `tributo` / `imposto` / `receita`
- `banco` / `instituicao` / `agente`
- `valor` / `valor_bi` / `arrecadacao` / `amount`

## Fonte dos dados
- CONFAZ: https://www.confaz.fazenda.gov.br
- STN: https://www.tesourotransparente.gov.br
- BCB: https://api.bcb.gov.br

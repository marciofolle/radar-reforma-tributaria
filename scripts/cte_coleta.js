#!/usr/bin/env node
// Coleta os dados de CT-e do painel público "Registro de Operações de Consumo (ROC)"
// da Receita Federal (Power BI publicado na web) e grava as respostas brutas em JSON.
//
//   node scripts/cte_coleta.js <saida_bruta.json>
//   python3 scripts/cte_dados.py <saida_bruta.json>      # gera cte.json
//
// O script abre o painel num navegador (Playwright/Chromium), usa a mesma sessão anônima
// que o painel usa e faz consultas de leitura agregadas, filtradas por CT-e / CT-e OS.
// Não há dado de contribuinte individual no modelo: só contagens agregadas.
const { chromium } = require('playwright');
const fs = require('fs');

const PAINEL = 'https://app.powerbi.com/view?r=eyJrIjoiNzg5MDA4M2UtYWZiZC00Y2U5LTkzYjctNTc4MzBkYTU0ZDhkIiwidCI6IjZmNDlhYTQzLTgyMmEtNGMyMC05NjcwLWRiNzcwMGJmMWViMCJ9';
const OUT = process.argv[2] || 'cte_bruto.json';

const ref = (src, prop) => ({ Column: { Expression: { SourceRef: { Source: src } }, Property: prop } });
const col = (src, prop) => ({ ...ref(src, prop), Name: `${src}.${prop}` });
const agg = (src, prop, fn) => ({ Aggregation: { Expression: ref(src, prop), Function: fn }, Name: `${fn}(${src}.${prop})` });
const sum = (src, prop) => agg(src, prop, 0);
const max = (src, prop) => agg(src, prop, 4);
const inList = (src, prop, vals) => ({ Condition: { In: { Expressions: [ref(src, prop)], Values: vals.map(v => [{ Literal: { Value: `'${v}'` } }]) } } });

const DOCS = ['CT-e', 'CT-e OS'];
const F = e => [['f', e]];
const CONSULTAS = {
  carga: { from: F('Fat-DocTotais'), select: [max('f', 'dh_ult_emissao'), max('f', 'dh_carga')], where: [] },
  diario: { from: F('Fat-DocTotais'), select: [col('f', 'dia'), col('f', 'sigla_modelo_docorig'), sum('f', 'qtd_doc')], where: [inList('f', 'sigla_modelo_docorig', DOCS)] },
  totais_modelo: { from: F('Fat-DocTotais'), select: [col('f', 'sigla_modelo_docorig'), sum('f', 'qtd_doc')], where: [] },
  destaque_dia: { from: F('Fat-DestaqueCBS_SN_30d'), select: [col('f', 'data_emissao'), col('f', 'sigla_modelo_docorig'), col('f', 'ind_simples_opcao'), col('f', 'ind_destaque'), sum('f', 'qtd_docs_emitidos')], where: [inList('f', 'sigla_modelo_docorig', DOCS)] },
  destaque_modelos: { from: F('Fat-DestaqueCBS_SN_30d'), select: [col('f', 'sigla_modelo_docorig'), col('f', 'ind_simples_opcao'), col('f', 'ind_destaque'), sum('f', 'qtd_docs_emitidos')], where: [] },
  uf: { from: F('Fat-DestaqueCBS_Autorizadora_doc_30d'), select: [col('f', 'sigla_modelo_docorig'), col('f', 'uf_contribuinte'), col('f', 'ind_destaque'), sum('f', 'qtd_doc')], where: [inList('f', 'sigla_modelo_docorig', DOCS)] },
  autorizador: { from: F('Fat-DestaqueCBS_Autorizadora_doc_30d'), select: [col('f', 'sigla_modelo_docorig'), col('f', 'ambiente_autorizador'), col('f', 'ind_destaque'), sum('f', 'qtd_doc')], where: [inList('f', 'sigla_modelo_docorig', DOCS)] },
  estab: { from: F('Fat-DestaqueCBS_SN_Nao_Opt_Fornc_Estab_Doc_30d'), select: [col('f', 'sigla_modelo_docorig'), col('f', 'ind_destaque'), sum('f', 'qtd_fornec_estab')], where: [] },
  estab_total: { from: F('Fat-DestaqueCBS_SN_Nao_Opt_Fornc_Estab_CNPJ_30d'), select: [col('f', 'ind_destaque'), sum('f', 'qtd_fornec_estab')], where: [] },
};

(async () => {
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
    let modelo = null;
    page.on('request', r => {
      if (!modelo && /\/querydata/.test(r.url())) modelo = { url: r.url(), headers: r.headers(), body: JSON.parse(r.postData()) };
    });
    await page.goto(PAINEL, { timeout: 120000 });
    for (let i = 0; i < 90 && !modelo; i++) await page.waitForTimeout(1000);
    if (!modelo) throw new Error('o painel não fez nenhuma consulta em 90 s');

    const saida = { coletado_em: new Date().toISOString(), painel: PAINEL, consultas: {} };
    for (const [nome, q] of Object.entries(CONSULTAS)) {
      const body = JSON.parse(JSON.stringify(modelo.body));
      const cmd = body.queries[0].Query.Commands[0].SemanticQueryDataShapeCommand;
      cmd.Query = { Version: 2, From: q.from.map(([n, e]) => ({ Name: n, Entity: e, Type: 0 })), Select: q.select };
      if (q.where.length) cmd.Query.Where = q.where;
      cmd.Binding = { Primary: { Groupings: [{ Projections: q.select.map((_, i) => i) }] }, DataReduction: { DataVolume: 6, Primary: { Window: { Count: 30000 } } }, Version: 1 };
      delete cmd.ExecutionMetricsKind;
      const headers = { ...modelo.headers };
      delete headers['content-length'];
      const r = await page.request.post(modelo.url, { headers, data: body });
      const json = await r.json().catch(() => null);
      if (r.status() !== 200 || !json || JSON.stringify(json).includes('"error"')) {
        throw new Error(`consulta ${nome} falhou (HTTP ${r.status()})`);
      }
      saida.consultas[nome] = json;
      console.log(`${nome}: ok`);
      await page.waitForTimeout(1000);
    }
    fs.writeFileSync(OUT, JSON.stringify(saida));
    console.log(`gravado ${OUT}`);
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e.message || e); process.exit(1); });

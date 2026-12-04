"use strict";

const pages = {
  dashboard: ["Dashboard ejecutivo", "Consulta la actividad de cobranza y el avance de pagos."],
  briefing: ["Informe de cobranza", "Compara el embudo, el resultado y la intensidad de gestión por tramo de mora."],
  bot: ["Métricas de bot", "Sigue la cobertura, el contacto y las promesas de pago de AiRudder."],
  payments: ["Información de pagos", "Consulta el saldo de cartera, la regularización y las transacciones conciliadas."],
  connections: ["Centro de conexiones", "Sincroniza Calling de AiRudder y tus archivos de cobranza."],
  import: ["Importación de archivos", "Carga reportes de Openbank, CSV o exportaciones comprimidas."],
  history: ["Histórico de sincronizaciones", "Revisa las cargas, los duplicados y los errores de cada fuente."],
  settings: ["Configuración", "Revisa las reglas de cálculo y la configuración local."],
};
const metrics = {
  assigned: ["Cuentas asignadas", "integer"], worked: ["Cuentas gestionadas", "integer"],
  coverage: ["Cobertura", "rate"], attempts: ["Intentos de llamada", "integer"],
  contacted: ["Cuentas contactadas", "integer"], contact_rate: ["Contactabilidad", "rate"],
  effective: ["Cuentas con contacto efectivo", "integer"],
  effective_attempts: ["Intentos con contacto efectivo", "integer"],
  rpc: ["RPC · contacto con titular", "integer"], valid_ptp: ["Cuentas con PTP válido", "integer"],
  ptp_rate: ["Tasa de PTP", "rate"], intensity: ["Intensidad de gestión", "decimal"],
  calling_tasks: ["Tareas con llamadas", "integer"], calling_campaigns: ["Campañas con llamadas", "integer"],
  assigned_balance: ["Saldo asignado", "money"], promised: ["Monto prometido", "money"],
  recovered: ["Saldo recuperado", "money"], regularized: ["Cuentas regularizadas", "integer"],
  regularized_balance: ["Saldo regularizado", "money"], regularization_rate: ["Tasa de regularización", "rate"],
  recovery_rate: ["Tasa de recuperación efectiva", "rate"], fulfilled: ["Promesas cumplidas", "integer"],
  broken: ["Promesas incumplidas", "integer"], fulfillment_rate: ["Cumplimiento de promesas", "rate"],
  ticket: ["Ticket promedio", "money"], regularized_ratio: ["Saldo regularizado / saldo asignado", "rate"],
  payments_count: ["Transacciones de pago", "integer"],
  observed_payments: ["Últimos pagos observados", "money"],
  snapshot_balance: ["Saldo adeudado informado", "amount"],
  promised_observed: ["Monto prometido observado", "money"],
  promise_payment_observed: ["Pago compatible con la promesa", "integer"],
  promise_payment_unseen: ["Sin pago compatible observado", "integer"],
  promise_observed_rate: ["Coincidencia de pago y promesa", "rate"],
  observed_ticket: ["Importe promedio por pago observado", "money"],
};
const executive = ["assigned", "coverage", "contact_rate", "valid_ptp", "assigned_balance", "regularized",
  "regularized_balance", "recovered"];
const bot = ["assigned", "worked", "coverage", "attempts", "contacted", "contact_rate", "rpc",
  "effective", "valid_ptp", "ptp_rate", "intensity"];
const payments = ["assigned_balance", "promised", "recovered", "regularized", "regularized_balance",
  "regularization_rate", "recovery_rate", "fulfilled", "broken", "fulfillment_rate", "ticket"];
const sourceNames = {manual: "Carga manual", inbox: "Carpeta local", drive: "Google Drive", calling: "Calling de AiRudder", reconciliacion: "Conciliación de Openbank"};
const byId = id => document.getElementById(id);
const filters = byId("filters");
const input = name => filters.elements.namedItem(name);
const view = byId("view");
const colors = ["#355eaa", "#5750a2", "#287d83", "#98702f"];
const filterState = {data_source: "all", mode: "report"};
const numbers = new Intl.NumberFormat("es-MX");
const amounts = new Intl.NumberFormat("es-MX", {minimumFractionDigits: 2, maximumFractionDigits: 2});
const percents = new Intl.NumberFormat("es-MX", {style: "percent", minimumFractionDigits: 1, maximumFractionDigits: 1});
const dateTime = new Intl.DateTimeFormat("es-MX", {dateStyle: "short", timeStyle: "short", timeZone: "America/Mexico_City"});
let charts = [];
let navigation = 0;
const taskPreviewLimit = 100;
const taskSelectLimit = 150;
const taskSearch = byId("task-search");
const taskCollator = new Intl.Collator("es-MX");
let taskChoices = [];
let taskLabels = {};

function escape(value) {
  return String(value ?? "").replace(/[&<>"']/g, character => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[character]));
}

function format(value, type = "integer", currency) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "N/D";
  if (type === "rate") return percents.format(value);
  if (type === "amount") return amounts.format(value);
  if (type === "money") {
    if (!currency) return "N/D";
    return new Intl.NumberFormat("es-MX", {style: "currency", currency, currencyDisplay: "code"}).format(value);
  }
  if (type === "decimal") return value.toLocaleString("es-MX", {maximumFractionDigits: 2}) + "×";
  return numbers.format(value);
}

function metricValue(row, key, data) {
  return format(row[key], metrics[key][1], row.currencies?.[key] || data.currency);
}

function note(message) { return `<p class="note">${escape(message)}</p>`; }
function empty(message = "N/D · Sin datos para esta selección.") {
  return `<p class="empty">${escape(message)}</p>`;
}
function section(title, contents, description = "") {
  return `<section class="panel section"><h2>${escape(title)}</h2>${description ?
    `<p class="section-description">${escape(description)}</p>` : ""}${contents}</section>`;
}
function table(headers, rows, numeric = false) {
  if (!rows.length) return empty();
  return `<div class="table-wrap"><table${numeric ? ' class="matrix"' : ""}><thead><tr>${
    headers.map(header => `<th scope="col">${escape(header)}</th>`).join("")
  }</tr></thead><tbody>${rows.map(row => `<tr>${row.map(value => `<td>${escape(value ?? "N/D")}</td>`).join("")
  }</tr>`).join("")}</tbody></table></div>`;
}

function cards(keys, data) {
  const selection = data.effective_cut || filterState.cut;
  const previous = data.by_cut?.[data.by_cut.findIndex(row => row.label === selection) - 1];
  return `<div class="card-grid">${keys.map(key => {
    const [title, type] = metrics[key];
    const reference = data.cohort_scope?.paid_reference;
    const a = data.metrics[key], b = previous?.[key];
    const useReference = a == null && Number.isFinite(reference?.summary[key]);
    const value = metricValue(useReference ? reference.summary : data.metrics, key, data);
    let detail = "";
    if (useReference) {
      detail = `<p class="kpi-detail">Referencia · ${escape(reference.cut)}</p>`;
    } else if (typeof a === "number" && typeof b === "number" && type !== "money" && type !== "decimal") {
      const delta = type === "rate" ? (a - b) * 100 : a - b;
      const formatted = type === "rate" ? delta.toLocaleString("es-MX", {maximumFractionDigits: 1}) + " pp" : numbers.format(delta);
      const css = delta > 0 ? "positive" : delta < 0 ? "negative" : "";
      detail = `<p class="kpi-detail ${css}">${delta > 0 ? "+" : ""}${escape(formatted)} frente a ${escape(previous.label)}</p>`;
    } else if (key === "observed_payments") {
      const period = data.observed_payments;
      const dates = period?.start && period?.end ? `${period.start} a ${period.end}` :
        period?.start ? `Desde ${period.start}` : period?.end ? `Hasta ${period.end}` : "Todas las fechas";
      detail = period ? `<p class="kpi-detail">${escape(dates)} ·
        ${format(period.count)} observaciones únicas · ${format(period.ambiguous)} casos ambiguos excluidos<br>
        Base y pagos de Drive · ${period.dpd ? `${escape(period.cut)} · ${escape(period.dpd)}` : "Todos los cortes"}</p>` :
        '<p class="kpi-detail">El cruce por tramo requiere una base de cuentas del corte. Los archivos de último pago carecen de canal.</p>';
    } else if (key === "promised_observed") {
      detail = `<p class="kpi-detail">${format(data.promise_observations.amount_accounts)} de
        ${format(data.promise_observations.valid_accounts)} cuentas con PTP válido · Moneda del reporte: MXN</p>`;
    } else if (["promise_payment_observed", "promise_payment_unseen", "promise_observed_rate"].includes(key)) {
      detail = `<p class="kpi-detail">${format(data.promise_observations.eligible)} cuentas evaluables ·
        Coincidencia por monto y plazo</p>`;
    } else if (key === "observed_ticket") {
      detail = `<p class="kpi-detail">Importe observado ÷ ${format(data.observed_payments.count)} observaciones únicas</p>`;
    } else if (value === "N/D" && data.breakdown_source && ["regularized_ratio", "regularized_balance"].includes(key)) {
      detail = '<p class="kpi-detail">El Excel publica un saldo regularizado conjunto para Preventiva y 1PV.</p>';
    } else if (key === "promised" && value === "N/D" && data.breakdown_source && filterState.dpd === "Preventiva") {
      detail = '<p class="kpi-detail">Las promesas históricas de Preventiva no tienen un monto verificable en los registros del periodo.</p>';
    } else if (key === "rpc" && value === "N/D") {
      detail = '<p class="kpi-detail">Las fuentes disponibles no identifican si respondió el titular.</p>';
    } else if (value === "N/D") {
      detail = '<p class="kpi-detail">Datos insuficientes</p>';
    }
    return `<article class="panel kpi"><h2 class="kpi-label">${escape(title)}</h2>
      <strong class="kpi-value ${value === "N/D" ? "unavailable" : ["money", "amount"].includes(type) ? "kpi-money" : ""}">${escape(value)}</strong>${detail}</article>`;
  }).join("")}</div>`;
}

function plot(id, title, series) {
  if (!series.length || !series.some(dataset => dataset.values.some(value => typeof value === "number"))) return empty();
  return `<div class="plot"><canvas id="${id}" aria-label="${escape(title)}" role="img"></canvas></div>`;
}

function draw(id, labels, series, {type = "line", style = "integer", currency, horizontal = false} = {}) {
  const canvas = byId(id);
  if (!canvas || !window.Chart) return;
  const axisColor = "#52617d";
  const numericAxis = horizontal ? "x" : "y";
  charts.push(new Chart(canvas, {
    type,
    data: {labels, datasets: series.map((entry, index) => ({
      label: entry.name, data: entry.values, borderColor: colors[index % colors.length],
      backgroundColor: type === "bar" ? colors[index % colors.length] : colors[index % colors.length] + "26",
      borderRadius: 5, borderWidth: 2, tension: 0.25, pointRadius: 2, pointHoverRadius: 5,
    }))},
    options: {
      indexAxis: horizontal ? "y" : "x", responsive: true, maintainAspectRatio: false,
      animation: false, interaction: {mode: horizontal ? "nearest" : "index", intersect: false},
      plugins: {
        legend: {display: series.length > 1, position: "bottom", labels: {usePointStyle: true, boxWidth: 8, color: axisColor}},
        tooltip: {backgroundColor: "#25204f", callbacks: {label: context => `${context.dataset.label}: ${format(context.raw, style, currency)}`}},
      },
      scales: {
        [numericAxis]: {beginAtZero: true, grid: {color: "#e7edf8"},
          ticks: {color: axisColor, maxTicksLimit: 7, callback: value => format(value, style, currency)}},
        [horizontal ? "y" : "x"]: {grid: {display: false}, ticks: {color: axisColor, maxTicksLimit: 12, maxRotation: 0}},
      },
    },
  }));
}

function series(rows, keys) {
  return keys.map(key => ({name: metrics[key][0], values: rows.map(row => row[key] ?? null)}));
}
function comparison(data, keys) {
  const rows = data.by_cut || [];
  const available = data.mode === "report" && !rows.some(row => Number.isFinite(row.recovered)) ?
    keys.filter(key => key !== "recovered") : keys;
  return section("Comparativo entre cortes", table(["Indicador", ...rows.map(row => row.label)],
    rows.length ? available.map(key => [metrics[key][0], ...rows.map(row => metricValue(row, key, data))]) : [], true),
    "Cada corte representa su propia cohorte.");
}
function dimensionTable(title, rows, keys, data, description = "") {
  return section(title, table(["Grupo", ...keys.map(key => metrics[key][0])],
    (rows || []).map(row => [row.label, ...keys.map(key => metricValue(row, key, data))]), true), description);
}

function breakdownDescription(data) {
  return data.breakdown_source ?
    `Desglose según el tramo de cada cuenta en ${data.breakdown_source}, cruzado con las llamadas del Excel.` : "";
}
function funnel(data) {
  const keys = ["assigned", "worked", "contacted", "valid_ptp"];
  const values = keys.map(key => data.metrics[key]);
  const max = Math.max(...values.map(value => value || 0));
  const contents = values.some(value => typeof value === "number")
    ? `<div class="funnel">${keys.map((key, index) => `<div><div class="funnel-label"><span>${escape(metrics[key][0])}</span>
       <strong>${format(values[index])}</strong></div><div class="track"><div style="width:${
         max && values[index] ? values[index] / max * 100 : 0}%"></div></div></div>`).join("")}</div>`
    : empty();
  return section("Embudo de cobranza", contents);
}
function reportNote(data) {
  if (data.cohort_scope) return note(`Base de Drive · ${data.cohort_scope.cut}. Las llamadas de Drive y Calling se cuentan una vez por ID y se cruzan con la base por cuenta hasta el ${data.cohort_scope.through}. Los porcentajes se calculan sobre la cohorte del corte.`);
  const filtered = filterState.start || filterState.end || filterState.channel;
  if (data.effective_snapshot) return note("La base muestra el saldo informado y el estatus PAGADO del corte. El efectivo requiere registros de transacciones conciliadas.");
  if (data.mode !== "report") return "";
  if (filtered) return note("El reporte permite filtrar la actividad diaria por fecha y canal. Las cifras de cohorte quedan en N/D con estos filtros.");
  return data.notes.map(note).join("");
}

function effectiveContactNote(metrics) {
  if (!metrics.attempts) return "";
  return note(`Contacto efectivo por intención de Openbank. G, F y S se excluyen. ${format(metrics.effective_coded)} de ${format(metrics.attempts)} intentos tienen intención. El conteo de cuentas usa los identificadores disponibles.`);
}

function channelActivity(data) {
  if (!data.activity?.length) return "";
  if (!data.activity_totals?.length) {
    return section("Actividad diaria por canal", table(["Fecha", "Canal", "Enviados", "Entregados", "Leídos", "Fallidos"],
      data.activity.map(row => [row.date, row.channel, format(row.sent), format(row.delivered), format(row.read), format(row.failed)])));
  }
  const columns = ["Canal", "Mensajes", "Enviados", "Entregados", "Leídos", "Fallidos", "Clics"];
  const values = row => [row.channel, ...["messages", "sent", "delivered", "read", "failed", "clicked"].map(key => format(row[key]))];
  return section("Actividad de Correo y SMS", table(columns, data.activity_totals.map(values)) +
    `<details class="connection-details"><summary>Ver actividad por fecha</summary>
      ${table(["Fecha", ...columns], data.activity.map(row => [row.date, ...values(row)]))}</details>`,
    "Actividad del periodo. Los envíos sin identificador de cuenta se muestran por separado.");
}

function executiveView(data) {
  const rows = data.by_cut || [];
  const daily = data.daily || [];
  if (data.mode === "records" && typeof data.metrics.attempts === "number") {
    if (data.metrics.calling_tasks === undefined && !Object.entries(filterState).some(([key, value]) => !["mode", "data_source"].includes(key) && value)) {
      data.metrics.calling_tasks = data.options.task?.length || null;
      data.metrics.calling_campaigns = data.options.campaign?.length || null;
    }
    const dailySeries = series(daily, ["attempts", "worked"]);
    const campaigns = (data.by_campaign || []).filter(row => row.attempts)
      .sort((left, right) => right.attempts - left.attempts);
    const top = campaigns.slice(0, 8);
    const campaignSeries = series(top, ["attempts"]);
    const kpis = ["attempts", "worked", "calling_tasks", "calling_campaigns", "intensity",
      "contact_rate", "effective", "effective_attempts", "recovered", "payments_count"];
    view.innerHTML = effectiveContactNote(data.metrics) + cards(kpis, data) + `<div class="grid-two">
      ${section("Llamadas por día", plot("executive-daily", "Llamadas por día", dailySeries))}
      ${section("Campañas con más intentos", plot("campaign-chart", "Intentos por campaña", campaignSeries))}
      </div>` + dimensionTable("Actividad por campaña", campaigns, ["attempts", "worked", "calling_tasks", "contacted", "effective"], data) +
      (rows.length ? comparison(data, ["assigned", "worked", "contacted", "recovered"]) : "") + channelActivity(data);
    draw("executive-daily", daily.map(row => row.label), dailySeries);
    draw("campaign-chart", top.map(row => row.label), campaignSeries, {type: "bar", horizontal: true});
    return;
  }
  if (data.mode === "records" && data.metrics.payments_count) {
    const [currency, trend, paymentDays] = paymentTrend(data);
    view.innerHTML = cards(["recovered", "payments_count", "ticket", "recovery_rate", "assigned_balance",
      "regularized", "regularized_balance", "regularization_rate"], data) +
      section("Efectivo recuperado por día", plot("executive-payments", "Efectivo recuperado por día", trend)) +
      section("Detalle de pagos", '<div class="actions"><a href="#payments">Abrir Información de pagos</a></div>') + channelActivity(data);
    draw("executive-payments", paymentDays.map(row => row.label), trend, {style: "money", currency});
    return;
  }
  const compareSeries = series(rows, ["coverage", "contact_rate", "ptp_rate"]);
  const dailySeries = series(daily, ["worked", "contacted", "valid_ptp"]);
  const executiveKeys = data.effective_snapshot ? [...executive.map(key => key === "assigned_balance" ? "snapshot_balance" : key),
    "regularization_rate"] : data.mode === "report" && data.metrics.recovered == null && data.observed_payments ?
    executive.map(key => key === "recovered" ? "observed_payments" : key) :
    data.mode === "report" && data.observed_payments ? [...executive, "observed_payments"] : executive;
  view.innerHTML = reportNote(data) + cards(executiveKeys, data) + channelActivity(data) + `<div class="grid-two">${section(
    "Tasas por corte", plot("cut-chart", "Tasas por corte", compareSeries), "Cobertura, contacto y PTP válido por cohorte."
  )}${funnel(data)}</div>` + comparison(data, ["assigned", "worked", "contacted", "valid_ptp", "regularized",
    "regularization_rate", "regularized_balance", "recovered"]) +
    section("Actividad diaria de llamadas", plot("executive-daily", "Actividad diaria de llamadas", dailySeries),
      data.mode === "report" ? "Serie de la cartera actual, independiente del corte." : "") +
    dimensionTable("Resultados por tramo de mora", data.by_dpd,
      ["assigned", "worked", "contacted", "valid_ptp", "regularized", "regularization_rate"], data, breakdownDescription(data));
  draw("cut-chart", rows.map(row => row.label), compareSeries, {type: "bar", style: "rate"});
  draw("executive-daily", daily.map(row => row.label), dailySeries);
}

function botView(data) {
  const daily = data.daily || [];
  const reasons = data.reasons || [];
  const trend = series(daily, ["attempts", "contacted", "valid_ptp"]);
  const reasonSeries = [{name: data.call_observations ? "Cuentas únicas" : "Registros",
    values: reasons.slice(0, 12).map(row => row.count)}];
  const welcome = data.mode === "report"
    ? (data.welcome || []).map(row => [row.label, format(row.value, row.format, data.currency)])
    : [["Cuentas con intento", format(data.metrics.welcome_attempted)],
       ["Cuentas contactadas", format(data.metrics.welcome_contacted)],
       ["Cuentas con Welcome Call completada", format(data.metrics.welcome_completed)]];
  const callNote = data.mode === "report" ? "Cartera actual del reporte. El corte seleccionado no cambia esta serie." : "";
  const taskRows = [...(data.by_task || [])].sort((left, right) => (right.attempts || 0) - (left.attempts || 0));
  const taskTable = taskRows.length ? section("Actividad por tarea", `<div class="task-results" tabindex="0" aria-label="Tabla de tareas">
    ${table(["Tarea", "Intentos", "Gestionadas", "Contactadas"], taskRows.map(row => [row.label, format(row.attempts),
      format(row.worked), format(row.contacted)]), true)}</div>`,
    taskRows.length === taskPreviewLimit ? "Se muestran las 100 tareas con más intentos. Usa el filtro para consultar otra tarea." : "") : "";
  const availability = data.mode === "records" && data.metrics.attempts && data.metrics.contacted == null
    ? note("La selección incluye intentos sin resultado de contacto confirmado. Las cifras de contacto se muestran cuando ese dato está disponible.") : "";
  const calls = data.call_observations;
  const scope = calls ? note(`Intentos, contacto efectivo e intensidad según llamadas de Drive, del ${calls.start} al ${calls.end}. Intensidad calculada sobre ${format(calls.worked)} cuentas con al menos un intento en esos registros.`) : "";
  view.innerHTML = reportNote(data) + availability + scope + effectiveContactNote(data.metrics) + cards(bot, data) +
    `<div class="grid-two">${section("Evolución diaria", plot("daily-chart", "Evolución diaria del bot", trend), callNote)}
    ${funnel(data)}</div>` +
    section("Detalle diario de llamadas", table(["Fecha", "Intentos", "Gestionadas", "Contactadas", "Contacto efectivo", "PTP válido"],
      daily.map(row => [row.label, format(row.attempts), format(row.worked), format(row.contacted), format(row.effective), format(row.valid_ptp)]), true)) +
    channelActivity(data) +
    dimensionTable("Resultados por tramo de mora", data.by_dpd, ["assigned", "worked", "contacted", "valid_ptp", "contact_rate"], data) +
    dimensionTable("Resultados por campaña", data.by_campaign, ["attempts", "worked", "contacted", "valid_ptp", "ptp_rate"], data) +
    taskTable +
    section("Motivos de no pago", plot("reasons-chart", "Motivos de no pago", reasonSeries)) +
    section("Seguimiento de Welcome Call", table(["Indicador", "Resultado"], welcome),
      data.mode === "report" ? "Seguimiento global de las listas del 30 de noviembre y 1 de diciembre de 2026." : "") +
    comparison(data, ["assigned", "worked", "coverage", "contacted", "contact_rate", "valid_ptp", "ptp_rate"]);
  draw("daily-chart", daily.map(row => row.label), trend);
  draw("reasons-chart", reasons.slice(0, 12).map(row => row.label), reasonSeries, {type: "bar", horizontal: true});
}

function paymentTrend(data) {
  const daily = (data.reconciliation?.daily || data.daily || []).filter(row => row.payments_count);
  const currencySet = new Set(daily.map(row => row.currencies?.recovered).filter(Boolean));
  const [currency] = currencySet;
  return [currency, series(currencySet.size === 1 ? daily : [], ["recovered"]), daily];
}

const briefingPanels = {
  early: "Preventiva y 1PV",
  advanced: "Bucket 2 o más",
  intensity: "Intensidad de gestión",
};
let briefingPanel = "early";

async function addHistoricalBreakdown(data) {
  if (data.mode !== "report" || !data.by_dpd.length) return;
  let detail;
  try {
    const response = await fetch("/assets/briefing-cut-detail.json?v=6");
    if (!response.ok) return;
    detail = await response.json();
  } catch {
    return;
  }
  if (data.source_file !== detail.report || data.effective_cut !== detail.cut) return;
  const bucket = label => label.replace(/\s/g, "");
  const metricsForRow = row => {
    const {historical_contact, observed_payments, ...counts} = detail.groups[bucket(row.label)];
    const regularizedBalance = ["Preventiva", "1PV"].includes(bucket(row.label)) ? null : row.regularized_balance;
    return {...counts, contacted: historical_contact, label: row.label,
      observed_payments: paymentsMatch ? observed_payments : null,
      regularized_balance: regularizedBalance,
      regularized_ratio: Number.isFinite(regularizedBalance) && counts.assigned_balance > 0 ?
        regularizedBalance / counts.assigned_balance : null,
      coverage: counts.worked / counts.assigned,
      contact_rate: counts.worked ? historical_contact / counts.worked : null,
      ptp_rate: historical_contact ? counts.valid_ptp / historical_contact : null,
      regularization_rate: counts.regularized / counts.assigned};
  };
  const matchingGroups = data.by_dpd.every(row => {
    const published = detail.published[bucket(row.label)];
    return published && Object.entries(published)
      .every(([key, value]) => row[key === "historical_contact" ? "contacted" : key] === value);
  });
  if (!matchingGroups) return;
  const paymentsMatch = data.observed_payments && Object.entries(detail.payment_period)
    .every(([key, value]) => data.observed_payments[key] === value);
  data.by_dpd = data.by_dpd.map(metricsForRow);
  data.breakdown_source = detail.source;
  const promises = data.by_dpd.reduce((totals, row) => {
    totals.amount += row.promised_observed || 0;
    totals.amount_accounts += row.promised_accounts || 0;
    totals.valid_accounts += row.valid_ptp || 0;
    totals.eligible += row.promise_observation?.eligible || 0;
    totals.matched += row.promise_observation?.matched || 0;
    return totals;
  }, {amount: 0, amount_accounts: 0, valid_accounts: 0, eligible: 0, matched: 0});
  if (promises.amount_accounts) data.promise_observations = {...promises, start: detail.payment_period.start, end: detail.payment_period.end};
  const callMetrics = data.by_dpd.length === 1 ? data.by_dpd[0] : detail.all_calls;
  if (callMetrics?.attempts) {
    for (const key of ["attempts", "effective", "effective_coded", "effective_attempts", "intensity"]) {
      data.metrics[key] = callMetrics[key];
    }
    data.reasons = callMetrics.reasons || [];
    data.call_observations = {worked: callMetrics.observed_worked, start: detail.payment_period.start, end: detail.payment_period.end};
  }
  if (data.by_dpd.length === 1) {
    const {label, ...counts} = data.by_dpd[0];
    data.metrics = {...data.metrics, ...counts};
    data.by_cut = data.by_cut.map(row => row.label === detail.cut ? {...row, ...counts} : row);
  }
  if (!data.briefing) return;
  data.briefing.call_observations = callMetrics;
  data.briefing.groups = data.by_dpd.map(row => ({
    ...row, label: bucket(row.label), historical_contact: row.contacted, reasons: row.reasons || [],
    stage_rates: {worked: row.coverage, historical_contact: row.contacted / row.assigned,
      valid_ptp: row.valid_ptp / row.assigned, regularized: row.regularization_rate},
  }));
  if (data.briefing.groups.length === 1) {
    data.briefing.summary = {...data.briefing.summary, ...data.briefing.groups[0]};
  }
  const advancedGroups = data.briefing.groups.filter(row => ["2PV", "3PV", "WO"].includes(row.label));
  if (advancedGroups.length) {
    const assigned = advancedGroups.reduce((sum, row) => sum + row.assigned, 0);
    const regularized = advancedGroups.reduce((sum, row) => sum + row.regularized, 0);
    data.briefing.blocks = {...data.briefing.blocks,
      advanced: {...(advancedGroups.length === 1 ? advancedGroups[0] : detail.advanced_calls),
        assigned, regularized, stage_rates: {regularized: regularized / assigned}}};
  }
  data.briefing.breakdown_source = detail.source;
}

async function observationApi(path, options) {
  try {
    return await api(path, options);
  } catch (error) {
    if (error.status !== 404) throw error;
    const local = new URL(location.origin);
    local.port = "8782";
    return api(path, options, local.origin);
  }
}

async function smsApi(path, options) {
  return observationApi("/sms" + path, options);
}

function reconciliationQuery(data) {
  const query = new URLSearchParams();
  if (data.effective_cut) query.set("cut", data.effective_cut);
  if (data.source_file) query.set("report", data.source_file);
  for (const key of ["start", "end", "dpd", "channel"]) if (filterState[key]) query.set(key, filterState[key]);
  return query;
}

async function loadReconciliation(data, withDetail = false) {
  const query = reconciliationQuery(data);
  if (withDetail) query.set("detail_offset", "0");
  try {
    const result = await observationApi("/payment-observations/reconciliation?" + query);
    data.reconciliation = result;
    data.metrics = {...data.metrics, ...result.metrics,
      currencies: {...data.metrics.currencies, ...result.metrics.currencies}};
  } catch {
    data.reconciliation = null;
  }
}

async function loadObservedPaymentDays(data) {
  const observed = data.observed_payments;
  const dpd = filterState.dpd;
  if (filterState.channel || !dpd && !observed?.count) return;
  const customDates = filterState.start || filterState.end;
  const start = dpd ? (customDates ? filterState.start : data.options.date_min) : observed.start;
  const end = dpd ? (customDates ? filterState.end : data.options.date_max) : observed.end;
  const query = new URLSearchParams();
  if (start) query.set("start", start);
  if (end) query.set("end", end);
  if (dpd) {
    query.set("dpd", dpd);
    query.set("cut", data.effective_cut);
    query.set("report", data.source_file);
  }
  try {
    const result = await observationApi("/payment-observations/daily?" + query);
    if (dpd && result.dpd === dpd) {
      data.observed_payments = {...result, start, end};
      data.metrics.observed_payments = result.amount;
      data.by_dpd = data.by_dpd.map(row => row.label === dpd ? {...row, observed_payments: result.amount} : row);
    }
    if (dpd || result.count === observed.count && result.amount === observed.amount && result.ambiguous === observed.ambiguous) {
      data.observed_payment_days = result.daily;
    }
  } catch {
    data.observed_payment_days = [];
  }
}

async function refreshSmsIntensity(data, revision) {
  if (data.mode !== "report" || !data.effective_cut || filterState.channel === "CORREO" || briefingPanel !== "intensity") return;
  if (data.sms_loading) return;
  data.sms_loading = true;
  const query = new URLSearchParams({cut: data.effective_cut, report: data.source_file});
  for (const key of ["dpd", "start", "end"]) if (filterState[key]) query.set(key, filterState[key]);
  try {
    data.sms = await smsApi("/intensity?" + query);
  } catch {
    data.sms = {groups: {}, unavailable: true};
  } finally {
    data.sms_loading = false;
  }
  if (revision !== navigation || briefingPanel !== "intensity") return;
  briefingView(data);
  dashboardLayout("briefing-intensity");
  if (data.sms.sync === "running") {
    window.setTimeout(() => {
      if (revision === navigation && briefingPanel === "intensity") refreshSmsIntensity(data, revision);
    }, 15000);
  }
}

function briefingView(data) {
  const {summary, groups, first_date, last_date, blocks = {}} = data.briefing;
  const historical = data.mode === "report";
  const byLabel = new Map(groups.map(row => [row.label, row]));
  const cohort = label => byLabel.get(label) || {label};
  const early = ["Preventiva", "1PV"].map(cohort);
  const advanced = ["2PV", "3PV", "WO"].map(cohort).filter(row => !historical || row.assigned > 0);
  const selected = briefingPanel === "advanced" ? advanced : early;
  const panelData = briefingPanel === "intensity" ? summary : blocks[briefingPanel] || {};
  const dateTime = new Intl.DateTimeFormat("es-MX", {day: "numeric", month: "short", year: "numeric", timeZone: "UTC"});
  const dateLabel = date => dateTime.format(new Date(date + "T00:00:00Z"));
  const period = !historical && first_date ?
    (first_date === last_date ? dateLabel(first_date) : `${dateLabel(first_date)} – ${dateLabel(last_date)}`) : "";
  const number = value => Number.isFinite(value) ? numbers.format(Number(value.toFixed(2))) : "N/D";
  const rate = value => format(value, "rate");
  const statusOnly = historical || Boolean(data.effective_snapshot) && summary.paid == null;
  const paidKey = statusOnly ? "regularized" : "paid";
  const stages = historical ?
    [["Cuentas en cartera", "assigned"], ["Gestionadas", "worked"], ["Contactadas", "historical_contact"],
      ["PTP válido", "valid_ptp"], ["Regularizadas (PAGADO)", paidKey]] :
    [["Asignados", "assigned"], ["Conexión", "connected"], ["Contacto efectivo", "effective"],
      ["Promesas", "valid_ptp"], ["Pagaron", paidKey]];
  const money = row => metricValue(row, "recovered", data);
  const stageRate = (row, key) => row.stage_rates?.[key];
  const hourLine = row => {
    const hour = row.best_hour;
    return `<p class="brief-hour"><strong>Mejor horario</strong> ${hour ?
      `${String(hour.hour).padStart(2, "0")}:00 · ${number(hour.rate * 100)} contactos efectivos por cada 100 intentos
       (${format(hour.attempts)} intentos)${hour.eligible < hour.total ? ` · ${format(hour.eligible)} de ${format(hour.total)} intentos evaluables` : ""}`
      : historical && row.label === "Preventiva" && data.breakdown_source ?
        "Sin intentos en los registros del 6 al 30 de noviembre. Las cinco cuentas gestionadas tienen llamadas anteriores." :
        "Sin llamadas con hora e intención disponibles para esta selección"}</p>`;
  };
  const results = row => [
    historical && data.briefing.breakdown_source ?
      ["Últimos pagos observados", metricValue(row, "observed_payments", data), "Fecha real de pago · Base y pagos de Drive"] :
      ["Saldo recuperado", money(row), "Pagos conciliados"],
    ["Efectividad", rate(stageRate(row, paidKey)), "Pagaron ÷ asignados"],
    row.promise_effectiveness != null ?
      ["Efectividad de promesa", rate(row.promise_effectiveness), "Promesas cumplidas ÷ promesas válidas"] :
      ["Pago observado tras promesa", row.promise_observation ?
        rate(row.promise_observation.matched / row.promise_observation.eligible) : "Sin cruce verificable",
      row.promise_observation ?
        `${format(row.promise_observation.matched)} de ${format(row.promise_observation.eligible)} evaluables · ${format(row.promise_observation.total)} con PTP válido` :
        "Falta una promesa con fecha y monto verificables"],
  ];
  const excelMetrics = historical && Object.keys(summary).length ?
    section("Indicadores del reporte Openbank", table(["Indicador", "Resultado", "Cálculo"], [
      ["Cobertura", rate(summary.coverage), "Gestionadas ÷ cartera"],
      ["Tasa de contacto", rate(summary.contact_rate), "Contactadas ÷ gestionadas"],
      ["Tasa de PTP", rate(summary.ptp_rate), "PTP válido ÷ contactadas"],
      ["Tasa de regularización", rate(summary.regularization_rate), "Estatus PAGADO ÷ cartera"],
      ["Saldo regularizado", metricValue(summary, "regularized_balance", data), "Saldo de referencia de las cuentas PAGADO"],
      ["Recuperación de saldo", rate(summary.regularized_ratio), "Saldo regularizado ÷ saldo total"],
    ]), "El reporte compara cortes distintos. La operación diaria corresponde a la cartera actual.") : "";
  const discoveries = row => {
    const facts = [];
    if (Number.isFinite(row.effective) && Number.isFinite(row.attempts)) {
      facts.push(`${format(row.effective)} clientes con contacto efectivo en ${format(row.attempts)} intentos de llamada.`);
    }
    if (Number.isFinite(row.valid_ptp)) facts.push(`${format(row.valid_ptp)} clientes con promesa válida.`);
    if (Number.isFinite(row[paidKey])) facts.push(`${format(row[paidKey])} clientes ${statusOnly ? "con estatus PAGADO en la base" : "con pago conciliado"}.`);
    if (historical && Number.isFinite(row.historical_contact)) facts.push(`${format(row.historical_contact)} clientes con contacto registrado en el histórico.`);
    return `<div class="brief-finding"><h4>Lo que descubrimos</h4>${facts.length ?
      facts.map(fact => `<p>${escape(fact)}</p>`).join("") : "<p>N/D en esta selección.</p>"}</div>`;
  };
  const earlyCards = early.map(row => {
    const bars = stages.map(([label, key]) => {
      const percent = stageRate(row, key);
      const width = key === "assigned" && row.assigned > 0 ? 100 : Math.min(100, (percent || 0) * 100);
      return `<li><span>${label}</span><div class="brief-track" aria-hidden="true"><i style="width:${width}%"></i></div>
        <div><strong>${format(row[key])}</strong>${Number.isFinite(percent) ? `<small>${rate(percent)}</small>` : ""}</div></li>`;
    }).join("");
    return `<article class="panel section brief-report-card"><h2>${escape(row.label)}</h2><ul class="brief-stages">${bars}</ul>
      <dl class="brief-totals">${results(row).map(([label, value, context]) =>
        `<div><dt>${label}</dt><dd>${escape(value)}</dd><small>${context}</small></div>`).join("")}</dl>
      ${hourLine(row)}${discoveries(row)}</article>`;
  }).join("");

  const bucketMatrix = `<div class="table-wrap"><table class="brief-matrix"><thead><tr>
    ${["Cartera", ...stages.map(([label]) => label), ...results({}).map(([label]) => label)].map(label =>
      `<th scope="col">${label}</th>`).join("")}</tr></thead><tbody>${advanced.map(row =>
    `<tr><th scope="row">${escape(row.label)}<small>${format(row.attempts)} intentos</small></th>
      ${stages.map(([, key]) => `<td class="brief-step"><span><strong>${format(row[key])}</strong>
        <small>${key === "assigned" ? "clientes" : rate(stageRate(row, key))}</small></span></td>`).join("")}
      ${results(row).map(([, value, context]) => `<td class="brief-result" title="${escape(context)}">${escape(value)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;

  const voice = selected.map(row => {
    const reasons = row.reasons?.slice(0, 8) || [];
    return `<article class="brief-cohort"><h3>${escape(row.label)}</h3>${reasons.length ? `<ul class="brief-reasons">
      ${reasons.map(item => `<li><span>${escape(item.label)}</span><strong>${format(item.count)}</strong>
        <small>${rate(item.rate)}</small><div class="brief-track" aria-hidden="true">
        <i style="width:${item.count / reasons[0].count * 100}%"></i></div></li>`).join("")}
      </ul>` : "<p>Sin motivos registrados para esta selección.</p>"}</article>`;
  }).join("");

  const periodCalls = data.briefing.call_observations;
  const smsGroups = data.sms?.groups || {};
  const blasterGroups = data.sms?.blaster_groups || {};
  const selectedDpd = filterState.dpd?.replace(/\s/g, "");
  const allIntensityRows = selectedDpd ? [cohort(selectedDpd)] :
    [...early, {label: "Bucket 2 o más", ...(blocks.advanced || {})},
      ...groups.filter(row => !early.some(item => item.label === row.label) && !advanced.some(item => item.label === row.label))];
  const intensityRows = allIntensityRows
    .filter(row => !historical || row.assigned > 0 || smsGroups[row.label] || blasterGroups[row.label])
    .map(row => ({...row, sms: smsGroups[row.label], blaster: blasterGroups[row.label]}));
  const blasterScope = data.sms?.blaster_start ? `Blaster de AiRudder · Intentos identificados del
    ${dateLabel(data.sms.blaster_start)} al ${dateLabel(data.sms.blaster_end)}. El promedio usa las cuentas con al menos un intento de llamada en el corte y periodo.` :
    data.sms ? "Sin intentos de Blaster verificables para el corte y periodo seleccionados." : "";
  const smsStatus = data.sms?.sync === "running" ? " · Importación de SMS en curso" :
    data.sms?.sync === "partial" || data.sms?.sync === "error" ? " · Importación de SMS con incidencias" : "";
  const smsCoverage = data.sms?.expected_accounts > data.sms?.base_accounts ?
    ` La base disponible contiene ${format(data.sms.base_accounts)} de ${format(data.sms.expected_accounts)} cuentas del reporte.` : "";
  const smsScope = data.sms?.start && data.sms?.end ?
    `SMS de AiRudder · ${dateLabel(data.sms.start)} al ${dateLabel(data.sms.end)}${smsStatus}. Solo mensajes enviados y vinculados a las cuentas con intento de llamada del tramo.${smsCoverage}` :
    data.sms?.sync === "running" ? "Importación de SMS en curso. Las cifras aparecen al completar la consulta de los flujos." :
    data.sms?.unavailable ? "La conexión de SMS no está disponible." : "";
  const intensityMatrix = `<div class="table-wrap"><table class="brief-intensity"><thead><tr>
    ${["Cartera", "Llamadas al día", "Máximo en un día", "SMS", "Blaster"].map(label => `<th scope="col">${label}</th>`).join("")}
    </tr></thead><tbody>${intensityRows.map(row => `<tr><th scope="row">${escape(row.label)}<small>${
      Number.isFinite(row.daily_intensity) ? `${format(row.observed_worked ?? row.worked)} clientes marcados` :
        historical && data.breakdown_source && row.label === "Preventiva" ? "Sin intentos en el periodo" : "Sin detalle diario"}</small></th>
      <td><strong>${number(row.daily_intensity)}</strong><small>${Number.isFinite(row.managed_days) ? `${number(row.managed_days)} días gestionados por cliente` : "intentos por cliente al día"}</small></td>
      <td><strong>${format(row.daily_max)}</strong><small>intentos a un cliente</small></td>
      <td><strong>${number(row.sms?.messages === 0 && ["running", "partial", "error"].includes(data.sms?.sync) ?
        null : row.sms?.per_client ?? row.sms_intensity)}</strong><small>${row.sms ?
        `${format(row.sms.messages)} SMS · ${format(row.sms.clients)} clientes` : "Sin datos vinculados para esta selección"}</small></td>
      <td><strong>${number(row.blaster?.per_client ?? row.blaster_intensity)}</strong><small>${row.blaster ?
        `${format(row.blaster.attempts)} intentos · ${format(row.blaster.clients)} clientes` :
        row.blaster_intensity == null ? "Sin intentos verificados" : "intentos por cliente"}</small></td></tr>`).join("")}</tbody></table></div>`;

  const isIntensity = briefingPanel === "intensity";
  const highest = intensityRows.filter(row => Number.isFinite(row.daily_intensity))
    .sort((a, b) => b.daily_intensity - a.daily_intensity)[0];
  const hasContactRate = Number.isFinite(panelData.effective_attempts) && panelData.effective_coded > 0;
  const headline = isIntensity && highest
    ? [number(highest.daily_intensity), `llamadas al día por cliente en ${highest.label}.`]
    : !isIntensity && hasContactRate ?
      [number(100 * panelData.effective_attempts / panelData.effective_coded), `contactos efectivos por cada 100 intentos con intención informada.`]
      : null;
  const cohortScope = data.briefing.cohort_scope;
  const reference = statusOnly ? cohortScope?.paid_reference : null;
  const paidIndicator = (label, row, previous) => {
    const useReference = row[paidKey] == null && Number.isFinite(previous?.regularized);
    const count = useReference ? previous.regularized : row[paidKey];
    const percentage = useReference ? previous.regularization_rate : stageRate(row, paidKey);
    const value = Number.isFinite(percentage) ? `${format(count)} · ${rate(percentage)}` : format(count);
    return [label, value, useReference ? reference.cut : null];
  };
  const paymentIndicator = historical && data.observed_payments ?
    ["Últimos pagos observados", metricValue(data.metrics, "observed_payments", data)] :
    ["Saldo recuperado", money(panelData)];
  const indicators = isIntensity ? [
    ["Clientes únicos marcados", format(historical ? periodCalls?.observed_worked : summary.worked)],
    ["Intentos de llamada", format(periodCalls?.attempts ?? summary.attempts)],
    ["Llamadas al día por cliente", number(periodCalls?.daily_intensity ?? summary.daily_intensity)],
  ] : briefingPanel === "early" ? [
    ...early.map(row => paidIndicator(`Pagaron · ${row.label}`, row, reference?.groups[row.label])),
    paymentIndicator,
  ] : [
    ["Clientes asignados", format(panelData.assigned)], ["Intentos de llamada", format(panelData.attempts)],
    paidIndicator("Pagaron", panelData, reference?.advanced), paymentIndicator,
  ];

  const activity = data.activity_totals || [];
  const actions = activity.flatMap(row => Number.isFinite(row.sent) && row.sent > 0 ?
    [`${format(row.sent)} ${row.channel === "CORREO" ? "correos" : "SMS"} enviados en la selección general.`] : []);
  const actionPanel = actions.length ? `<div class="brief-actions"><h4>Lo que hicimos</h4>
    ${actions.map(item => `<p>${escape(item)}</p>`).join("")}</div>` : "";
  const cohortNote = cohortScope ? note(`${format(cohortScope.linked)} intentos vinculados al corte por ID de cuenta hasta el ${dateLabel(cohortScope.through)}.`) : "";
  const usingPaidReference = indicators.some(([, , cut]) => cut);
  const paidStatusNote = statusOnly && cohortScope && summary.regularized == null ?
    `<p class="brief-period">El corte ${escape(cohortScope.cut)} no trae estatus PAGADO. ${usingPaidReference ?
      "La referencia de pagos y sus porcentajes corresponden al corte indicado junto a cada cifra." :
      "Los pagos quedan sin confirmar."}</p>` : "";
  const observedPeriod = historical ? data.observed_payments : null;
  const recoveredNote = !isIntensity && observedPeriod?.start && observedPeriod?.end ?
    `<p class="brief-period">Pagos observados de toda la base · ${dateLabel(observedPeriod.start)} al ${dateLabel(observedPeriod.end)}.</p>` :
    !isIntensity && panelData.recovered == null && !observedPeriod ?
      '<p class="brief-period">Saldo recuperado pendiente de transacciones conciliadas con monto.</p>' : "";
  const unavailable = [
    [summary.attempts == null, "Intentos", "Requiere registros de llamada de esta fuente y periodo."],
    [summary.assigned == null, "Asignados", "Requiere la base de clientes asignados del corte."],
    [summary.recovered == null, "Saldo recuperado", "Requiere pagos conciliados con monto y moneda."],
    [summary.valid_ptp == null, "Promesas", "Requiere una promesa registrada o intención A con monto positivo y fecha válida."],
    [summary.promise_effectiveness == null, "Efectividad de promesa", "El cruce observado busca un pago del mismo monto, posterior a la llamada y hasta la fecha prometida. El cumplimiento confirmado requiere la conciliación de cada promesa."],
    [summary.sms_intensity == null || summary.blaster_intensity == null, "SMS y Blaster", "Requieren un ID común entre los envíos y las llamadas para calcular el valor por cliente."],
  ].filter(([missing]) => missing);
  const unavailablePanel = unavailable.length ? `<details class="panel section brief-unavailable"><summary>Por qué aparece N/D</summary>
    ${table(["Indicador", "Dato necesario"], unavailable.map(([, label, need]) => [label, need]))}</details>` : "";
  const earlyPanel = `<div class="brief-report-grid">${earlyCards}</div>${actionPanel}`;
  const advancedPanel = section("Embudo acumulado · Clientes únicos", bucketMatrix + hourLine(panelData),
    historical && !byLabel.has("WO") ? "Porcentajes sobre los clientes asignados. WO no figura en esta selección." :
      "Porcentajes sobre los clientes asignados.") + section("Voz del cliente", `<div class="brief-voice-grid">${voice}</div>`,
    "Cuentas únicas por motivo y porcentaje sobre las cuentas con contacto efectivo del tramo. Una cuenta puede aparecer en varios motivos.") + actionPanel;
  const intensityPanel = section("Intensidad promedio por cliente único", intensityMatrix + (smsScope ? note(smsScope) : "") + (blasterScope ? note(blasterScope) : ""),
    historical && data.breakdown_source ?
      "Llamadas de Drive del 6 al 30 de noviembre. El promedio divide los intentos entre los días con al menos una llamada por cliente." :
      "Llamadas por cliente en los días con gestión.") + section("Ejemplos de SMS enviados",
    empty("N/D · Se requieren ejemplos anonimizados para esta selección.")) + actionPanel;

  view.innerHTML = `<div class="brief-view-switch" role="group" aria-label="Vista del informe">
      ${Object.entries(briefingPanels).map(([key, label]) => `<button type="button" class="button quiet" data-brief-panel="${key}"
        aria-pressed="${briefingPanel === key}">${label}</button>`).join("")}</div>
    ${data.briefing.breakdown_source ? note(`Desglose por tramo de ${data.briefing.breakdown_source}, cruzado con el Excel. Horarios y cruces de promesas usan los registros de Drive del 6 al 30 de noviembre.`) : ""}
    ${reportNote(data)}${cohortNote}${effectiveContactNote(summary)}
    <div class="briefing"><aside class="brief-rail" aria-label="Resumen del periodo">
      <div><h2 class="brief-summary">${briefingPanels[briefingPanel]}</h2>${period ? `<p class="brief-period">${escape(period)}</p>` : ""}</div>
      <div class="brief-results"><h2>${isIntensity ? "Intensidad del periodo" :
        briefingPanel === "advanced" ? "Operación del periodo" : "Resultado del periodo"}</h2>
      <dl>${indicators.map(([label, value, cut]) => `<div><dt>${label}</dt><dd>${escape(value)}${cut ? `<br><small>Referencia · ${escape(cut)}</small>` : ""}</dd></div>`).join("")}</dl>${isIntensity ? "" : paidStatusNote}${recoveredNote}</div>
      
      ${headline ? `<div class="brief-observation"><h2>Hallazgo principal</h2><strong>${headline[0]}</strong><p>${escape(headline[1])}</p></div>` : ""}
      <div class="brief-reading"><h2>Cómo leerlo</h2><p>${isIntensity ?
        "Cliente único con al menos un intento. Llamadas al día usa los días con gestión de cada cliente." :
        "El embudo se calcula por cliente único. Efectividad es pagaron entre asignados. Efectividad de promesa es promesas cumplidas entre promesas válidas."}</p>
        ${statusOnly ? "<p>Pagaron usa el estatus PAGADO de la base. El saldo recuperado requiere pagos conciliados.</p>" : ""}
      </div></aside>
      <div class="brief-content">${isIntensity ? intensityPanel : briefingPanel === "advanced" ? advancedPanel : earlyPanel}${excelMetrics}
        ${unavailablePanel}</div></div>`;
  view.querySelectorAll("[data-brief-panel]").forEach(button => button.addEventListener("click", () => {
    briefingPanel = button.dataset.briefPanel;
    briefingView(data);
    dashboardLayout("briefing-" + briefingPanel);
    if (briefingPanel === "intensity") refreshSmsIntensity(data, navigation);
    view.querySelector('[data-brief-panel="' + briefingPanel + '"]').focus({preventScroll: true});
  }));
}

function reconciliationDetail(detail, search = "") {
  const accounts = detail?.accounts || [];
  const payments = accounts.flatMap(({account, payments}) => payments.map(row =>
    [account, row.id, row.date, format(row.amount, "money", row.currency), row.promise_id || "—"]));
  const statuses = {fulfilled: "Cumplida", broken: "Incumplida", pending: "Pendiente"};
  const promises = accounts.flatMap(({account, promises}) => promises.map(row =>
    [account, row.id, row.due, format(row.amount, "money", row.currency), statuses[row.status]]));
  const controls = detail?.total || search ? `<form class="actions" id="reconciliation-account-search">
    <label>Buscar por ID de cuenta <input name="account_search" type="search" value="${escape(search)}" maxlength="300"></label>
    <button class="button quiet" type="submit">Buscar</button></form>` : "";
  const pagination = detail?.total ? `<div class="actions">
    ${format(detail.offset + 1)}–${format(detail.offset + accounts.length)} de ${format(detail.total)} cuentas
    <button type="button" class="button quiet" data-detail-offset="${Math.max(0, detail.offset - detail.limit)}" ${detail.offset ? "" : "disabled"}>Anterior</button>
    <button type="button" class="button quiet" data-detail-offset="${detail.offset + detail.limit}" ${detail.offset + accounts.length < detail.total ? "" : "disabled"}>Siguiente</button></div>` : "";
  return controls + pagination + (accounts.length ?
    `<h3>Pagos conciliados</h3>${payments.length ? table(["Cuenta", "ID del pago", "Fecha de pago", "Monto", "ID de promesa"], payments) :
      empty("Sin pagos conciliados en estas cuentas.")}
    <h3>Promesas</h3>${promises.length ? table(["Cuenta", "ID de promesa", "Fecha prometida", "Monto prometido", "Estado"], promises) :
      empty("Sin promesas registradas en estas cuentas.")}` :
    empty(search ? "Ninguna cuenta coincide con la búsqueda." : "Sin pagos conciliados ni promesas registradas para esta selección."));
}

function bindReconciliationDetail(data, revision) {
  const panel = byId("reconciliation-detail");
  if (!panel) return;
  let search = "";
  let request = 0;
  const load = async offset => {
    const id = ++request;
    const query = reconciliationQuery(data);
    query.set("detail_offset", String(offset));
    if (search) query.set("account_search", search);
    panel.setAttribute("aria-busy", "true");
    byId("reconciliation-detail-feedback").textContent = "Cargando cuentas…";
    try {
      const result = await observationApi("/payment-observations/reconciliation?" + query);
      if (revision === navigation && id === request) {
        panel.innerHTML = reconciliationDetail(result.detail, search);
        byId("reconciliation-detail-feedback").textContent = "";
      }
    } catch (error) {
      if (revision === navigation && id === request) byId("reconciliation-detail-feedback").textContent = error.message;
    } finally {
      if (id === request) panel.setAttribute("aria-busy", "false");
    }
  };
  panel.addEventListener("submit", event => {
    event.preventDefault();
    search = event.target.elements.account_search.value.trim();
    load(0);
  });
  panel.addEventListener("click", event => {
    const button = event.target.closest("[data-detail-offset]");
    if (button) load(Number(button.dataset.detailOffset));
  });
}

function paymentsView(data) {
  const historic = data.mode === "report";
  const [currency, trend, cashDaily] = paymentTrend(data);
  const observed = historic ? data.observed_payments : null;
  const promiseObservations = historic ? data.promise_observations : null;
  const confirmedKeys = ["recovered", "recovery_rate", "fulfilled", "broken", "fulfillment_rate", "ticket"];
  const missingConfirmed = historic ? confirmedKeys.filter(key => data.metrics[key] == null) : [];
  const observedKeys = [];
  if (observed?.count) {
    data.metrics.observed_ticket = observed.amount / observed.count;
    observedKeys.push("observed_ticket");
  }
  if (promiseObservations?.amount_accounts && data.metrics.promised == null) {
    data.metrics.promised_observed = promiseObservations.amount;
    observedKeys.unshift("promised_observed");
  }
  if (promiseObservations?.eligible && data.metrics.fulfillment_rate == null) {
    data.metrics.promise_payment_observed = promiseObservations.matched;
    data.metrics.promise_payment_unseen = promiseObservations.eligible - promiseObservations.matched;
    data.metrics.promise_observed_rate = promiseObservations.matched / promiseObservations.eligible;
    observedKeys.push("promise_payment_observed", "promise_payment_unseen", "promise_observed_rate");
  }
  const historicKeys = payments.filter(key => !missingConfirmed.includes(key) &&
    (key !== "promised" || !observedKeys.includes("promised_observed")));
  const paymentDays = data.observed_payment_days || [];
  const dailyTrend = series(paymentDays, ["observed_payments"]);
  const pending = missingConfirmed.length ?
    `<details class="panel section"><summary>Indicadores pendientes de conciliación</summary>
    ${table(["Indicador", "Dato necesario"], missingConfirmed.map(key => [metrics[key][0],
      ["fulfilled", "broken", "fulfillment_rate"].includes(key) ? "Resultado confirmado de cada promesa" :
        "Detalle de transacciones conciliadas con monto"]))}</details>` : "";
  const attribution = data.attribution || [];
  const attributionTable = historic
    ? table(["Canal", "Cuentas expuestas", "Con conexión", "PAGADO ≤3 días", "Tasa asociada", "Calidad del enlace"],
      attribution.map(row => [row.channel, format(row.exposed), format(row.connected), format(row.observed),
        format(row.rate, "rate"), row.link]))
    : table(["Canal registrado", "Transacciones", "Monto recuperado"],
      attribution.map(row => [row.channel, format(row.transactions), format(row.recovered, "money", row.currency)]));
  view.innerHTML = `<section class="panel section">
      <form id="reconciliation-form" class="actions" data-direct-upload>
        <input type="file" name="file" accept=".csv,.xlsx" multiple hidden required>
        <button type="button" class="button">Importar pagos conciliados</button>
        <a href="/assets/plantilla-pagos-conciliados.csv" download>Plantilla de pagos</a>
      </form>
      <div id="reconciliation-result" role="status" aria-live="polite"></div>
    </section>` + reportNote(data) +
    (historic ? note("El saldo regularizado mide la exposición de cuentas con estatus PAGADO. La recuperación efectiva requiere transacciones conciliadas.") : "") +
    (promiseObservations ? note(`Promesas observadas en las llamadas de Drive, del ${promiseObservations.start} al ${promiseObservations.end}. Se suma un monto verificable por cuenta. Los casos sin coincidencia siguen pendientes de conciliación.`) : "") +
    cards(historic ? ["observed_payments", ...historicKeys, ...(data.metrics.payments_count != null ? ["payments_count"] : []),
      ...observedKeys, "regularized_ratio"] : ["recovered", "payments_count",
      ...payments.filter(key => key !== "recovered").map(key => key === "assigned_balance" && data.effective_snapshot ? "snapshot_balance" : key)], data) +
    (cashDaily.length ? section("Evolución de recuperación efectiva", plot("recovery-chart", "Evolución de recuperación efectiva", trend)) :
      historic ? section("Evolución de últimos pagos observados", plot("observed-payment-chart", "Últimos pagos observados por fecha", dailyTrend),
        observed?.dpd ? `Base y pagos de Drive · ${observed.cut} · ${observed.dpd}. Observaciones únicas por fecha real de pago.` :
          "Base y pagos de Drive. Suma de observaciones únicas por fecha real de pago.") : "") +
    section("Detalle por cuenta", `<p id="reconciliation-detail-feedback" role="status"></p>
      <div id="reconciliation-detail">${reconciliationDetail(data.reconciliation?.detail)}</div>`,
      "Pagos conciliados y promesas de las cuentas del corte y tramo seleccionados.") +
    (data.reconciliation?.pending ? note(`${format(data.reconciliation.pending)} promesas registradas sin resultado confirmable en esta selección.`) : "") +
    (data.reconciliation?.mixed_currency ? note("Las transacciones conciliadas tienen distintas monedas. El saldo y el importe promedio requieren una sola moneda.") : "") +
    pending +
    (cashDaily.length ? section("Recuperación por día", table(["Fecha", "Transacciones", "Monto recuperado"],
      cashDaily.map(row => [row.label, format(row.payments_count), metricValue(row, "recovered", data)]), true)) : "") +
    section(historic ? "Asociación observada de PAGADO por canal" : "Atribución de pagos por canal", attributionTable,
      historic ? "Resumen global del reporte. Mide cambios a PAGADO en los tres días posteriores al contacto." : "Canal informado en la transacción conciliada.") +
    dimensionTable("Regularización por tramo de mora", data.by_dpd,
      ["assigned_balance", "regularized", "regularized_balance", "regularization_rate",
        ...(data.breakdown_source || data.observed_payments?.dpd ? ["observed_payments"] : [])], data, data.breakdown_source ?
        breakdownDescription(data) + " El Excel publica un saldo regularizado conjunto para Preventiva y 1PV." : "") +
    comparison(data, ["assigned_balance", "recovered", "regularized", "regularized_balance", "regularization_rate"]);
  draw("recovery-chart", cashDaily.map(row => row.label), trend, {style: "money", currency});
  draw("observed-payment-chart", paymentDays.map(row => row.label), dailyTrend, {style: "money", currency: data.currency});
}

async function api(path, options, origin = "") {
  const response = await fetch(origin + "/api/v1" + path, options);
  const result = await response.json();
  if (!response.ok) {
    const error = new Error(typeof result.detail === "string" ? result.detail : "Verifica los datos ingresados.");
    error.status = response.status;
    throw error;
  }
  return result;
}

async function folderApi(path, options) {
  const bridge = new URL(location.origin);
  bridge.port = "8769";
  try {
    if (path === "/imports" || path === "/drive/sync" && options) await api("/local/sync");
    return await api(path, options);
  } catch (error) {
    if (error.status !== 404) throw error;
    return api(path, options, bridge.origin);
  }
}

function notice(message, error = false) {
  byId("feedback").innerHTML = message ? `<p class="notice ${error ? "error" : ""}">${escape(message)}</p>` : "";
}

function setChoices(element, items, placeholder, initial) {
  const value = filterState[element.name] || initial || "";
  element.replaceChildren(new Option(placeholder, ""));
  for (const [id, label] of items) element.append(new Option(label, id));
  element.value = [...element.options].some(option => option.value === value) ? value : "";
}

function updateTaskChoices() {
  const search = taskSearch.value.trim().toLocaleLowerCase("es-MX");
  const choices = [];
  const label = id => taskLabels[id] && taskLabels[id] !== id ? `${taskLabels[id]} · ${id}` : id;
  for (const id of taskChoices) {
    const name = label(id);
    if (!search || name.toLocaleLowerCase("es-MX").includes(search)) choices.push([id, name]);
    if (choices.length >= taskSelectLimit) break;
  }
  const active = filterState.task;
  if (active && taskChoices.includes(active) && !choices.some(([id]) => id === active)) {
    choices.push([active, label(active)]);
  }
  choices.sort((a, b) => taskCollator.compare(a[1], b[1]));
  setChoices(input("task"), choices, search && !choices.length ? "Sin coincidencias" : "Todas");
  input("task").disabled = !taskChoices.length;
}

function updateFilters(data) {
  taskChoices = data.options.task || [];
  taskLabels = data.options.task_names || {};
  byId("task-wrapper").hidden = !taskChoices.length;
  byId("task-search-wrapper").hidden = taskChoices.length <= taskSelectLimit;
  if (taskChoices.length <= taskSelectLimit) taskSearch.value = "";
  updateTaskChoices();
  for (const name of ["cut", "dpd", "channel"]) {
    const items = data.options[name] || [];
    const isCut = name === "cut" && data.mode === "report";
    setChoices(input(name), items.map(item => [item, item]),
      !items.length ? "No disponible" : isCut || name === "cut" && data.effective_snapshot ? "Último corte" : "Todos");
    input(name).disabled = !items.length;
  }
  for (const name of ["start", "end"]) {
    input(name).disabled = !data.options.date_min;
    input(name).value = filterState[name] || "";
  }
}

function statusText(status) {
  return ({ok: "Correcto", duplicate: "Duplicado", empty: "Sin intentos", error: "Error", SUCCESS: "Correcto",
    ERROR: "Error", FAILED: "Error"})[status] || status;
}
function statusTag(text, css) { return `<span class="status ${css}">${escape(text)}</span>`; }

async function connections() {
  const settings = await api("/settings");
  const driveAccess = settings.drive_user_connected || settings.drive_credentials_ready;
  const paymentsFolder = settings.drive_folders.find(folder =>
    folder.folder_id === "1oy3KeGpi_zw_fd5wrxVXzwDWGaQnfWJ1" || folder.name.trim().toLowerCase() === "base y pagos");
  const folders = paymentsFolder ? [paymentsFolder, ...settings.drive_folders.filter(folder => folder !== paymentsFolder)] : settings.drive_folders;
  const hasFinderPaths = folders.some(folder => folder.desktop_path);
  const oauthSetup = `
    <details id="drive-client-options" class="connection-details">
      <summary>${settings.drive_client_ready ? "Actualizar cliente OAuth" : "Configurar cliente OAuth"}</summary>
      <p class="section-description">Crea un cliente OAuth de tipo Aplicación de escritorio en
        <a href="https://console.cloud.google.com/auth/clients" target="_blank" rel="noopener noreferrer">Google Cloud</a>
        y carga el JSON que descargues.</p>
      <form class="form" id="drive-client-form">
        <label>Archivo JSON del cliente OAuth de escritorio
          <input type="file" name="file" accept=".json,application/json" required>
        </label>
        <button class="button quiet" type="submit">Guardar cliente de Google</button>
      </form>
    </details>`;
  const folderCards = folders.map(folder => `
    <article class="drive-folder" data-folder-id="${escape(folder.folder_id)}">
      <div class="folder-heading">
        <h3>${escape(folder.name)}</h3>
        <a href="${escape(folder.web_url)}"
          target="_blank" rel="noopener noreferrer">Abrir en Drive</a>
      </div>
      ${folder === paymentsFolder ? '<p class="section-description">Fuente de pagos conciliados del dashboard.</p>' : ""}
      <div class="actions">
        <button class="button quiet" type="button" data-sync="${driveAccess || !folder.desktop_path ? "drive" : "drive-desktop"}"
          data-folder="${escape(folder.folder_id)}" ${driveAccess || folder.desktop_path ? "" : "data-drive-needs-access"}>Sincronizar carpeta</button>
        ${driveAccess && folder.desktop_path ? `<button class="button quiet" type="button" data-sync="drive-desktop"
          data-folder="${escape(folder.folder_id)}">Sincronizar desde Finder</button>` : ""}
        <a href="#import-drive">Importar archivos descargados</a>
      </div>
      <div class="sync-progress" data-drive-progress role="status" aria-live="polite" hidden></div>
      <details class="connection-details">
        <summary>Editar enlace</summary>
        <form class="form" data-drive-folder-form data-previous-id="${escape(folder.folder_id)}">
          <label>Nombre<input name="name" value="${escape(folder.name)}" maxlength="100" required></label>
          <label>Enlace de Drive<input name="drive_folder" value="${escape(folder.web_url)}" maxlength="500" required></label>
          <button class="button quiet" type="submit">Actualizar enlace</button>
        </form>
      </details>
      <details class="connection-details">
        <summary>${folder.desktop_path ? "Ruta de Finder guardada" : "Configurar ruta de Finder"}</summary>
        <form class="form" data-drive-desktop="${escape(folder.folder_id)}">
          <label>Ruta en Finder<input name="folder" value="${escape(folder.desktop_path)}"
            placeholder="/Users/…/GoogleDrive-…/…" maxlength="4096"></label>
          <button class="button quiet" type="submit">Guardar ruta</button>
        </form>
      </details>
    </article>`).join("");
  return section("Google Drive", `<div id="drive-progress" class="sync-progress" role="status" aria-live="polite" hidden></div>
    ${folders.length && !hasFinderPaths && !driveAccess ? '<p class="section-description">Los enlaces están guardados. Para sincronizar archivos, configura la ruta de Finder de cada carpeta o autoriza la API de Drive.</p>' : ""}
    <div class="actions">
      <a class="button" href="https://drive.google.com/drive/shared-with-me" target="_blank" rel="noopener noreferrer">
        Abrir Compartido conmigo
      </a>
      <a href="#import-drive">Importar archivos descargados de Drive</a>
      ${driveAccess && folders.length ? '<button class="button quiet" type="button" data-sync="drive">Sincronizar todas por API</button>' : ""}
    </div>
    ${folders.length ? `<div class="drive-picker">
      <label>Carpeta guardada<select id="drive-picker">
        <option value="">Elige una carpeta</option>
        ${folders.map(folder => `<option value="${escape(folder.web_url)}">${escape(folder.name)}</option>`).join("")}
      </select></label>
      <a id="drive-picker-link" class="button quiet" target="_blank" rel="noopener noreferrer" hidden>Abrir carpeta seleccionada</a>
    </div>` : ""}
    ${folderCards ? `<div class="drive-list">${folderCards}</div>` :
    empty("Agrega el enlace de una carpeta de Drive.")}
    ${hasFinderPaths ? '<div class="actions"><button class="button" type="button" data-sync="drive-desktop">Sincronizar carpetas de Finder</button></div>' : ""}
    <p class="section-description">Para sincronizar desde Finder, inicia sesión en
      <a href="https://support.google.com/drive/answer/10838124?hl=es" target="_blank" rel="noopener noreferrer">Google Drive para escritorio</a>.
      En Finder, selecciona cada carpeta y pulsa Opción + Comando + C para copiar su ruta.</p>
    <details class="connection-details">
      <summary>Agregar otra carpeta</summary>
      <form class="form" data-drive-folder-form>
        <label>Nombre<input name="name" maxlength="100" required></label>
        <label>Enlace o ID de la carpeta
          <input name="drive_folder" placeholder="drive.google.com/drive/folders/…" maxlength="500" required>
        </label>
        <button class="button quiet" type="submit">Guardar carpeta</button>
      </form>
    </details>
    <details id="drive-api-options" class="connection-details" ${driveAccess ? "open" : ""}>
      <summary>Acceso mediante API de Google Drive</summary>
      ${driveAccess ? statusTag(settings.drive_user_connected ? "Cuenta de Google conectada" : "Cuenta de servicio configurada", "ok") : ""}
      ${oauthSetup}
      <div class="actions">
        <button class="button quiet" type="button" id="drive-login" data-client-ready="${settings.drive_client_ready}">
          ${settings.drive_user_connected ? "Cambiar cuenta de Google" : "Iniciar sesión para la API"}
        </button>
        ${settings.drive_user_connected ? '<button class="button quiet" type="button" id="drive-disconnect">Quitar acceso local</button>' : ""}
      </div>
    </details>`, "Abre Compartido conmigo y elige la cuenta de Google a la que le compartieron las carpetas. Si un enlace falla, cópialo desde esa vista y actualízalo aquí.") +
    section("Calling de AiRudder", `${statusTag(settings.calling_ready ? "Credenciales guardadas" :
      "Credenciales pendientes", settings.calling_ready ? "ok" : "")}
      <details class="connection-details" ${settings.calling_ready ? "" : "open"}>
        <summary>${settings.calling_ready ? "Actualizar credenciales" : "Configurar credenciales"}</summary>
        <form class="form" id="calling-credentials" autocomplete="off">
          <label>APPKey<input name="app_key" type="password" required maxlength="512"></label>
          <label>APPSecret<input name="app_secret" type="password" required maxlength="512"></label>
          <button class="button quiet" type="submit">Guardar credenciales</button>
        </form>
      </details>
      <form class="form" id="calling-sync" data-ready="${settings.calling_ready}">
        <details class="connection-details">
          <summary>Identificación de cuentas</summary>
          <label>Campo alternativo cuando falta case_id<select name="account_field">
            <option value="">Sin campo alternativo</option><option>Comments</option><option>ExtraA</option><option>ExtraB</option><option>ExtraC</option>
          </select></label>
        </details>
        <button class="button" type="submit">Sincronizar todas las tareas</button>
      </form><div id="calling-result" role="status" aria-live="polite"></div>`,
      "Importa las tareas estándar y de Workflow disponibles para las credenciales de Openbank. En el dashboard puedes filtrar por campaña o tarea.") +
    section("SMS de AiRudder", `<div class="actions"><button class="button" id="sms-sync" type="button"
      ${settings.calling_ready ? "" : "disabled"}>Sincronizar SMS por cuenta</button></div>
      <div id="sms-sync-status" role="status" aria-live="polite"></div>`,
      "Importa los mensajes de los flujos identificados en la carpeta SMS de Drive. Los mensajes se vinculan por ID de cuenta.") +
    section("Carpeta local", `<form class="form" id="local-folder-form">
      <label>Ruta de la carpeta local<input name="folder" value="${escape(settings.local_folder || settings.inbox)}"
        maxlength="4096" required></label>
      <button class="button quiet" type="submit">Guardar ruta</button>
    </form><div class="actions"><button class="button" type="button" data-sync="local">Sincronizar carpeta local</button></div>
    <div id="local-progress" class="sync-progress" role="status" aria-live="polite" hidden></div>`,
    "En Finder, selecciona una carpeta y pulsa Opción + Comando + C para copiar su ruta. Pégala aquí y guárdala antes de sincronizar.") +
    section("Carga directa", '<div class="actions"><a href="#import">Ir a Importación de archivos</a></div>',
      "Selecciona un archivo de tu Mac para importarlo.");
}
function formatSpecs() {
  return table(["Hoja o archivo", "Identificador", "Campos para calcular indicadores"], [
    ["Asignaciones", "id_asignacion", "saldo_asignado, moneda"],
    ["Llamadas", "id_llamada", "contactada, rpc, intencion, hora_llamada, motivo_no_pago, es_welcome_call, welcome_completada"],
    ["Mensajes", "id_mensaje", "canal (SMS o Blaster), fecha, tramo_mora"],
    ["Promesas", "id_promesa", "valida, monto_prometido, moneda, estado"],
    ["Pagos", "id_pago", "monto_recuperado, moneda, canal"],
    ["Regularizaciones", "id_regularizacion", "saldo_regularizado, moneda"],
  ]);
}
function importView() {
  const fromDrive = location.hash === "#import-drive";
  return section("Pagos conciliados de Openbank", `<form id="reconciliation-form" class="form">
    <label>Archivos de pagos y resultados de promesas<input type="file" name="file" accept=".csv,.xlsx" multiple required></label>
    <button type="submit" class="button">Importar conciliación</button>
    </form><div id="reconciliation-result" role="status" aria-live="polite"></div>
    <details class="connection-details"><summary>Formato y reglas</summary>
      <p>Para Excel, usa las hojas Pagos y Promesas. En CSV, carga cada tabla por separado. Usa AAAA-MM-DD y montos sin separador de miles.</p>
      <p>Estados de pago: conciliado, pendiente o revertido. Para revertir, conserva el mismo ID del pago. Estados de promesa: cumplida, incumplida o pendiente.</p>
      <p>Incluye id_promesa en Pagos para vincular el movimiento. Incluye fecha_promesa en Promesas para comprobar si los pagos conciliados cubrieron el importe a tiempo. Los casos sin un resultado sustentado siguen pendientes.</p>
      <p>El corte, tramo y canal son opcionales. Si falta el corte, se usa la cuenta de la base correspondiente al corte del reporte.</p>
      <div class="actions"><a href="/assets/plantilla-pagos-conciliados.csv" download>Plantilla de pagos</a>
      <a href="/assets/plantilla-promesas-conciliadas.csv" download>Plantilla de promesas</a></div>
    </details>`, "Carga el archivo oficial de Openbank para calcular el efectivo recuperado y confirmar resultados de promesas.") +
    section("Importar archivos", `<form id="import-form" class="form">
    <label>Origen de los archivos<select name="source">
      <option value="manual">Archivos locales</option>
      <option value="drive" ${fromDrive ? "selected" : ""}>Google Drive</option>
    </select></label><label>Archivos Excel, CSV, GZIP o JSON
    <input type="file" name="file" accept=".xlsx,.csv,.gz,.json" multiple required></label>
    <button type="submit" class="button">Importar</button></form>
    <div id="import-progress" class="sync-progress" role="status" aria-live="polite" hidden>
      <progress aria-label="Progreso de importación"></progress><p></p>
    </div><div id="import-result"></div>`,
    "Selecciona archivos .xlsx, .csv, .csv.gz o .json del mismo origen.") +
    section("Formato de registros", formatSpecs(), "Incluye cuenta_id en cada fila. Para habilitar filtros, añade fecha, corte, campaña, cartera, tramo_mora o canal.");
}

async function importReconciliation(event, revision) {
  event.preventDefault();
  const form = event.currentTarget;
  const files = [...form.elements.file.files];
  if (!files.length) return;
  const button = form.querySelector("button");
  const output = byId("reconciliation-result");
  form.elements.file.disabled = button.disabled = true;
  const results = [];
  try {
    for (const file of files) {
      if (revision === navigation) output.textContent = `Importando ${file.name} · ${results.length} de ${files.length}`;
      const body = new FormData();
      body.set("file", file);
      try {
        results.push(await observationApi("/payment-observations/reconciliation/import", {method: "POST", body}));
      } catch (error) {
        results.push({filename: file.name, status: "error", detail: error.message});
      }
    }
    if (revision !== navigation) return;
    const report = table(["Archivo", "Estado", "Registros actualizados", "Detalle"], results.map(row =>
      [row.filename, statusText(row.status), format(row.rows), row.detail]));
    if (form.hasAttribute("data-direct-upload") && results.some(row => row.status === "ok" || row.status === "duplicate")) {
      const refreshRevision = navigation + 1;
      await render("Carga terminada. Información de pagos se volvió a consultar con los filtros seleccionados.");
      if (navigation === refreshRevision && pageName() === "payments") {
        const refreshedOutput = byId("reconciliation-result");
        if (refreshedOutput) refreshedOutput.innerHTML = report;
      }
    } else {
      output.innerHTML = report + (form.hasAttribute("data-direct-upload") ? "" :
        '<div class="actions"><a href="#payments">Ver Información de pagos</a></div>');
      if (results.every(row => row.status !== "error")) form.reset();
    }
  } finally {
    form.elements.file.disabled = button.disabled = false;
  }
}

async function importSelectedFiles(event, revision) {
  event.preventDefault();
  const form = event.currentTarget;
  const fileInput = form.elements.file;
  const origin = form.elements.source;
  const source = origin.value;
  const files = [...fileInput.files];
  if (!files.length) return;
  const button = form.querySelector('button[type="submit"]');
  const progress = byId("import-progress");
  const bar = progress.querySelector("progress");
  const status = progress.querySelector("p");
  const output = byId("import-result");
  const results = [];
  button.disabled = fileInput.disabled = origin.disabled = true;
  notice("");
  output.replaceChildren();
  progress.hidden = false;
  bar.max = files.length;
  bar.value = 0;
  try {
    for (const file of files) {
      status.textContent = `${format(results.length)} de ${format(files.length)} archivos procesados · Importando ${file.name}`;
      const payload = new FormData();
      payload.set("file", file);
      payload.set("source", source);
      try {
        results.push(await folderApi("/imports", {method: "POST", body: payload}));
      } catch (error) {
        results.push({filename: file.name, status: "error", detail: error.message});
      }
      bar.value = results.length;
    }
    if (navigation !== revision) return;
    const imported = results.filter(result => result.status === "ok").length;
    const duplicates = results.filter(result => result.status === "duplicate").length;
    const errors = results.length - imported - duplicates;
    status.textContent = `${format(results.length)} de ${format(files.length)} archivos procesados · ${format(imported)} importados · ${format(duplicates)} duplicados · ${format(errors)} errores`;
    output.innerHTML = table(["Archivo", "Estado", "Registros", "Detalle"], results.map(result =>
      [result.filename, statusText(result.status), format(result.rows), result.detail]));
    const sheets = results.flatMap(result => (result.sheets || []).map(row =>
      [result.filename, row.sheet, row.note || row.kind || "Sin formato reconocido", format(row.rows)]));
    if (sheets.length) {
      output.insertAdjacentHTML("beforeend", `<details class="connection-details" ${files.length === 1 ? "open" : ""}>
        <summary>Hojas revisadas</summary>${table(["Archivo", "Hoja", "Tipo", "Filas"], sheets)}</details>`);
    }
    if (!errors) fileInput.value = "";
    if (imported || duplicates) {
      const link = source === "drive" ? '<a href="#payments" id="drive-payments">Ver Información de pagos</a>' : '<a href="#dashboard">Ver Dashboard</a>';
      output.insertAdjacentHTML("beforeend", `<div class="actions">${link}</div>`);
    }
  } finally {
    button.disabled = fileInput.disabled = origin.disabled = false;
  }
}

async function historyView() {
  const result = await api("/history");
  const campaignKinds = {welcome: "Welcome Call", quita: "Quita", degradation: "Resumen de degradación"};
  const extra = result.auxiliary || [];
  const lists = extra.filter(row => Object.hasOwn(campaignKinds, row.sheets[0]?.kind));
  const auxiliary = lists.length ? section("Listas y resúmenes de Openbank",
    table(["Archivo", "Fuente", "Tipo", "Contenido"], lists.map(row => {
      const kind = row.sheets[0]?.kind;
      const unit = kind === "degradation" ? "filas de resumen" : "cuentas en la lista";
      return [row.filename, sourceNames[row.source], campaignKinds[kind], `${format(row.rows)} ${unit}`];
    }))) : "";
  const dispatches = extra.filter(row => row.sheets[0]?.dispatch);
  const dispatchRoutes = {main: "Principal", broken_promise: "Promesa incumplida", ptp_today: "Promesa de hoy"};
  const dispatchStates = {accepted: "Aceptado", rejected: "Rechazado", reserved_before_api: "Reservado"};
  const dispatchTable = dispatches.length ? section("Despachos de Quita",
    table(["Fecha", "Ruta", "Estado", "Previstos", "Aceptados", "Duplicados", "Errores", "Archivo"], dispatches.map(row => {
      const data = row.sheets[0].dispatch;
      return [data.date, dispatchRoutes[data.route] || `Reserva · ${format(data.plannedRoutes)} rutas`,
        dispatchStates[data.status], ...["expected", "accepted", "duplicates", "errorCount"].map(key => format(data[key])), row.filename];
    }))) : "";
  return auxiliary + dispatchTable + section("Cargas de la aplicación", table(["Momento", "Fuente", "Archivo", "Estado", "Registros", "Detalle"],
    result.imports.map(row => [dateTime.format(new Date(row.occurred)), sourceNames[row.source], row.filename,
      statusText(row.status), row.rows == null ? "N/D" : format(row.rows), row.detail])),
    "Últimas 200 operaciones registradas.") +
    section("Hojas revisadas en el reporte", table(["Hoja", "Filas con datos", "Uso"],
      result.report_sheets.map(row => [row.sheet, format(row.rows), row.note]))) +
    section("Actualizaciones del reporte de origen", table(["Inicio", "Fin", "Estado", "Archivo base"],
      result.report_history.map(row => [row.started.replace("T", " "), row.finished?.replace("T", " "), statusText(row.status), row.file])),
      "Marcas de tiempo conservadas como aparecen en el archivo.");
}
async function settingsView() {
  const settings = await api("/settings");
  return section("Configuración local", table(["Ajuste", "Valor"], [
    ["Zona horaria", settings.timezone], ["Carpeta de importación", settings.local_folder || settings.inbox],
    ["Google Drive", settings.drive_folders.map(folder => folder.name).join(", ") || "Sin carpetas configuradas"],
    ["Cuenta de Google", settings.drive_user_connected ? "Cuenta conectada" : settings.drive_credentials_ready
      ? "Cuenta de servicio configurada" : "Pendiente"],
    ["Calling de AiRudder", settings.calling_ready ? "Credenciales guardadas" : "Pendiente"],
  ])) + section("Reglas de cálculo", table(["Indicador", "Cálculo"], [
    ["Cobertura", "Cuentas asignadas con gestión ÷ cuentas asignadas."],
    ["Contactabilidad", "Cuentas únicas contactadas ÷ cuentas gestionadas."],
    ["RPC", "Cuentas únicas con contacto con titular confirmado."],
    ["Contacto efectivo", "Cuentas con al menos un intento de intención informada distinta de G, F y S."],
    ["PTP válido", "En el reporte, intención A, monto positivo y fecha válida. En cargas normalizadas, campo valida confirmado."],
    ["Tasa de PTP", "Cuentas contactadas con PTP válido ÷ cuentas contactadas."],
    ["Intensidad", "Intentos de llamada ÷ cuentas gestionadas."],
    ["Regularización", "Cuentas de la cartera con estatus PAGADO en el histórico o regularización informada en cargas nuevas."],
    ["Tasa de recuperación efectiva", "Efectivo conciliado ÷ saldo asignado de la misma población y moneda."],
    ["Cumplimiento", "Promesas cumplidas ÷ promesas con resultado cerrado."],
    ["Ticket promedio", "Efectivo conciliado ÷ número de transacciones."],
  ])) + section("API local", '<div class="actions"><a href="/docs" target="_blank" rel="noopener">Ver documentación de la API</a></div>');
}

function bindActions(page, revision) {
  if (page === "import") {
    byId("import-form").addEventListener("submit", event => importSelectedFiles(event, revision));
  }
  if (page === "import" || page === "payments") {
    const form = byId("reconciliation-form");
    form.addEventListener("submit", event => importReconciliation(event, revision));
    if (form.hasAttribute("data-direct-upload")) {
      form.querySelector("button").addEventListener("click", () => form.elements.file.click());
      form.elements.file.addEventListener("change", () => form.requestSubmit());
    }
  }
  if (page === "connections") {
    byId("drive-client-form")?.addEventListener("submit", event => {
      submitConnection(event, revision, "/drive/client", {method: "POST", body: new FormData(event.currentTarget)},
        () => render("Cliente de Google guardado. Ya puedes iniciar sesión."));
    });
    byId("drive-login").addEventListener("click", async event => {
      const button = event.currentTarget;
      if (button.dataset.clientReady !== "true") {
        byId("drive-client-options").open = true;
        byId("drive-client-form").elements.file.focus();
        notice("Guarda primero el JSON del cliente OAuth de escritorio de Google Cloud.");
        return;
      }
      button.disabled = true;
      try {
        const {url} = await api("/drive/start", {method: "POST"});
        if (navigation === revision) location.assign(url);
      } catch (error) {
        if (navigation === revision) notice(error.message, true);
      } finally {
        button.disabled = false;
      }
    });
    byId("drive-disconnect")?.addEventListener("click", async event => {
      const button = event.currentTarget;
      button.disabled = true;
      try {
        await api("/drive/session", {method: "DELETE"});
        if (navigation === revision) await render("Se quitó la autorización de Google guardada en este Mac.");
      } catch (error) {
        if (navigation === revision) notice(error.message, true);
      } finally {
        button.disabled = false;
      }
    });
    byId("calling-credentials").addEventListener("submit", event => {
      const fields = Object.fromEntries(new FormData(event.currentTarget));
      event.currentTarget.reset();
      submitConnection(event, revision, "/calling/credentials", jsonRequest("PUT", fields),
        () => render("Credenciales de Calling guardadas."));
    });
    const callingForm = byId("calling-sync");
    callingForm.addEventListener("submit", async event => {
      event.preventDefault();
      if (callingForm.dataset.ready !== "true") {
        byId("calling-credentials").closest("details").open = true;
        byId("calling-credentials").elements.app_key.focus();
        notice("Guarda primero APPKey y APPSecret de Openbank.");
        return;
      }
      const button = callingForm.querySelector("button");
      button.disabled = true;
      const fields = Object.fromEntries(new FormData(callingForm));
      try {
        const result = await api("/calling/sync", jsonRequest("POST", fields));
        if (revision === navigation) showCallingStatus(result, revision);
      } catch (error) {
        if (revision === navigation) {
          notice(error.message, true);
          button.disabled = false;
        }
      }
    });
    if (callingForm.dataset.ready === "true") refreshCallingStatus(revision);
    const smsButton = byId("sms-sync");
    const showSmsStatus = async (start = false) => {
      if (revision !== navigation) return;
      if (start) smsButton.disabled = true;
      try {
        const result = await smsApi("/sync", start ? jsonRequest("POST", {}) : undefined);
        if (revision !== navigation) return;
        const running = result.status === "running";
        smsButton.disabled = running || callingForm.dataset.ready !== "true";
        const title = ({running: "Sincronizando SMS", done: "Sincronización terminada", partial: "Sincronización con incidencias",
          error: "No se pudo sincronizar", idle: "Lista para sincronizar"})[result.status];
        const progress = result.total ? `<progress aria-label="Progreso de SMS" max="${result.total}" value="${result.done}"></progress>` :
          running ? '<progress aria-label="Progreso de SMS"></progress>' : "";
        byId("sms-sync-status").innerHTML = `<div class="sync-progress"><strong>${title}</strong>${progress}
          <p>${format(result.done)} de ${format(result.total)} flujos · ${format(result.errors)} incidencias
          ${running ? "" : ` · ${format(result.messages)} SMS guardados`}</p>
          ${result.last_error ? note(result.last_error) : ""}</div>`;
        if (running) window.setTimeout(showSmsStatus, 3000);
      } catch (error) {
        if (revision !== navigation) return;
        smsButton.disabled = callingForm.dataset.ready !== "true";
        byId("sms-sync-status").innerHTML = note(error.message);
      }
    };
    smsButton.addEventListener("click", () => showSmsStatus(true));
    showSmsStatus();
    const drivePicker = byId("drive-picker");
    drivePicker?.addEventListener("change", () => {
      const link = byId("drive-picker-link");
      if (drivePicker.value) {
        link.href = drivePicker.value;
        link.hidden = false;
      } else {
        link.removeAttribute("href");
        link.hidden = true;
      }
    });
    for (const form of view.querySelectorAll("[data-drive-folder-form]")) {
      form.addEventListener("submit", event => {
        const fields = Object.fromEntries(new FormData(form));
        if (form.dataset.previousId) fields.previous_id = form.dataset.previousId;
        submitConnection(event, revision, "/drive/folders", jsonRequest("PUT", fields),
          () => render("Carpeta de Google Drive guardada."));
      });
    }
    for (const form of view.querySelectorAll("[data-drive-desktop]")) {
      form.addEventListener("submit", event => {
        const folder = form.elements.folder.value;
        const values = {folder, folder_id: form.dataset.driveDesktop};
        submitConnection(event, revision, "/drive/desktop", jsonRequest("PUT", values),
          () => render(folder ? "Ruta de Finder guardada." : "Se quitó la ruta de Finder."));
      });
    }
    const localForm = byId("local-folder-form");
    localForm.addEventListener("submit", async event => {
      event.preventDefault();
      const button = localForm.querySelector('button[type="submit"]');
      button.disabled = true;
      try {
        const result = await folderApi("/local/settings", jsonRequest("PUT", {folder: localForm.elements.folder.value}));
        if (revision === navigation) {
          localForm.elements.folder.value = result.local_folder;
          notice("Ruta de la carpeta local guardada.");
        }
      } catch (error) {
        if (revision === navigation) notice(error.message, true);
      } finally {
        button.disabled = false;
      }
    });
    for (const button of view.querySelectorAll("[data-sync]")) {
      button.addEventListener("click", () => startFolderProgress(button, revision));
    }
    refreshFolderProgress("drive", revision, true);
    refreshFolderProgress("local", revision, true);
  }
}

async function startFolderProgress(button, revision) {
  const source = button.dataset.sync;
  const group = source === "local" ? "local" : "drive";
  const folderId = button.dataset.folder;
  const card = button.closest(".drive-folder");
  const panel = card?.querySelector("[data-drive-progress]") || byId(group + "-progress");
  panel.hidden = false;
  if (button.hasAttribute("data-drive-needs-access")) {
    byId("drive-api-options").open = true;
    panel.textContent = "Para sincronizar, inicia sesión en Acceso mediante API de Google Drive o guarda la ruta de Finder de esta carpeta.";
    panel.dataset.needsAccess = "true";
    return;
  }
  setSyncButtons(group, true);
  panel.innerHTML = '<strong>Iniciando sincronización…</strong><progress data-sync-starting aria-label="Iniciando sincronización"></progress>';
  notice("");
  try {
    const result = group === "local" ? await folderApi("/local/sync", {method: "POST"}) :
      await folderApi("/drive/sync", jsonRequest("POST", {source, folder_id: folderId}));
    if (revision === navigation) showFolderProgress(group, result, revision);
  } catch (error) {
    if (revision !== navigation) return;
    panel.textContent = error.message;
    setSyncButtons(group, false);
  }
}

async function refreshFolderProgress(group, revision, initial = false) {
  if (revision !== navigation) return;
  try {
    const result = await folderApi("/" + group + "/sync");
    if (revision !== navigation) return;
    if (group === "local" && initial && result.local_folder) {
      const input = byId("local-folder-form").elements.folder;
      if (input.value === input.defaultValue) input.value = result.local_folder;
    }
    const panels = group === "drive" ? "#drive-progress, [data-drive-progress]" : "#local-progress";
    if (initial && [...view.querySelectorAll(panels)].some(panel => panel.querySelector("[data-sync-starting]"))) return;
    showFolderProgress(group, result, revision);
  } catch (error) {
    if (revision === navigation && error.status !== 404) notice(error.message, true);
  }
}

function setSyncButtons(group, disabled) {
  const selector = group === "local" ? '[data-sync="local"]' : '[data-sync="drive"],[data-sync="drive-desktop"]';
  for (const button of view.querySelectorAll(selector)) {
    button.disabled = disabled;
  }
}

function showFolderProgress(group, result, revision) {
  const {status, folders_total, folders_done, files_total, files_done, folder} = result;
  const running = status === "running";
  setSyncButtons(group, running);
  if (group === "drive") showDriveFolders(result.folders || {});
  const panel = byId(group + "-progress");
  panel.hidden = status === "idle";
  if (panel.hidden) return;
  const completed = folders_done + (folder && files_total > 0 ? files_done / files_total : 0);
  const value = !running || files_total != null || folders_done ? ` value="${completed}"` : "";
  const files = files_total == null ? (running ? "Buscando archivos…" : "No se pudo listar la carpeta.") :
    `${format(files_done)} de ${format(files_total)} archivos procesados`;
  const summary = group === "local" ? files : `${format(folders_done)} de ${format(folders_total)} carpetas revisadas`;
  const current = folder && group === "drive" ? `${folder} · ${files}` : "";
  const totals = `${format(result.imported)} importados · ${format(result.duplicates)} duplicados · ${format(result.errors)} errores`;
  const label = group === "local" ? "carpeta local" : "Google Drive";
  const title = running ? `Sincronizando ${label}` : status === "partial" ? "Sincronización terminada con incidencias" : "Sincronización terminada";
  panel.innerHTML = `<strong>${title}</strong><progress aria-label="Progreso de ${label}" max="${folders_total || 1}"${value}></progress>
    <p>${escape(summary)}${current ? " · " + escape(current) : ""}</p><p>${escape(totals)}</p>
    ${running ? "" : '<a href="#history">Ver historial de sincronizaciones</a>'}`;
  if (running) window.setTimeout(() => refreshFolderProgress(group, revision), 1200);
}

function showDriveFolders(progress) {
  for (const card of view.querySelectorAll(".drive-folder")) {
    const panel = card.querySelector("[data-drive-progress]");
    const state = Object.hasOwn(progress, card.dataset.folderId) ? progress[card.dataset.folderId] : null;
    if (!state || panel.dataset.needsAccess) continue;
    const {status, files_total, files_done, imported, duplicates, errors, last_error} = state;
    const title = {queued: "En cola", running: "Sincronizando", done: "Sincronización terminada",
      partial: "Sincronización terminada con incidencias"}[status];
    const fileCount = files_total != null ? `${format(files_done)} de ${format(files_total)} archivos procesados` :
      status === "running" ? "Listando archivos…" : "";
    const value = status === "running" && files_total == null ? "" :
      ` value="${files_total > 0 ? files_done : Number(status === "done")}"`;
    panel.hidden = false;
    panel.innerHTML = `<strong>${title}</strong><progress aria-label="Progreso de ${escape(card.querySelector("h3").textContent)}"
      max="${files_total || 1}"${value}></progress>${fileCount ? `<p>${fileCount}</p>` : ""}
      <p>${format(imported)} importados · ${format(duplicates)} duplicados · ${format(errors)} errores</p>
      ${last_error ? `<p>${escape(last_error)}</p>` : ""}`;
  }
}

async function refreshCallingStatus(revision) {
  if (revision !== navigation) return;
  try {
    const result = await api("/calling/sync");
    if (result.status === "running" && result.total_tasks === undefined) {
      try {
        const response = await fetch("/assets/calling-inventory.json", {cache: "no-store"});
        if (response.ok) {
          const sample = await response.json();
          if (Date.now() - Date.parse(sample.sampled_at) < 20 * 60 * 1000 &&
              result.tasks >= sample.processed_at_sample && result.tasks <= sample.total) {
            result.legacy_inventory = sample;
          }
        }
      } catch {
        // The previous server still reports processed tasks if an inventory is unavailable.
      }
    }
    if (revision === navigation) showCallingStatus(result, revision);
  } catch (error) {
    if (revision === navigation) {
      notice(error.message, true);
      byId("calling-sync").querySelector("button").disabled = false;
    }
  }
}

function showCallingStatus(result, revision) {
  const status = result.status;
  byId("calling-sync").querySelector("button").disabled = status === "running";
  const panel = byId("calling-result");
  if (status === "idle") {
    panel.replaceChildren();
    return;
  }
  const inventory = result.legacy_inventory;
  const planned = typeof result.total_tasks === "number";
  const estimated = !planned && inventory && !inventory.listing_errors;
  const total = planned ? result.total_tasks : estimated ? inventory.total : null;
  const discovered = result.total_tasks ?? inventory?.total ?? result.detected_tasks;
  const running = status === "running";
  const listing = running && result.total_tasks === null;
  const count = total == null ? `${format(result.tasks)} tareas revisadas` :
    `${format(result.tasks)} de ${format(total)} tareas revisadas`;
  const rate = total > 0 ? Math.floor(result.tasks / total * 100) : null;
  const remaining = total == null ? (discovered > 0 ? `${format(discovered)} tareas detectadas` : "Total pendiente de confirmar") :
    `${format(Math.max(0, total - result.tasks))} pendientes${rate == null ? "" :
      ` · ${rate}%${estimated ? " estimado" : result.inventory_partial ? " de las detectadas" : ""}`}`;
  const counts = `${format(result.saved)} intentos nuevos o actualizados · ${format(result.errors)} errores registrados`;
  const title = ({running: listing ? "Detectando tareas de Calling" : "Sincronizando Calling", done: "Sincronización terminada",
    partial: "Sincronización con incidencias", error: "No se pudo completar la sincronización"})[status];
  const bar = total > 0 ? `<progress aria-label="Progreso de Calling" max="${total}" value="${result.tasks}"></progress>` :
    running ? '<progress aria-label="Progreso de Calling"></progress>' : "";
  const current = result.current_task ? [result.current_campaign, result.current_task].filter(Boolean).join(" · ") : "";
  const caveat = result.inventory_partial || inventory?.listing_errors ? "AiRudder devolvió un listado incompleto. Podría haber más tareas." :
    estimated ? "Estimación basada en las tareas visibles al consultar AiRudder." : "";
  panel.innerHTML = `<div class="sync-progress"><strong>${escape(title)}</strong>
    ${bar}<p>${escape(count)} · ${escape(remaining)}</p><p>${escape(counts)}</p>
    ${current ? `<p>En curso · ${escape(current)}</p>` : ""}${caveat ? `<p>${escape(caveat)}</p>` : ""}</div>`;
  if (running) {
    panel.insertAdjacentHTML("beforeend", '<p class="section-description">La sincronización continúa aunque recargues o cierres esta pestaña.</p>');
    window.setTimeout(() => refreshCallingStatus(revision), 1500);
    return;
  }
  panel.insertAdjacentHTML("beforeend", '<div class="actions"><a href="#dashboard" id="calling-dashboard">Ver dashboard</a><a href="#history">Ver historial</a></div>');
}

function jsonRequest(method, body) {
  return {method, headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)};
}

async function submitConnection(event, revision, path, options, onSuccess, pendingMessage = "") {
  event.preventDefault();
  const button = event.currentTarget.querySelector('button[type="submit"]');
  button.disabled = true;
  notice(pendingMessage);
  try {
    const result = await api(path, options);
    if (navigation === revision) await onSuccess(result);
  } catch (error) {
    if (navigation === revision) notice(error.message, true);
  } finally {
    button.disabled = false;
  }
}

function pageName() {
  const key = location.hash.slice(1);
  if (key === "import-drive") return "import";
  return Object.hasOwn(pages, key) ? key : "dashboard";
}

async function render(message = "") {
  const revision = ++navigation;
  const page = pageName();
  const analytic = ["dashboard", "bot", "payments", "briefing"].includes(page);
  const [title, description] = pages[page];
  byId("page-title").textContent = title;
  byId("page-description").textContent = description;
  for (const link of byId("nav").querySelectorAll("a")) {
    if (link.hash === "#" + page) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  notice(message);
  filters.hidden = !analytic;
  view.setAttribute("aria-busy", "true");
  for (const chart of charts) chart.destroy();
  charts = [];
  view.innerHTML = '<p class="panel empty">Cargando datos…</p>';
  try {
    if (analytic) {
      const query = new URLSearchParams(Object.entries(filterState).filter(([, value]) => value));
      query.set("task_limit", String(taskPreviewLimit));
      if (page === "briefing") query.set("briefing", "true");
      const data = await loadDashboard(query);
      if (data.mode === "report") await addHistoricalBreakdown(data);
      if (data.mode === "report" && ["dashboard", "payments"].includes(page)) await loadReconciliation(data, page === "payments");
      if (page === "payments" && data.mode === "report") await loadObservedPaymentDays(data);
      if (navigation !== revision) return;
      updateFilters(data);
      if (data.has_data === false) {
        view.innerHTML = data.cloud_preview ?
          section("Vista previa privada", empty("La base de Openbank está en tu Mac."), "Esta instancia de Cloud Run contiene únicamente la aplicación.") :
          section("Datos unificados", '<div class="actions"><a href="#connections">Ir a Centro de conexiones</a></div>',
            "Todavía no hay registros importados.");
      } else {
        ({dashboard: executiveView, bot: botView, payments: paymentsView, briefing: briefingView})[page](data);
        if (page === "briefing" && briefingPanel === "intensity") refreshSmsIntensity(data, revision);
        if (page === "payments") {
          bindActions(page, revision);
          bindReconciliationDetail(data, revision);
        }
      }
    } else {
      const contents = await ({connections, import: importView, history: historyView, settings: settingsView})[page]();
      if (navigation !== revision) return;
      view.innerHTML = contents;
      bindActions(page, revision);
    }
    dashboardLayout(page === "briefing" ? "briefing-" + briefingPanel : page);
  } catch (error) {
    if (navigation !== revision) return;
    notice(error.message, true);
    view.innerHTML = '<p class="panel empty">Ajusta los filtros o vuelve a seleccionar la sección.</p>';
  } finally {
    if (navigation === revision) view.setAttribute("aria-busy", "false");
  }
}

async function loadDashboard(query) {
  {
    try {
      await api("/briefing/status");
    } catch (error) {
      if (error.status !== 404) throw error;
      const report = new URL(location.origin);
      report.port = "8781";
      return api("/dashboard?" + query, undefined, report.origin);
    }
  }
  const result = await api("/dashboard?" + query);
  if (result.data_source) return result;
  // The local read-only endpoint is available while the previous server finishes its active sync.
  const bridge = new URL(location.origin);
  bridge.port = "8769";
  try {
    return await api("/dashboard?" + query, undefined, bridge.origin);
  } catch (error) {
    if (!(error instanceof TypeError)) throw error;
    bridge.port = "8768";
    return api("/dashboard?" + query, undefined, bridge.origin);
  }
}

filters.addEventListener("submit", event => event.preventDefault());
taskSearch.addEventListener("input", updateTaskChoices);
filters.addEventListener("change", event => {
  const {name, value} = event.target;
  if (!name) return;
  filterState[name] = value;
  render();
});
byId("clear").addEventListener("click", () => {
  taskSearch.value = "";
  for (const key of Object.keys(filterState)) if (!["mode", "data_source"].includes(key)) delete filterState[key];
  render();
});
window.addEventListener("hashchange", () => {
  render();
  window.scrollTo(0, 0);
});
const startUrl = new URL(location.href);
const googleResult = startUrl.searchParams.get("google");
const googleMessages = {
  connected: "Cuenta de Google conectada. Guarda la carpeta para sincronizar.",
  denied: "La autorización no se completó. Puedes volver a iniciar sesión.",
  scope: "Google no concedió el permiso de lectura necesario. Vuelve a iniciar sesión.",
  expired: "El intento de inicio de sesión expiró. Vuelve a intentarlo desde este navegador.",
  error: "No se pudo completar el acceso con Google. Vuelve a intentarlo.",
};
if (googleResult) {
  startUrl.searchParams.delete("google");
  history.replaceState(null, "", startUrl);
}
render(Object.hasOwn(googleMessages, googleResult) ? googleMessages[googleResult] : "");

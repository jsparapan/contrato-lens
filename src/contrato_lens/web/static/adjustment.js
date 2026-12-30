// Adjustment: values from the contract, indices from the Banco Central, arithmetic on the server.

import { day, el, labelled, month, number, post, reais, sourceLine } from "./dom.js";

function cycleView(cycle) {
  const missing = cycle.months.filter((m) => m.percent === null);
  const outcome = missing.length
    ? `Sem cálculo: ${missing.map((m) => month(m.month)).join(", ")} sem publicação na fonte. Nenhum valor foi estimado.`
    : cycle.amount_after === null
      ? "Sem valor: depende de um ciclo anterior incompleto."
      : `De ${reais(cycle.amount_before)} para ${reais(cycle.amount_after)}`;
  return el("section", { class: "card" },
    el("h3", {}, `A partir de ${day(cycle.effective)}`),
    el("p", { class: missing.length ? "note" : "figure" }, outcome),
    missing.length ? null : el("p", {}, `Acumulado de ${number(cycle.accumulated_percent)}%`),
    el("details", {},
      el("summary", {}, `Índices de ${month(cycle.months[0].month)} a ${month(cycle.months.at(-1).month)}`),
      el("table", {}, el("tbody", {}, cycle.months.map((m) => el("tr", {},
        el("th", { scope: "row" }, month(m.month)),
        el("td", {}, m.percent === null ? "não publicado" : `${number(m.percent)}%`)))))));
}

export function adjustmentPanel(suggested) {
  const index = el("select", { required: true }, el("option", { value: "" }, "Escolha"),
    ["IPCA", "IGP-M", "INPC"].map((name) => el("option", { value: name }, name)));
  index.value = suggested.index ?? "";
  const amount = el("input", { type: "number", step: "0.01", min: "0.01", required: true, value: suggested.amount ?? "" });
  const start = el("input", { type: "date", required: true, value: suggested.start ?? "" });
  const end = el("input", { type: "date", required: true, value: suggested.end ?? "" });
  const every = el("input", { type: "number", min: "1", max: "120", required: true, value: suggested.periodicity_months ?? "" });
  const output = el("div", { role: "status" });
  const submit = el("button", { type: "submit", class: "primary" }, "Calcular");
  const calculate = async (event) => {
    event.preventDefault();
    submit.disabled = true;
    output.replaceChildren(el("p", { class: "meta" }, "Consultando o Banco Central."));
    try {
      const result = await post("/api/adjustment", {
        index: index.value, amount: amount.value, start: start.value, end: end.value,
        periodicity_months: Number(every.value),
      });
      output.replaceChildren(
        ...(result.cycles.length ? result.cycles.map(cycleView)
          : [el("p", {}, "A vigência termina antes de completar o primeiro ciclo. Nada foi consultado.")]),
        ...(result.provenance ? [sourceLine(result.provenance)] : []),
        el("p", { class: "meta" }, result.convention));
    } catch (error) {
      output.replaceChildren(el("p", { class: "error" }, `${error.message} Nenhum valor foi estimado.`));
    } finally {
      submit.disabled = false;
    }
  };
  return [
    el("p", {}, "Os campos vêm do contrato e podem ser alterados. Os índices são os publicados pelo Banco Central."),
    suggested.missing.length
      ? el("p", { class: "note" }, `O contrato não informa: ${suggested.missing.join(", ")}.`)
      : null,
    el("form", { class: "grid", onsubmit: calculate },
      labelled("Índice", index),
      labelled(`Valor base em reais (${suggested.amount_label})`, amount),
      labelled("Início", start), labelled("Término", end),
      labelled("Periodicidade em meses", every), submit),
    output,
  ];
}

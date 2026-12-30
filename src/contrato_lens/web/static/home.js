// Home: start an analysis from any source, and the list of analysed contracts.

import { $, api, button, el, labelled, moment, plural, post, sourceLine, tabList } from "./dom.js";

let analysing = false;

/** Every source ends here: one request, one report. */
async function analyse(request) {
  if (analysing) return;
  analysing = true;
  $("intake").inert = true;
  say("Analisando o contrato. Com o modelo real, pode levar alguns minutos.");
  try {
    const view = await request();
    location.hash = `#/contratos/${view.id}`;
  } catch (error) {
    say(error.message, true);
  } finally {
    analysing = false;
    if ($("intake")) $("intake").inert = false;
  }
}

function say(text, isError = false) {
  const message = $("intake-message");
  if (!message) return;
  message.textContent = text;
  message.className = isError ? "error" : "meta";
}

const samples = (config) => el("ul", { class: "choices" }, config.samples.map((sample) =>
  el("li", {}, el("button", {
    type: "button", class: "choice",
    onclick: () => analyse(() => post("/api/contracts/sample", { name: sample.name })),
  }, el("strong", {}, sample.title), el("span", {}, sample.summary)))));

function upload() {
  const file = el("input", { type: "file", accept: ".pdf,.md,.txt", required: true });
  return el("form", {
    class: "stack",
    onsubmit: (event) => {
      event.preventDefault();
      const body = new FormData();
      body.append("file", file.files[0]);
      analyse(() => api("/api/contracts/file", { method: "POST", body }));
    },
  },
  labelled("Contrato em .pdf com texto, .md ou .txt, até 10 MB", file),
  el("button", { type: "submit", class: "primary" }, "Analisar arquivo"));
}

function paste() {
  const name = el("input", { required: true, maxLength: 200 });
  const text = el("textarea", { rows: 8, required: true });
  return el("form", {
    class: "stack",
    onsubmit: (event) => {
      event.preventDefault();
      analyse(() => post("/api/contracts/text", { name: name.value, text: text.value }));
    },
  },
  labelled("Nome do contrato", name), labelled("Texto", text),
  el("button", { type: "submit", class: "primary" }, "Analisar texto"));
}

function publicContracts(config) {
  const first = el("input", { type: "date", required: true });
  const last = el("input", { type: "date", required: true });
  const results = el("div", { role: "status" });
  const form = el("form", {
    class: "inline",
    onsubmit: async (event) => {
      event.preventDefault();
      results.replaceChildren(el("p", { class: "meta" }, "Consultando o PNCP."));
      try {
        const query = new URLSearchParams({ first: first.value, last: last.value });
        results.replaceChildren(...publicResults(config, await api(`/api/pncp?${query}`)));
      } catch (error) {
        results.replaceChildren(el("p", { class: "error" }, error.message));
      }
    },
  },
  labelled("Publicados de", first), labelled("até (no máximo 31 dias)", last),
  el("button", { type: "submit" }, "Buscar no PNCP"));
  return [
    el("p", { class: "meta" }, "Contratos reais do Portal Nacional de Contratações Públicas."),
    form, results,
  ];
}

function publicResults(config, found) {
  return [
    el("p", {}, `${plural(found.total, "contrato", "contratos")} no período. Mostrando os primeiros ${found.contracts.length}.`),
    config.simulated
      ? el("p", { class: "note" }, "A demonstração não analisa contratos reais. Inicie sem --demo, com uma credencial, para analisar um destes.")
      : null,
    el("ul", { class: "rows" }, found.contracts.map((item) => el("li", {},
      el("div", {},
        el("strong", {}, item.orgao_entidade.razao_social),
        el("p", {}, item.objeto_contrato ?? "Objeto não informado."),
        el("p", { class: "meta" }, item.control)),
      config.simulated ? null : button("Analisar", () =>
        analyse(() => post("/api/contracts/pncp", { control: item.control })))))),
    sourceLine(found.provenance),
  ].filter(Boolean);
}

function contractTable(items) {
  if (!items.length) {
    return el("p", { class: "empty" }, "Nenhum contrato analisado ainda.");
  }
  return el("div", { class: "scroll" }, el("table", { class: "contracts" },
    el("thead", {}, el("tr", {},
      ["Contrato", "Achados", "Para revisar", "Analisado em"].map((title) =>
        el("th", { scope: "col" }, title)))),
    el("tbody", {}, items.map((item) => el("tr", {},
      el("td", {}, el("a", { href: `#/contratos/${item.id}` }, item.name)),
      el("td", {}, String(item.findings)),
      el("td", {}, item.pending.length
        ? el("span", { class: "badge medium" }, String(item.pending.length))
        : el("span", { class: "meta" }, "concluído")),
      el("td", {}, moment(item.created_at)))))));
}

export async function renderHome(root, { config }) {
  const contracts = await api("/api/contracts");
  root.className = "home";
  root.replaceChildren(
    el("section", { "aria-labelledby": "new-title" },
      el("h1", { id: "new-title" }, "Nova análise"),
      config.models.length
        ? el("p", { class: "meta" }, `O texto do contrato será enviado a: ${config.models.join(" e ")}.`)
        : null,
      el("div", { id: "intake", class: "card" }, tabList("source", [
        { id: "sample", label: "Exemplos", render: () => samples(config) },
        { id: "file", label: "Arquivo", render: upload },
        { id: "text", label: "Colar texto", render: paste },
        { id: "pncp", label: "Contratos públicos", render: () => publicContracts(config) },
      ], config.simulated ? "sample" : "file")),
      el("p", { id: "intake-message", class: "meta", role: "status" })),
    el("section", { "aria-labelledby": "list-title" },
      el("h2", { id: "list-title" }, "Contratos analisados"),
      contractTable(contracts)));
}

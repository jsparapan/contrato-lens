// Home: start an analysis from any source, and the list of analysed contracts.

import { $, api, button, el, labelled, moment, plural, post, sourceLine, tabList, waiting } from "./dom.js";

const POLL_MS = 1000;
let analysing = false;
let steps = {};
// Empty means the configured models. Lasts until the page is reloaded.
let localModel = "";

/** Every source ends here: one request, one report. `request` receives the progress header. */
async function analyse(request) {
  if (analysing) return;
  analysing = true;
  const id = crypto.randomUUID();
  $("intake").hidden = true;
  say("");
  const stop = showProgress(id);
  try {
    const view = await request({ "X-Progress-Id": id, ...(localModel && { "X-Model": localModel }) });
    location.hash = `#/contratos/${view.id}`;
  } catch (error) {
    say(error.message);
  } finally {
    analysing = false;
    stop();
    if ($("intake")) $("intake").hidden = false;
  }
}

/** Current step and elapsed time, at the top of the page. Returns how to end it. */
function showProgress(id) {
  const names = Object.keys(steps);
  const wait = waiting("Lendo o contrato.");
  const items = names.map((name) => el("li", {}, steps[name]));
  const box = $("progress");
  box.replaceChildren(
    el("h2", {}, localModel ? `Analisando com ${localModel}` : "Analisando"), wait.node, el("ol", { class: "steps" }, items),
    el("p", { class: "meta" }, "Pode levar alguns minutos. O resultado abre sozinho quando terminar."));
  box.hidden = false;
  scrollTo(0, 0);

  let asking = false;
  const timer = setInterval(async () => {
    if (asking) return;
    asking = true;
    const now = await api(`/api/progress/${id}`).catch(() => null);
    asking = false;
    const current = names.indexOf(now?.step);
    if (current < 0) return;
    const again = now.attempt > 1 ? `, resposta ${now.attempt}: a anterior tinha erros` : "";
    wait.say(`Etapa ${current + 1} de ${names.length}: ${steps[now.step]}${again}.`);
    items.forEach((item, i) => {
      item.className = i < current ? "done" : i === current ? "current" : "";
    });
  }, POLL_MS);
  return () => {
    clearInterval(timer);
    wait.stop();
    box.hidden = true;
  };
}

function say(text) {
  if ($("intake-message")) $("intake-message").textContent = text;
}

/** Configured or local model, and where the contract goes with each. */
function modelPicker(config) {
  const configured = config.models.join(" e ");
  const select = el("select", {}, el("option", { value: "" }, `${configured} (configurado)`));
  const destination = el("p", { class: "meta", role: "status" });
  const describe = () => {
    localModel = select.value;
    destination.textContent = localModel
      ? "O texto do contrato fica nesta máquina. Contratos longos exigem uma janela de contexto maior no Ollama: veja docs/configuracao.md."
      : `O texto do contrato será enviado a: ${configured}.`;
  };
  select.addEventListener("change", describe);
  const hint = el("p", { class: "meta" });
  const wanted = localModel;
  describe();
  api("/api/local-models").then((names) => {
    const others = names.filter((name) => !(config.models.length === 1 && config.models[0] === name));
    select.append(...others.map((name) => el("option", { value: name }, `${name} (local)`)));
    if (others.includes(wanted)) select.value = wanted;
    if (!names.length) {
      hint.textContent = "Nenhum modelo local encontrado. Para usar um, veja \"Modelo local\" no README e recarregue a página.";
    }
    describe();
  }).catch((error) => { hint.textContent = error.message; });
  return el("div", { class: "stack" }, labelled("Modelo", select), destination, hint);
}

const samples = (config) => el("ul", { class: "choices" }, config.samples.map((sample) =>
  el("li", {}, el("button", {
    type: "button", class: "choice",
    onclick: () => analyse((headers) => post("/api/contracts/sample", { name: sample.name }, headers)),
  }, el("strong", {}, sample.title), el("span", {}, sample.summary)))));

function upload() {
  const file = el("input", { type: "file", accept: ".pdf,.md,.txt", required: true });
  return el("form", {
    class: "stack",
    onsubmit: (event) => {
      event.preventDefault();
      const body = new FormData();
      body.append("file", file.files[0]);
      analyse((headers) => api("/api/contracts/file", { method: "POST", body, headers }));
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
      analyse((headers) =>
        post("/api/contracts/text", { name: name.value, text: text.value }, headers));
    },
  },
  labelled("Nome do contrato", name), labelled("Texto", text),
  el("button", { type: "submit", class: "primary" }, "Analisar texto"));
}

function publicContracts(config) {
  const first = el("input", { type: "date", required: true });
  const last = el("input", { type: "date", required: true });
  const results = el("div", { class: "stack" });
  const search = el("button", { type: "submit", class: "primary" }, "Buscar no PNCP");
  const form = el("form", {
    class: "inline",
    onsubmit: async (event) => {
      event.preventDefault();
      const wait = waiting("Buscando contratos no PNCP.");
      search.disabled = true;
      search.textContent = "Buscando";
      results.replaceChildren(wait.node,
        el("p", { class: "meta" }, "O portal do governo às vezes demora. A lista aparece aqui."));
      try {
        const query = new URLSearchParams({ first: first.value, last: last.value });
        results.replaceChildren(...publicResults(config, await api(`/api/pncp?${query}`)));
      } catch (error) {
        results.replaceChildren(el("p", { class: "error", role: "alert" }, error.message));
      } finally {
        wait.stop();
        search.disabled = false;
        search.textContent = "Buscar no PNCP";
      }
    },
  },
  labelled("Publicados de", first), labelled("até (no máximo 31 dias)", last), search);
  return [
    el("p", { class: "meta" }, "Contratos reais do Portal Nacional de Contratações Públicas."),
    form, results,
  ];
}

function publicResults(config, found) {
  return [
    el("p", { role: "status" }, `${plural(found.total, "contrato", "contratos")} no período. Mostrando os primeiros ${found.contracts.length}.`),
    config.simulated
      ? el("p", { class: "note" }, "A demonstração não analisa contratos reais. Inicie sem --demo, com uma credencial, para analisar um destes.")
      : null,
    el("ul", { class: "rows" }, found.contracts.map((item) => el("li", {},
      el("div", {},
        el("strong", {}, item.orgao_entidade.razao_social),
        el("p", {}, item.objeto_contrato ?? "Objeto não informado."),
        el("p", { class: "meta" }, item.control)),
      config.simulated ? null : button("Analisar", () =>
        analyse((headers) => post("/api/contracts/pncp", { control: item.control }, headers)))))),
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

export async function renderHome(root, { config, schema }) {
  steps = schema.steps;
  const contracts = await api("/api/contracts");
  root.className = "home";
  root.replaceChildren(
    el("section", { "aria-labelledby": "new-title" },
      el("h1", { id: "new-title" }, "Nova análise"),
      el("p", { id: "intake-message", class: "error", role: "alert" }),
      el("div", { id: "progress", class: "card", hidden: true }),
      el("div", { id: "intake", class: "card" }, config.simulated ? null : modelPicker(config), tabList("source", [
        { id: "sample", label: "Exemplos", render: () => samples(config) },
        { id: "file", label: "Arquivo", render: upload },
        { id: "text", label: "Colar texto", render: paste },
        { id: "pncp", label: "Contratos públicos", render: () => publicContracts(config) },
      ], config.simulated ? "sample" : "file"))),
    el("section", { "aria-labelledby": "list-title" },
      el("h2", { id: "list-title" }, "Contratos analisados"),
      contractTable(contracts)));
}

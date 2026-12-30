// One contract: the review queue, findings, terms and adjustment next to the source text.

import { adjustmentPanel } from "./adjustment.js";
import { $, api, button, el, labelled, number, oneLine, plural, post, sourceLine, tabList } from "./dom.js";
import { correctionForm, propLabels } from "./correction.js";

const verdictLabels = { confirmed: "confirmou", disputed: "contestou", unclear: "não conseguiu decidir" };
const decisionLabels = { approved: "aprovado", corrected: "corrigido", dismissed: "descartado" };

let current;
let schema;
let tab;

// ---------- source text ----------

function renderText(active) {
  // Offsets come from Python, which counts code points, not UTF-16 units.
  const chars = Array.from(current.text);
  const spans = [...current.report.fields, ...current.report.findings].flatMap((item) => item.evidence);
  if (active) spans.push(active);
  const cuts = [...new Set([0, chars.length, ...spans.flatMap((s) => [s.start, s.end])])];
  cuts.sort((a, b) => a - b);
  const target = $("contract-text");
  target.replaceChildren();
  let first = null;
  for (let i = 0; i < cuts.length - 1; i++) {
    const [from, to] = [cuts[i], cuts[i + 1]];
    const piece = chars.slice(from, to).join("");
    const inside = (span) => span.start <= from && to <= span.end;
    if (!spans.some(inside)) {
      target.append(piece);
      continue;
    }
    const isActive = active && inside(active);
    const mark = el("mark", { class: isActive ? "active" : "" }, piece);
    if (isActive) first ??= mark;
    target.append(mark);
  }
  if (first) {
    target.scrollTop = first.offsetTop - target.offsetTop - target.clientHeight / 3;
    if (matchMedia("(max-width: 60rem)").matches) first.scrollIntoView({ block: "center" });
  }
}

function quoteButton(quote) {
  const place = [quote.clause, quote.page && `pág. ${quote.page}`, `linha ${quote.line}`];
  if (quote.occurrences > 1) place.push(`aparece ${quote.occurrences} vezes; mostrada a primeira`);
  return el("button", { class: "quote", type: "button", onclick: () => renderText(quote) },
    `“${oneLine(quote.text)}”`,
    el("small", {}, place.filter(Boolean).join(" · ")));
}

// ---------- values ----------

const isBlank = (v) => v === null || v === "not_stated" || (Array.isArray(v) && v.length === 0);
const isMoney = (key) => key === "total_amount" || key === "unit_amount";

function show(key, value) {
  if (Array.isArray(value)) {
    return value.map((item) =>
      Object.entries(item).filter(([, v]) => !isBlank(v)).map(([k, v]) => show(k, v)).join(" · "),
    ).join("\n");
  }
  if (typeof value === "number") return isMoney(key) ? number(value, 2) : value.toLocaleString("pt-BR");
  const date = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (date) return `${date[3]}/${date[2]}/${date[1]}`;
  return key === "name" ? value : (schema.value_labels[value] ?? value);
}

// ---------- decisions ----------

async function decide(payload, output) {
  output.textContent = "";
  const reviewer = $("reviewer").value.trim();
  if (!reviewer) {
    output.textContent = "Preencha o nome de quem revisa, no topo da fila.";
    $("reviewer").focus();
    return;
  }
  sessionStorage.setItem("reviewer", reviewer);
  try {
    current = await post(`/api/contracts/${current.id}/decisions`, { reviewer, ...payload });
    render();
    $("review-count").focus();
  } catch (error) {
    output.textContent = error.message;
  }
}

function decisionControls(item, target) {
  const output = el("p", { class: "error", role: "alert" });
  const reasons = el("ul", { class: "reasons" }, item.review_reasons.map((reason) => el("li", {}, reason)));
  if (!target.startsWith("field:")) {
    const note = el("input", {});
    return el("div", { class: "decision" }, reasons,
      labelled("Motivo (obrigatório para descartar)", note),
      el("div", { class: "actions" },
        button("Confirmar achado", () => decide({ target, action: "approve" }, output), "primary"),
        button("Descartar", () => decide({ target, action: "dismiss", note: note.value }, output))),
      output);
  }
  const form = correctionForm(schema, item, (payload) => decide({ target, action: "correct", ...payload }, output));
  form.hidden = true;
  const toggle = button("Corrigir", () => {
    form.hidden = !form.hidden;
    toggle.setAttribute("aria-expanded", String(!form.hidden));
  });
  toggle.setAttribute("aria-expanded", "false");
  return el("div", { class: "decision" }, reasons,
    el("div", { class: "actions" },
      button("Aprovar como está", () => decide({ target, action: "approve" }, output), "primary"), toggle),
    form, output);
}

// ---------- cards ----------

function opinion(item) {
  if (!item.second_opinion) return null;
  const { verdict, reason, evidence } = item.second_opinion;
  if (verdict === "confirmed") return el("p", { class: "meta" }, "O segundo revisor confirmou.");
  return el("div", {},
    el("p", { class: "meta" }, `O segundo revisor ${verdictLabels[verdict]}. ${reason}`),
    evidence.map(quoteButton));
}

function reviewState(item, inQueue) {
  if (item.human_decision) return el("span", { class: "badge ok" }, decisionLabels[item.human_decision]);
  if (item.review_reasons.length && !inQueue) return el("span", { class: "badge medium" }, "para revisar");
  return null;
}

function fieldCard(item, inQueue = false) {
  const values = Object.entries(item.value).filter(([, v]) => !isBlank(v));
  return el("article", { class: "card" },
    el("header", {},
      el("h3", {}, item.label), reviewState(item, inQueue),
      item.status === "found" ? null : el("span", { class: "badge" }, schema.value_labels[item.status])),
    values.length
      ? el("dl", {}, values.flatMap(([k, v]) => [el("dt", {}, propLabels[k] ?? k), el("dd", {}, show(k, v))]))
      : null,
    item.unclear_reason ? el("p", {}, item.unclear_reason) : null,
    item.evidence.map(quoteButton),
    opinion(item),
    el("p", { class: "meta" }, `Confiança declarada pelo modelo: ${Math.round(item.confidence * 100)}%`),
    inQueue ? decisionControls(item, `field:${item.name}`) : null);
}

function findingCard(item, inQueue = false) {
  return el("article", { class: `card finding ${item.severity}` },
    el("header", {},
      el("h3", {}, item.title),
      el("span", { class: `badge ${item.severity}` }, schema.severities[item.severity]), reviewState(item, inQueue)),
    el("p", {}, item.explanation),
    el("p", {}, el("strong", {}, "Sugestão: "), item.recommendation),
    item.evidence.map(quoteButton),
    item.absence_note ? el("p", { class: "meta" }, item.absence_note) : null,
    opinion(item),
    el("p", { class: "meta" }, `Regra ${item.id}, avaliada por: ${item.origin}`),
    inQueue ? decisionControls(item, `finding:${item.id}`) : null);
}

// ---------- tabs ----------

function queue() {
  const { report, pending } = current;
  const isPending = (target) => pending.includes(target);
  const count = el("p", { id: "review-count", tabIndex: -1 }, pending.length
    ? `${plural(pending.length, "item precisa", "itens precisam")} de uma decisão. O restante passou nas verificações.`
    : "Nada pendente. Todos os itens foram aceitos ou decididos.");
  if (!pending.length) return [count];
  return [
    count,
    labelled("Quem revisa", el("input", {
      id: "reviewer", maxLength: 80, value: sessionStorage.getItem("reviewer") ?? "",
    })),
    ...report.findings.filter((f) => isPending(`finding:${f.id}`)).map((f) => findingCard(f, true)),
    ...report.fields.filter((f) => isPending(`field:${f.name}`)).map((f) => fieldCard(f, true)),
  ];
}

const findings = () => [
  ...current.report.gaps.map((gap) => el("p", { class: "note" }, `Lacuna: ${gap}`)),
  ...(current.report.findings.length
    ? current.report.findings.map((item) => findingCard(item))
    : [el("p", { class: "empty" }, "Nenhum desvio da política.")]),
];

function processing() {
  const { report } = current;
  return [
    el("p", {}, `${report.playbook}. Regras atendidas: ${report.compliant_rules.join(", ") || "nenhuma"}.`),
    ...Object.entries(report.attempts).map(([step, attempts]) => el("section", { class: "card" },
      el("h3", {}, schema.steps[step]),
      el("ol", {}, attempts.map((attempt) => el("li", {},
        `Resposta ${schema.outcomes[attempt.outcome] ?? schema.other_failure}`,
        report.simulated ? null : el("span", { class: "meta" }, ` · ${attempt.requested}`),
        el("ul", {}, attempt.issues.map((issue) => el("li", {}, issue.message)))))))),
    el("p", {}, button("Excluir contrato, relatório e decisões", remove, "danger")),
  ];
}

async function remove() {
  if (!confirm("Excluir o contrato, o relatório e as decisões?")) return;
  await api(`/api/contracts/${current.id}`, { method: "DELETE" });
  location.hash = "#/";
}

function render() {
  const { report, pending } = current;
  const high = report.findings.filter((item) => item.severity === "high").length;
  $("review").replaceChildren(
    el("header", { class: "title" },
      el("h1", {}, report.document_name),
      el("p", { class: "meta" }, [
        plural(report.findings.length, "achado", "achados") + (high ? ` (${high} de severidade alta)` : ""),
        plural(pending.length, "item para revisar", "itens para revisar"),
        report.simulated ? "respostas do modelo simuladas" : null,
      ].filter(Boolean).join(" · ")),
      report.source ? sourceLine(report.source) : null),
    ...tabList("contract", [
      { id: "queue", label: `Para revisar (${pending.length})`, render: queue },
      { id: "findings", label: `Achados (${report.findings.length})`, render: findings },
      { id: "terms", label: "Termos", render: () => report.fields.map((item) => fieldCard(item)) },
      { id: "adjustment", label: "Reajuste", render: () => adjustmentPanel(current.adjustment) },
      { id: "processing", label: "Processamento", render: processing },
    ], tab, (id) => (tab = id)));
  renderText(null);
}

export async function renderContract(root, context, id, initialTab) {
  current = await api(`/api/contracts/${id}`);
  schema = context.schema;
  tab = initialTab ?? (current.pending.length ? "queue" : "findings");
  root.className = "contract";
  root.replaceChildren(
    el("section", { id: "review", "aria-label": "Relatório" }),
    el("section", { class: "source", "aria-labelledby": "source-title" },
      el("h2", { id: "source-title" }, "Texto do contrato"),
      el("p", { class: "meta" }, "Clique em uma citação para encontrá-la aqui."),
      el("div", { id: "contract-text", tabIndex: 0 })));
  render();
}

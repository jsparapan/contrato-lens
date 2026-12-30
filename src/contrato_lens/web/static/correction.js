// Correction form, generated from the Pydantic schema so that it never drifts from the types.

import { button, el, labelled, oneLine } from "./dom.js";

export const propLabels = {
  items: "Partes", name: "Nome", role: "Papel", role_detail: "Detalhe do papel", tax_id: "CNPJ/CPF",
  start_date: "Início", end_date: "Término", duration_months: "Prazo (meses)",
  auto_renewal: "Renovação automática", currency: "Moeda", total_amount: "Total",
  installments: "Parcelas", description: "Descrição", quantity: "Quantidade",
  unit_amount: "Valor unitário", index: "Índice", index_detail: "Detalhe do índice",
  periodicity_months: "Periodicidade (meses)", convenience: "Rescisão sem justa causa",
  notice_days: "Aviso prévio (dias)", percent: "Percentual", base: "Base de cálculo",
  base_detail: "Detalhe da base", forum: "Via", city: "Cidade", state: "Estado",
  roles_defined: "Papéis definidos", incident_notice_hours: "Aviso de incidente (horas)",
};

let schema;

const resolve = (spec) => (spec.$ref ? schema.defs[spec.$ref.split("/").pop()] : spec);

/** Returns [node, read]: a control for the value and a function that reads it back. */
function control(key, rawSpec, value) {
  let spec = resolve(rawSpec);
  const nullable = spec.anyOf?.some((option) => option.type === "null");
  if (spec.anyOf) spec = resolve(spec.anyOf.find((option) => option.type !== "null"));
  const label = propLabels[key] ?? key;
  if (spec.type === "array") return listControl(label, spec, value ?? []);
  if (spec.type === "object") return objectControl(label, spec.properties, value ?? {});
  if (spec.enum) {
    const select = el("select", {}, spec.enum.map((option) =>
      el("option", { value: option }, schema.value_labels[option] ?? option)));
    select.value = value ?? spec.enum.at(-1);
    return [labelled(label, select), () => select.value];
  }
  const numeric = spec.type === "number" || spec.type === "integer";
  const input = el("input", { type: numeric ? "number" : "text", step: "any", value: value ?? "" });
  const read = () => {
    if (input.value.trim() === "" && nullable) return null;
    return numeric ? Number(input.value) : input.value;
  };
  return [labelled(key.endsWith("_date") ? `${label} (AAAA-MM-DD)` : label, input), read];
}

function objectControl(label, properties, value) {
  const parts = Object.entries(properties).map(([key, spec]) => [key, ...control(key, spec, value[key])]);
  const node = el("fieldset", {}, el("legend", {}, label), parts.map((part) => part[1]));
  return [node, () => Object.fromEntries(parts.map(([key, , read]) => [key, read()]))];
}

function listControl(label, spec, value) {
  const rows = [];
  const add = (item) => {
    const [node, read] = control("Item", spec.items, item);
    const row = { read };
    row.node = el("div", {}, node, button("Remover item", () => {
      rows.splice(rows.indexOf(row), 1);
      row.node.remove();
    }));
    rows.push(row);
    return row.node;
  };
  const more = button("Adicionar item", () => more.before(add(undefined)));
  const node = el("fieldset", {}, el("legend", {}, label), value.map(add), more);
  return [node, () => rows.map((row) => row.read())];
}

export function correctionForm(contractSchema, item, onsave) {
  schema = contractSchema;
  const [valueNode, readValue] = objectControl("Valores", schema.fields[item.name].properties, item.value);
  const status = el("select", {}, ["found", "absent", "unclear"].map((option) =>
    el("option", { value: option }, schema.value_labels[option])));
  status.value = item.status;
  const evidence = el("textarea", { rows: 4, value: item.evidence.map((q) => oneLine(q.text)).join("\n") });
  const reason = el("input", { value: item.unclear_reason });
  const note = el("input", {});
  return el("form", {
    class: "stack",
    onsubmit: (event) => {
      event.preventDefault();
      const quotes = evidence.value.split("\n").map((line) => line.trim()).filter(Boolean);
      onsave({
        note: note.value,
        correction: { status: status.value, value: readValue(), evidence: quotes, unclear_reason: reason.value },
      });
    },
  },
  labelled("Situação", status), valueNode,
  labelled("Citações literais, uma por linha", evidence),
  labelled("Motivo da ambiguidade", reason),
  labelled("Nota (obrigatória se a citação não afirma o valor)", note),
  el("button", { type: "submit", class: "primary" }, "Salvar correção"));
}

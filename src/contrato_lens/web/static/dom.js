// DOM, HTTP and formatting helpers.
// All contract and model text reaches the page through textContent, never innerHTML.

export const $ = (id) => document.getElementById(id);

export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.flat().filter((child) => child !== null && child !== undefined));
  return node;
}

export const button = (label, onclick, kind = "") =>
  el("button", { type: "button", class: kind, onclick }, label);

export const labelled = (label, input) => el("label", {}, label, input);

export async function api(path, options) {
  const response = await fetch(path, options);
  if (response.status === 204) return null;
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const details = (body.issues ?? []).map((issue) => issue.message);
    const message = body.message ?? (typeof body.detail === "string" ? body.detail : "Pedido inválido.");
    throw new Error([message, ...details].join(" "));
  }
  return body;
}

export const post = (path, body, headers = {}) =>
  api(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...headers },
    body: JSON.stringify(body),
  });

export const day = (iso) => iso.slice(0, 10).split("-").reverse().join("/");
export const month = (iso) => day(iso).slice(3);
export const moment = (iso) =>
  new Date(iso).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" });
export const number = (value, max = 4) =>
  Number(value).toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: max });
export const reais = (value) => `R$ ${number(value, 2)}`;
export const plural = (count, one, many) =>
  `${count.toLocaleString("pt-BR")} ${count === 1 ? one : many}`;
export const oneLine = (text) => text.replace(/\s+/g, " ");

/** Sign of ongoing work, with elapsed time. Only the text is announced to screen readers. */
export function waiting(text) {
  const status = el("strong", { role: "status" }, text);
  const clock = el("span", { class: "meta" }, "0 s");
  const started = Date.now();
  const timer = setInterval(() => {
    const seconds = Math.floor((Date.now() - started) / 1000);
    clock.textContent = seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
  }, 1000);
  return {
    node: el("div", { class: "waiting" }, el("span", { class: "spinner", "aria-hidden": "true" }), status, clock),
    say: (next) => { if (status.textContent !== next) status.textContent = next; },
    stop: () => clearInterval(timer),
  };
}

/** Tabs with arrow-key support. `tabs` is [{ id, label, render }]. */
export function tabList(name, tabs, selected, onselect) {
  const panel = el("div", { role: "tabpanel", id: `${name}-panel`, tabIndex: 0 });
  const buttons = tabs.map((tab) =>
    el("button", {
      type: "button", role: "tab", id: `${name}-${tab.id}`,
      "aria-controls": panel.id, onclick: () => select(tab),
    }, tab.label));
  function select(tab) {
    buttons.forEach((node, i) => {
      node.setAttribute("aria-selected", String(tabs[i] === tab));
      node.tabIndex = tabs[i] === tab ? 0 : -1;
    });
    panel.setAttribute("aria-labelledby", `${name}-${tab.id}`);
    panel.replaceChildren(...[tab.render()].flat().filter(Boolean));
    onselect?.(tab.id);
  }
  const bar = el("div", {
    role: "tablist", class: "tabs",
    onkeydown: (event) => {
      const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
      if (!step) return;
      const next = (buttons.indexOf(document.activeElement) + step + tabs.length) % tabs.length;
      buttons[next].focus();
      select(tabs[next]);
    },
  }, buttons);
  select(tabs.find((tab) => tab.id === selected) ?? tabs[0]);
  return [bar, panel];
}

export function sourceLine(provenance) {
  const origin = provenance.from_cache ? "cópia local de" : "consulta em";
  return el("p", { class: "meta" },
    `Fonte: ${provenance.source}, ${origin} ${moment(provenance.fetched_at)}. `,
    el("a", { href: provenance.url, target: "_blank", rel: "noreferrer" }, "Ver na fonte"));
}

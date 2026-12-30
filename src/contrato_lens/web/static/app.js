// Entry point: loads the shared context once and routes by URL hash.

import { $, api, el } from "./dom.js";
import { renderContract } from "./contract.js";
import { renderHome } from "./home.js";

let context;

async function route() {
  const main = $("main");
  const [, view, id, tab] = location.hash.split("/");
  try {
    if (view === "contratos" && id) await renderContract(main, context, id, tab);
    else await renderHome(main, context);
  } catch (error) {
    main.className = "home";
    main.replaceChildren(
      el("p", { class: "error", role: "alert" }, error.message),
      el("a", { href: "#/" }, "Voltar ao início"));
  }
  scrollTo(0, 0);
}

const [config, schema] = await Promise.all([api("/api/config"), api("/api/schema")]);
context = { config, schema };
$("notice").textContent = config.notice ?? "";
$("notice").hidden = !config.notice;
$("playbook").textContent = config.playbook;
$("disclaimer").textContent = config.disclaimer;
addEventListener("hashchange", route);
await route();

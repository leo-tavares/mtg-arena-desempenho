// Executa a interface com dados sintéticos, sem navegador ou acesso à rede.
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const data = JSON.parse(fs.readFileSync(0, "utf8"));
const template = fs.readFileSync("web/app.html", "utf8");
const elements = new Map();
let document;

function element(id) {
  return {
    id, value: id === "period" ? "daily" : "", hidden: false, open: false,
    disabled: false, innerHTML: "", textContent: "", dataset: {}, events: {},
    classList: { add() {}, remove() {} },
    addEventListener(name, handler) { this.events[name] = handler; },
    setAttribute() {}, removeAttribute() {}, closest() { return null; },
    querySelector() { return null; }, querySelectorAll() { return []; },
    focus() { document.activeElement = this; }, getClientRects() { return [1]; },
    showModal() { this.open = true; }, close() { this.open = false; },
    get selectedOptions() { return [{ textContent: this.value || "Todos" }]; },
  };
}

for (const match of template.matchAll(/id="([^"]+)"/g)) {
  elements.set(match[1], element(match[1]));
}
document = {
  activeElement: null,
  body: { classList: { add() {}, remove() {} }, appendChild() {} },
  getElementById(id) { assert(elements.has(id), id); return elements.get(id); },
  addEventListener() {}, querySelector() { return null; }, querySelectorAll() { return []; },
  createElement() { return { click() {}, remove() {} }; },
};
const context = {
  BOOTSTRAP: { data, live: false }, document, URLSearchParams, Blob,
  URL: { createObjectURL() { return "blob:test"; }, revokeObjectURL() {} },
  location: { search: "", pathname: "/" }, history: { replaceState() {} },
  window: { scrollTo() {}, matchMedia() { return { addEventListener() {} }; } },
  navigator: {}, setInterval() {}, clearInterval() {}, setTimeout() {},
  fetch() { throw new Error("A consulta estática não deve acessar a rede"); },
};
vm.runInNewContext(fs.readFileSync("web/app.js", "utf8"), context);
const el = (id) => elements.get(id);

async function main() {
  assert(el("match-count").textContent.startsWith("1 "));
  el("report-open").events.click();
  el("report-deck").value = data.matches[0].logical_id;
  el("report-event").value = "Ladder";
  el("report-form").events.submit({ preventDefault() {} });
  await new Promise(setImmediate);
  assert(el("report-body").innerHTML.includes("Carta adversária"));
  assert(el("report-body").innerHTML.includes("Lista parcial"));
  assert(el("report-body").innerHTML.includes("≥ 2"));
  assert(!el("report-csv").disabled);
  assert(el("report-body").innerHTML.includes("Copiar decklist"));
  el("report-deck").value = "outro-deck";
  el("report-deck").events.change();
  assert(el("report-csv").disabled);
}
main().catch((error) => { console.error(error); process.exitCode = 1; });

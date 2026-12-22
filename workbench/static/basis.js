const $ = id => document.getElementById(id);
const escapeHtml = value => String(value ?? "").replace(/[&<>"']/g, char => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[char]);
const TONES = {BACKED: "good", PARTLY: "", NONE: "warn", DIFFERS: "bad", NO_RECORD: "bad"};
const READ = {full: "read", part: "read in part", extract: "seen in search results only"};
let report = null;

async function api(route) {
  const response = await fetch(route), data = await response.json();
  if (!response.ok) throw new Error(data.error || "Request failed.");
  return data;
}
function message(text) { $("message").textContent = text; $("message").hidden = !text; }
const badge = level => '<span class="pill ' + TONES[level] + '">' + escapeHtml(report.levels[level]) + "</span>";
const table = (label, headings, rows) => '<div class="table-wrap" tabindex="0" role="region" aria-label="' + escapeHtml(label) + '"><table class="basis-table"><thead><tr>' +
  headings.map(item => '<th scope="col">' + item + "</th>").join("") + "</tr></thead><tbody>" + rows.join("") + "</tbody></table></div>";

function sourceText(source) {
  const title = /^https?:\/\//.test(source.link || "") ?
    '<a href="' + escapeHtml(source.link) + '" target="_blank" rel="noreferrer">' + escapeHtml(source.title) + "</a>" : escapeHtml(source.title);
  return "<li>" + title + ' <span class="draft-note">(' + escapeHtml(source.kind.replaceAll("_", " ") + ", " + READ[source.read]) + ")</span></li>";
}
function itemRow(item) {
  const missing = [item.differs, item.gap, item.assumed.length &&
    "The requirements document calls this assumed (" + item.assumed.map(entry => entry.id).join(", ") + ")."].filter(Boolean);
  return '<tr><th scope="row">' + escapeHtml(item.name) + (item.value ? '<br><span class="draft-note">' + escapeHtml(item.value) + "</span>" : "") +
    "</th><td>" + badge(item.level) + "</td><td>" + escapeHtml(item.says) +
    (item.sources.length ? "<ul>" + item.sources.map(sourceText).join("") + "</ul>" : "") + "</td><td>" + missing.map(escapeHtml).join("<br>") + "</td></tr>";
}
function render() {
  const levels = Object.keys(report.levels), order = item => levels.indexOf(item.level), wanted = $("level-select").value;
  $("counts").textContent = [report.items.length + " items", ...levels.map(level =>
    [report.levels[level], report.items.filter(item => item.level === level).length]).filter(([, count]) => count).map(pair => pair.join(": "))].join(" · ");
  $("basis").innerHTML = '<article class="card"><h2>' + escapeHtml(report.project_name) + "</h2>" +
    "<p>This page lists where each input comes from. It is not an approval, and it changes no result.</p>" +
    "<p>Backed means that a standard, a regulation, steel-maker data, a measured study, a field record or a handbook was opened, covers this very item, and the value is not an assumption.</p></article>" +
    Object.entries(report.modules).map(([module, name]) => {
      const items = report.items.filter(item => item.module === module && (!wanted || item.level === wanted)).sort((a, b) => order(a) - order(b));
      const findings = report.checks?.[module]?.findings || [];
      return '<article class="card"><h2>' + escapeHtml(module + " · " + name) + "</h2>" +
        (findings.length ? "<p><strong>" + escapeHtml(report.check_titles[module]) + "</strong></p><ul>" + findings.map(text => "<li>" + escapeHtml(text) + "</li>").join("") + "</ul>" : "") +
        (items.length ? table(module + " items", ["Item", "Level", "What the sources say", "What is missing"], items.map(itemRow)) : "<p>No items at this level.</p>") + "</article>";
    }).join("");
}
async function load(route) {
  report = await api("/api/basis/" + route);
  const wanted = $("level-select").value;
  $("level-select").replaceChildren(new Option("All items", ""), ...Object.entries(report.levels).map(([level, label]) => new Option(label, level)));
  $("level-select").value = wanted;
  render();
  message("");
}
$("basis-select").addEventListener("change", event => load(event.target.value).catch(error => message(error.message)));
$("level-select").addEventListener("change", () => report && render());
api("/api/basis").then(choices => {
  const run = new URLSearchParams(location.search).get("run"), asked = run && "run/" + run;
  if (asked && !choices.some(item => item.route === asked)) choices.push({route: asked, label: "Run " + run});
  $("basis-select").replaceChildren(...choices.map(item => new Option(item.label, item.route)));
  $("basis-select").value = asked || choices[0].route;
  return load($("basis-select").value.split("/").map(encodeURIComponent).join("/"));
}).catch(error => message(error.message));

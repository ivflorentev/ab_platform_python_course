const el = (id) => document.getElementById(id);
const number = (n) => n.toLocaleString("en-US");
const pct = (n) => (n == null ? "—" : (100 * n).toFixed(2) + "%");
const pp = (n) => (n > 0 ? "+" : "") + (100 * n).toFixed(2) + " pp";
const methods = Object.fromEntries([...el("method").options].map((o) => [o.value, o.text]));
const endpoint = "/api/experiments";

function validationMessage(input) {
  const state = input.validity;
  if (state.badInput) return "Enter a valid number.";
  if (input.type === "file") return "Select a CSV file.";
  if (input.id === "title") return "Enter an experiment name.";
  if (state.rangeOverflow) return "Enter a value no greater than " + number(+input.max) + ".";
  if (state.rangeUnderflow) return "Enter a value of at least " + number(+input.min) + ".";
  if (state.stepMismatch) return "Enter a whole number.";
  return "This field is required.";
}

function clearFeedback(form) {
  form.querySelector(".feedback")?.remove();
  form.querySelector("[aria-invalid]")?.removeAttribute("aria-invalid");
}

// Use the browser's constraints, but render errors in the language of the app.
document.addEventListener(
  "submit",
  (event) => {
    const form = event.target;
    clearFeedback(form);
    const input = form.querySelector("input:invalid");
    if (!input) return;

    event.preventDefault();
    event.stopPropagation();
    el("error").hidden = true;
    const message = document.createElement("small");
    message.className = "feedback";
    message.setAttribute("role", "alert");
    message.textContent = validationMessage(input);
    input.setAttribute("aria-invalid", "true");
    input.closest("label").append(message);
    input.focus();
  },
  true,
);

document.addEventListener("input", ({ target }) => {
  if (target.form && target.hasAttribute("aria-invalid")) clearFeedback(target.form);
});
document.addEventListener("change", ({ target }) => {
  if (target.type === "file") {
    target.previousElementSibling.textContent = target.files[0]?.name || "No file selected";
  }
});
el("create").onreset = () => {
  el("users").previousElementSibling.textContent = "No file selected";
};

function escapeText(value) {
  const node = document.createElement("span");
  node.textContent = value;
  return node.innerHTML;
}

async function request(url, body) {
  const response = await fetch(
    url,
    body && {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
  );
  const data = await response.json();
  if (!response.ok) {
    const message = Array.isArray(data.detail)
      ? data.detail.map((e) => e.loc.at(-1) + " · " + e.msg).join(", ")
      : data.detail;
    throw new Error(message || "Request failed");
  }
  return data;
}

async function run(action, button) {
  el("error").hidden = true;
  if (button) button.disabled = true;
  try {
    await action();
  } catch (error) {
    el("error").textContent = error.message;
    el("error").hidden = false;
    el("error").scrollIntoView();
  } finally {
    if (button) button.disabled = false;
  }
}

function metrics(items) {
  return `<div class="metrics">${items
    .map(([label, value]) => `<div><small>${label}</small><b>${value}</b></div>`)
    .join("")}</div>`;
}

function comparison(rows) {
  const max = Math.max(...rows.map((row) => row[1])) || 1;
  return (
    "<div>" +
    rows
      .map(
        ([label, rate]) => `
    <div class="row"><span>${label}</span><b>${pct(rate)}</b></div>
    <div class="track"><i style="width:${(100 * rate) / max}%"></i></div>`,
      )
      .join("") +
    "</div>"
  );
}

function balance(data) {
  const rows = data.balance.map((s) => [s.segment, pct(s.share_a), pct(s.share_b), s]);
  const score = data.score_balance;
  if (score) rows.push(["Mean score", score.mean_a.toFixed(3), score.mean_b.toFixed(3), score]);
  return `<section class="block"><h3>Group balance</h3>
    <table><thead><tr><th>Feature</th><th>A</th><th>B</th><th>|SMD|</th></tr></thead>
    <tbody>${rows
      .map(
        ([name, a, b, row]) => `
      <tr><td>${escapeText(name)}</td><td>${a}</td><td>${b}</td>
      <td class="${row.balanced ? "good" : "warn"}">${row.balanced ? "✓" : "!"} ${row.smd?.toFixed(5) ?? "—"}</td></tr>`,
      )
      .join("")}
    </tbody></table><p><small>✓ Balanced when |SMD| ≤ 0.10</small></p></section>`;
}

function results(r) {
  const interval = r.ci_low == null ? "" : `95% CI · ${pp(r.ci_low)} to ${pp(r.ci_high)}`;
  const test = r.test
    ? `${r.test} · ${r.discordant_pairs} discordant pairs`
    : "Two-sided Wald test";
  const p = r.p_value == null ? "—" : r.p_value < 0.00001 ? "&lt;0.00001" : r.p_value.toFixed(5);
  return `<section class="block"><h3>Conversion</h3>
    ${comparison([
      ["A · Control", r.control],
      ["B · Treatment", r.treatment],
    ])}
    ${metrics([
      ["Effect (B − A)", pp(r.effect)],
      ["Relative lift", pct(r.lift)],
      ["p-value", p],
    ])}
    <b>${interval}</b><p>${test}</p><p class="warn">${escapeText(r.warning || "")}</p></section>`;
}

function show(data, focus = true) {
  const url = endpoint + "/" + encodeURIComponent(data.id);
  const sizes = [
    ["Control · A", number(data.n_a)],
    ["Treatment · B", number(data.n_b)],
  ];
  if (data.n_pairs) sizes.push(["Pairs", number(data.n_pairs)]);
  el("report").innerHTML = `
    <div class="row"><h2>${escapeText(data.name)}</h2>
      <span class="badge ${data.result ? "" : "running"}">${data.result ? "Completed" : "Running"}</span></div>
    <p>${methods[data.method]} · Seed ${data.seed} · A ${number(data.n_a)} / B ${number(data.n_b)}</p>
    ${data.result ? results(data.result) : metrics(sizes)}
    <p><a href="${url}/allocation" download>↓ Download allocation CSV</a></p>
    ${balance(data)}
    ${
      data.result
        ? ""
        : `<form novalidate id="finish" class="block">
      <label>Outcomes CSV<span class="picker">
    <span>Choose CSV</span><small>No file selected</small>
    <input type="file" title="Choose a CSV file" id="outcomes" accept=".csv" required></span></label>
      <code>user_id,converted</code><button>Analyze results <span>→</span></button>
    </form>`
    }`;
  if (!data.result)
    el("finish").onsubmit = (event) => {
      event.preventDefault();
      run(async () => {
        const csv = await el("outcomes").files[0].text();
        show(await request(url + "/analyze", { csv }));
        await historyList(data.id);
      }, event.submitter);
    };
  for (const button of el("list").children) {
    button.classList.toggle("selected", button.dataset.id === data.id);
  }
  if (focus) el("report").scrollIntoView({ block: "nearest" });
}

async function historyList(selected) {
  const items = await request(endpoint);
  el("count").textContent = items.length;
  el("list").replaceChildren();
  if (!items.length) el("list").innerHTML = "<p>No experiments yet</p>";
  for (const item of items) {
    const button = document.createElement("button");
    button.dataset.id = item.id;
    button.classList.toggle("selected", item.id === selected);
    button.innerHTML = `${escapeText(item.name)}<small>${item.result ? "Completed" : "Running"} · ${number(item.n_a + item.n_b)} users</small>`;
    button.onclick = () =>
      run(async () => show(await request(endpoint + "/" + encodeURIComponent(item.id))), button);
    el("list").append(button);
  }
  if (!selected && items.length)
    show(await request(endpoint + "/" + encodeURIComponent(items[0].id)), false);
}

function schema() {
  el("schema").textContent =
    el("method").value === "matched_pairs" ? "user_id,segment,score" : "user_id,segment[,score]";
}
el("method").onchange = schema;
el("create").onsubmit = (event) => {
  event.preventDefault();
  run(async () => {
    const data = await request(endpoint, {
      name: el("title").value.trim(),
      method: el("method").value,
      seed: +el("seed").value,
      csv: await el("users").files[0].text(),
    });
    el("create").reset();
    schema();
    show(data);
    await historyList(data.id);
  }, event.submitter);
};

async function calculate() {
  const d = await request("/api/mde", {
    baseline: el("baseline").value / 100,
    n_total: +el("size").value,
    power: el("power").value / 100,
    alpha: el("alpha").value / 100,
  });
  el("estimate").innerHTML = `<h2>Minimum detectable effect</h2>
    <p>${number(d.n_a)} control · ${number(d.n_b)} treatment · ${pct(d.power)} power</p>
    ${
      d.mde == null
        ? ""
        : metrics([
            ["Absolute change", pp(d.mde)],
            ["Relative lift", pct(d.relative_lift)],
          ]) +
          comparison([
            ["Baseline", d.baseline],
            ["Target", d.target_conversion],
          ])
    }
    <p class="warn">${escapeText(d.warning || "")}</p>
    <p class="block">Two-sided test for independent groups at ${pct(d.alpha)} significance. For matched pairs or stratified splits, use this as a planning estimate.</p>`;
}
el("plan").onsubmit = (event) => {
  event.preventDefault();
  run(calculate, event.submitter);
};
el("plan").oninput = () => (el("estimate").textContent = "Calculate MDE to update the estimate.");

function navigate() {
  const mde = location.hash === "#mde";
  el("experiments").hidden = mde;
  el("mde").hidden = !mde;
  el("error").hidden = true;
  document.title = "AB Lab · " + (mde ? "MDE Calculator" : "Experiments");
  for (const link of document.querySelectorAll("nav a")) {
    link.classList.toggle("active", link.hash === (mde ? "#mde" : "#experiments"));
  }
  if (mde && !el("estimate").textContent) run(calculate);
  window.scrollTo(0, 0);
}
window.onhashchange = navigate;
schema();
navigate();
run(() => historyList());

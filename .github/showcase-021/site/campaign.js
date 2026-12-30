/* Keep the full text, download links and native video controls usable without JavaScript. */
"use strict";

const language = document.querySelector(".language");
const tabs = [...document.querySelectorAll(".chooser a")];
const panels = tabs.map(tab => document.querySelector(tab.hash));
const players = [...document.querySelectorAll(".viewer video")];

document.addEventListener("click", event => {
  if (!language.contains(event.target)) language.open = false;
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && language.open) {
    language.open = false;
    language.querySelector("summary").focus();
  }
});
language.addEventListener("focusout", event => {
  if (event.relatedTarget && !language.contains(event.relatedTarget)) language.open = false;
});

function selectPanel(index) {
  tabs.forEach((tab, position) => {
    const selected = index === position;
    const panel = panels[position];
    if (!selected) panel.querySelector("video").pause();
    panel.hidden = !selected;
    tab.tabIndex = selected ? 0 : -1;
    tab.setAttribute("aria-selected", String(selected));
  });
}

function showDeepLink() {
  const index = panels.findIndex(panel => "#" + panel.id === location.hash);
  if (index === -1) return;
  const wasHidden = panels[index].hidden;
  selectPanel(index);
  if (wasHidden) panels[index].scrollIntoView({block: "start"});
}

function switchTo(index) {
  const tab = tabs[index];
  selectPanel(index);
  tab.focus({preventScroll: true});
  if (location.protocol !== "file:") history.replaceState(null, "", tab.hash);
}

document.querySelector(".chooser").setAttribute("role", "tablist");
tabs.forEach((tab, index) => {
  tab.setAttribute("role", "tab");
  tab.setAttribute("aria-controls", panels[index].id);
  panels[index].setAttribute("role", "tabpanel");
  panels[index].setAttribute("aria-labelledby", tab.id);
  tab.addEventListener("click", event => {
    if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    switchTo(index);
  });
  tab.addEventListener("keydown", event => {
    const destinations = {
      ArrowLeft: (index + tabs.length - 1) % tabs.length,
      ArrowRight: (index + 1) % tabs.length,
      Home: 0,
      End: tabs.length - 1,
      " ": index
    };
    if (!Object.hasOwn(destinations, event.key)) return;
    event.preventDefault();
    switchTo(destinations[event.key]);
  });
});
selectPanel(0);
showDeepLink();
window.addEventListener("hashchange", showDeepLink);

function playFrom(player, seconds) {
  player.focus({preventScroll: true});
  player.scrollIntoView({block: "center"});
  player.currentTime = seconds;
  player.play().catch(() => {
    // Leave native controls available if the browser defers media playback.
    player.focus({preventScroll: true});
  });
}

players.forEach(player => {
  const list = player.closest(".viewer").querySelector(".cues");
  const track = player.querySelector("track");
  const items = [...list.children];
  // Local files often have separate opaque origins. Rebuild the same text track
  // from the HTML when opened from disk. No fetch, cookies or third-party player.
  if (location.protocol === "file:" && "VTTCue" in window) {
    track.remove();
    const local = player.addTextTrack("captions", track.label, track.srclang);
    local.mode = "hidden";
    for (const item of items) {
      const [start, end] = item.dataset.range.split(" ").map(Number);
      local.addCue(new VTTCue(start, end, item.dataset.cue));
    }
    local.mode = "disabled";
  }
  // Keep the native caption selector. Nothing changes size between individual cues.
  function positionCaptions() {
    const active = Array.from(player.textTracks).find(t => t.kind === "captions" && t.mode === "showing");
    player.toggleAttribute("data-captions", Boolean(active));
    if (!active?.cues) return;
    for (const cue of active.cues) {
      if (!("snapToLines" in cue)) continue;
      cue.snapToLines = false;
      cue.line = 3;
    }
  }
  player.textTracks.addEventListener("change", positionCaptions);
  track.addEventListener("load", positionCaptions);
  positionCaptions();
  for (const item of items) {
    const time = item.querySelector("time");
    const button = document.createElement("button");
    button.type = "button";
    button.setAttribute("aria-label", list.dataset.action + " " + time.textContent);
    button.textContent = time.textContent;
    button.addEventListener("click", () => playFrom(player, Number(item.dataset.range.split(" ")[0])));
    time.replaceWith(button);
  }
  player.addEventListener("play", () => {
    players.forEach(other => {
      if (other !== player) other.pause();
    });
  });
});

document.querySelectorAll("[data-start]").forEach(link => {
  link.addEventListener("click", event => {
    if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const panel = document.getElementById(link.dataset.start);
    const index = panels.indexOf(panel);
    const player = panel?.querySelector("video");
    if (!player) return;
    event.preventDefault();
    if (index !== -1) selectPanel(index);
    if (location.protocol !== "file:") history.replaceState(null, "", link.hash);
    playFrom(player, 0);
  });
});

// All slides are ordinary linked figures until there is a working page control.
// Advance only on request. A change of slide never moves the keyboard focus out.
document.querySelectorAll(".flipbook").forEach(book => {
  const bar = book.querySelector(".folio-buttons");
  const pages = [...book.querySelectorAll(".folio-list li")];
  if (!bar || pages.length < 2) return;
  const counter = bar.querySelector("output");
  let index = 1;
  function show(number) {
    const moveFocus = pages[index].contains(document.activeElement);
    index = (number + pages.length) % pages.length;
    pages.forEach((page, position) => { page.hidden = position !== index; });
    counter.value = String(index + 1).padStart(2, "0") + " / " + pages.length;
    if (book.hasAttribute("data-ready") && !moveFocus) {
      const caption = pages[index].querySelector("figcaption");
      book.querySelector('[role="status"]').textContent = counter.value + " · " + caption.textContent;
    }
    if (moveFocus) pages[index].querySelector("a").focus({preventScroll: true});
  }
  for (const button of bar.querySelectorAll("button")) {
    button.addEventListener("click", () => show(index + Number(button.dataset.page)));
  }
  book.addEventListener("keydown", event => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const destinations = {
      ArrowLeft: index - 1,
      ArrowRight: index + 1,
      Home: 0,
      End: pages.length - 1
    };
    if (!Object.hasOwn(destinations, event.key)) return;
    event.preventDefault();
    show(destinations[event.key]);
  });
  show(index);
  book.setAttribute("data-ready", "");
  bar.hidden = false;
});

// A reading aid for the synthetic spreadsheet, separate from the recorded app.
// Source row, local timestamp as printed, payee and amount in fen after row 443.
const sequence = document.querySelector(".sequence");
if (sequence) {
  const transfers = [
    [445, "2026-04-18 09:17:55", "泓麓汽配", 2608187],
    [469, "2026-04-19 10:54:25", "柘台包装", 5787023],
    [476, "2026-04-19 13:22:47", "晴渡仓储", 886242],
    [479, "2026-04-19 13:53:53", "潞林汽配", 608940],
    [497, "2026-04-19 17:52:11", "滩坪包装", 7817811],
    [510, "2026-04-20 10:16:16", "照岛运输", 9905667],
    [514, "2026-04-20 11:10:38", "皓渡实业", 799933],
    [536, "2026-04-20 15:39:39", "砂湾货运", 9657204],
    [697, "2026-04-21 16:19:20", "柘台包装", 5298833],
    [903, "2026-04-23 09:38:18", "皓渡实业", 4148078],
    [956, "2026-04-23 15:07:10", "沁麓果业", 4741868]
  ];
  const control = sequence.querySelector(".scrub");
  const range = control.querySelector("input");
  const position = control.querySelector("span");
  const buttons = control.querySelectorAll("button");
  const trail = sequence.querySelector(".past");
  const point = sequence.querySelector(".current");
  const sum = sequence.querySelector(".running");
  const cells = [...sequence.querySelectorAll("dd")];
  const formatter = new Intl.NumberFormat(document.documentElement.lang, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2
  });
  const money = fen => formatter.format(fen / 100);
  // The static view shows the eighth payment. Keep the same linear scale and
  // compare the running outflow with the incoming transfer at every step.
  function locate() {
    const count = range.valueAsNumber;
    let cumulative = 0;
    let path = "M18 282";
    for (let step = 1; step <= count; step++) {
      cumulative += transfers[step - 1][3];
      const x = 18 + step * 54;
      const y = Math.round(282 - cumulative / 210000);
      path += " H" + x + "V" + y;
      if (step === count) {
        point.setAttribute("cx", x);
        point.setAttribute("cy", y);
      }
    }
    trail.setAttribute("d", path);
    const [source, time, recipient, amount] = transfers[count - 1];
    const values = {amount: money(amount), recipient, when: time, source};
    sum.textContent = money(cumulative);
    cells.forEach(cell => { cell.textContent = values[cell.dataset.entry]; });
    position.textContent = String(count).padStart(2, "0") + " / " + transfers.length;
    range.setAttribute("aria-valuetext", [
      position.textContent, time, recipient, money(amount),
      sum.previousElementSibling.textContent + " " + sum.textContent,
      cells.at(-1).previousElementSibling.textContent + " " + source
    ].join(", "));
    for (const button of buttons) {
      const candidate = count + Number(button.dataset.shift);
      button.setAttribute("aria-disabled", String(candidate < 1 || candidate > transfers.length));
    }
  }
  for (const button of buttons) {
    button.addEventListener("click", () => {
      if (button.getAttribute("aria-disabled") === "true") return;
      range.valueAsNumber += Number(button.dataset.shift);
      locate();
      control.querySelector('[role="status"]').textContent = range.getAttribute("aria-valuetext");
    });
  }
  range.addEventListener("input", locate);
  locate();
  control.hidden = false;
  const reveal = () => {
    if (location.hash === "#sequence") sequence.open = true;
  };
  document.querySelector('a[href="#sequence"]').addEventListener("click", () => { sequence.open = true; });
  window.addEventListener("hashchange", reveal);
  reveal();
}

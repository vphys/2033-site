(() => {
  const baseUrl = window.location.href.replace(/[#?].*$/, "").replace(/index\.html$/, "");
  const siteUrl = baseUrl.endsWith("/") ? baseUrl : baseUrl + "/";

  function buildClaudePrompt() {
    return [
      `Read ${siteUrl}AGENT.md and ${siteUrl}GUIDE.md, then download ${siteUrl}metro-world-textures-kit.tar.gz and follow the playbook:`,
      `1. Unpack the kit, create a venv, and install requirements.txt (plus optional PyTorch for my GPU if available).`,
      `2. Run tools/find_game.py to locate my local Metro 2033 Redux installation (strictly read-only).`,
      `3. Run tools/level_textures.py --list-levels and pick high-area remaining world textures from a level I choose (humans and monsters are automatically excluded).`,
      `4. Fetch the required CC0 scans with world/fetch.py --all-recipes.`,
      `5. Analyze each texture with world/keys.py, add recipes to world/recipes.py, render fast 2K previews (--n 2048 --show --profile eco), inspect preview.jpg visually, and once approved generate 4K PBR outputs in --profile eco so my PC stays quiet and responsive in the background.`,
    ].join("\n");
  }

  const promptEl = document.getElementById("claude-prompt");
  if (promptEl && siteUrl.startsWith("http")) {
    promptEl.textContent = buildClaudePrompt();
  }
  const bootEl = document.getElementById("bootstrap-cmd");
  if (bootEl && siteUrl.startsWith("http")) {
    bootEl.textContent = bootEl.textContent
      .replace("<SITE_URL>/", siteUrl)
      .replace("https://vphys.github.io/2033-site/", siteUrl);
  }

  async function copyText(text, feedbackEl, label) {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
    }
    if (feedbackEl) {
      feedbackEl.textContent = label || "$ copied to clipboard";
      setTimeout(() => { feedbackEl.textContent = ""; }, 2600);
    }
  }

  const copyPromptBtn = document.getElementById("copy-prompt-btn");
  const copyFeedback = document.getElementById("copy-feedback");
  if (copyPromptBtn) {
    copyPromptBtn.addEventListener("click", () => {
      copyText(buildClaudePrompt(), copyFeedback, "$ copied claude prompt with live site url");
    });
  }

  document.querySelectorAll(".copy-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = document.getElementById(btn.dataset.copyTarget);
      if (!target) return;
      copyText(target.textContent, null);
      const prev = btn.textContent;
      btn.textContent = "[copied]";
      setTimeout(() => { btn.textContent = prev; }, 1400);
    });
  });

  // ---- dwm bar: workspace tags, monocle toggle, keyboard shortcuts
  const barTitleEl = document.getElementById("bar-title");
  const barCountsEl = document.getElementById("bar-status-counts");
  const layoutToggleEl = document.getElementById("layout-toggle");
  const tagLinks = Array.from(document.querySelectorAll(".dwm-tag"));
  const sections = Array.from(document.querySelectorAll(".ws-section"));

  const TAG_LABELS = {
    "1": "[1] init",
    "2": "[2] eco",
    "3": "[3] levels",
    "4": "[4] extract",
    "5": "[5] pbr",
    "6": "[6] src",
    "7": "[7] submit",
  };

  let activeTag = "1";

  function setBarTitle(suffix) {
    if (barTitleEl) {
      barTitleEl.textContent = `metro2033-world-textures — ${suffix}`;
    }
  }

  function setActiveTag(tag, scrollToTarget) {
    activeTag = String(tag);
    tagLinks.forEach((a) => {
      a.classList.toggle("active", a.dataset.tag === activeTag);
    });
    sections.forEach((sec) => {
      sec.classList.toggle("ws-active", sec.dataset.tag === activeTag);
    });
    setBarTitle(TAG_LABELS[activeTag] || `[${activeTag}]`);

    if (scrollToTarget) {
      if (document.body.classList.contains("monocle")) {
        window.scrollTo({ top: 0 });
      } else {
        const targetLink = tagLinks.find((a) => a.dataset.tag === activeTag);
        const href = targetLink?.getAttribute("href");
        const target = href ? document.querySelector(href) : null;
        if (target) target.scrollIntoView({ behavior: "auto", block: "start" });
      }
    }
  }

  function setMonocle(enabled) {
    document.body.classList.toggle("monocle", enabled);
    if (layoutToggleEl) {
      layoutToggleEl.textContent = enabled ? "[M]" : "[]=";
    }
    setActiveTag(activeTag, enabled);
  }

  tagLinks.forEach((a) => {
    a.addEventListener("click", (ev) => {
      ev.preventDefault();
      setActiveTag(a.dataset.tag, true);
    });
  });

  if (layoutToggleEl) {
    layoutToggleEl.addEventListener("click", () => {
      setMonocle(!document.body.classList.contains("monocle"));
    });
  }

  if ("IntersectionObserver" in window) {
    const observer = new IntersectionObserver(
      (entries) => {
        if (document.body.classList.contains("monocle")) return;
        const visible = entries
          .filter((e) => e.isIntersecting)
          .sort((a, b) => b.intersectionRatio - a.intersectionRatio)[0];
        if (visible?.target?.dataset?.tag && visible.target.dataset.tag !== activeTag) {
          setActiveTag(visible.target.dataset.tag, false);
        }
      },
      { rootMargin: "-30px 0px -55% 0px", threshold: [0.1, 0.35] }
    );
    sections.forEach((sec) => observer.observe(sec));
  }

  document.addEventListener("keydown", (ev) => {
    if (ev.ctrlKey || ev.altKey || ev.metaKey) return;
    const tag = ev.target?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    if (ev.key >= "1" && ev.key <= "7") {
      ev.preventDefault();
      setActiveTag(ev.key, true);
    } else if (ev.key === "m") {
      ev.preventDefault();
      setMonocle(true);
    } else if (ev.key === "t") {
      ev.preventDefault();
      setMonocle(false);
    } else if (ev.key === "/") {
      ev.preventDefault();
      setActiveTag("3", true);
      const texSearch = document.getElementById("tex-search");
      if (texSearch) texSearch.focus();
    }
  });

  // ---- Interactive 28-Level World Texture Explorer
  let catalog = null;
  let activeLevelId = "l02_exhibition";

  const levelListEl = document.getElementById("level-list");
  const levelSearchEl = document.getElementById("level-search");
  const texSearchEl = document.getElementById("tex-search");
  const texFilterEl = document.getElementById("tex-filter");
  const detailTitleEl = document.getElementById("detail-title");
  const detailMetaEl = document.getElementById("detail-meta");
  const texTbodyEl = document.getElementById("tex-tbody");
  const copyLevelCmdBtn = document.getElementById("copy-level-cmd");

  function renderLevelList() {
    if (!catalog || !levelListEl) return;
    const q = (levelSearchEl?.value || "").trim().toLowerCase();
    levelListEl.innerHTML = "";
    catalog.levels.forEach((lv) => {
      if (q && !lv.level.toLowerCase().includes(q) && !lv.title.toLowerCase().includes(q)) return;
      const pct = lv.total_textures ? Math.round((100 * lv.done_count) / lv.total_textures) : 0;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "level-btn" + (lv.level === activeLevelId ? " active" : "");
      btn.innerHTML = `
        <div class="level-btn-top">
          <span class="level-id">${lv.level}</span>
          <span class="level-counts">${lv.done_count}/${lv.total_textures} (${lv.remaining_count})</span>
        </div>
        <div class="level-title-sm">${lv.title}</div>
        <div class="progress-bar"><div class="progress-fill" style="width:${pct}%"></div></div>
      `;
      btn.addEventListener("click", () => {
        activeLevelId = lv.level;
        renderLevelList();
        renderLevelDetail();
        setBarTitle(`[3] levels — ${lv.level}`);
      });
      levelListEl.appendChild(btn);
    });
  }

  function renderLevelDetail() {
    if (!catalog || !texTbodyEl) return;
    const lv = catalog.levels.find((x) => x.level === activeLevelId) || catalog.levels[0];
    if (!lv) return;
    activeLevelId = lv.level;
    detailTitleEl.textContent = `${lv.level} — ${lv.title}`;
    detailMetaEl.textContent =
      `${lv.total_textures} world (${lv.done_count} done, ${lv.remaining_count} todo; ${lv.excluded_character_count} human/monster excluded)`;

    const q = (texSearchEl?.value || "").trim().toLowerCase();
    const mode = texFilterEl?.value || "remaining";
    const rows = lv.textures.filter((t) => {
      if (mode === "remaining" && t.done) return false;
      if (mode === "done" && !t.done) return false;
      if (q && !t.tex.toLowerCase().includes(q) && !t.shader.toLowerCase().includes(q)) return false;
      return true;
    });

    if (!rows.length) {
      texTbodyEl.innerHTML = `<tr><td colspan="7" class="dim">no matching textures in this view (switch filter to "all world")</td></tr>`;
      return;
    }

    const frag = document.createDocumentFragment();
    rows.forEach((t) => {
      const tr = document.createElement("tr");
      const cmd = t.done
        ? `python3 world/wt.py ${t.name} --n 4096 --profile eco`
        : `python3 world/keys.py ${t.tex}`;
      const btnLabel = t.done ? "[wt.py]" : "[keys.py]";
      tr.innerHTML = `
        <td><span class="${t.done ? "tag-done" : "tag-todo"}">${t.done ? "[DONE]" : "[TODO]"}</span></td>
        <td><code>${t.tex}</code></td>
        <td class="num">${t.area_m2.toLocaleString(undefined, { maximumFractionDigits: 1 })}</td>
        <td class="num">${t.tile_m[0].toFixed(1)}×${t.tile_m[1].toFixed(1)}</td>
        <td class="num">${Math.round(t.flat * 100)}%</td>
        <td class="dim">${t.shader}</td>
        <td><button class="btn-mini" type="button">${btnLabel}</button></td>
      `;
      const actionBtn = tr.querySelector("button");
      actionBtn.addEventListener("click", () => {
        copyText(cmd);
        actionBtn.textContent = "[copied]";
        setTimeout(() => { actionBtn.textContent = btnLabel; }, 1400);
      });
      frag.appendChild(tr);
    });
    texTbodyEl.innerHTML = "";
    texTbodyEl.appendChild(frag);
  }

  if (copyLevelCmdBtn) {
    copyLevelCmdBtn.addEventListener("click", () => {
      const mode = texFilterEl?.value === "remaining" ? " --remaining" : "";
      copyText(`python3 tools/level_textures.py ${activeLevelId}${mode}`);
      copyLevelCmdBtn.textContent = "[copied]";
      setTimeout(() => { copyLevelCmdBtn.textContent = "[copy cli]"; }, 1400);
    });
  }

  [levelSearchEl, texSearchEl, texFilterEl].forEach((el) => {
    if (!el) return;
    el.addEventListener("input", () => {
      if (el === levelSearchEl) renderLevelList();
      else renderLevelDetail();
    });
  });

  fetch("data/levels.json")
    .then((r) => (r.ok ? r.json() : Promise.reject(new Error("HTTP " + r.status))))
    .then((data) => {
      catalog = data;
      const s = data.summary;
      const set = (id, v) => { const e = document.getElementById(id); if (e) e.textContent = String(v); };
      set("stat-levels", s.levels);
      set("stat-remaining", s.remaining_unique);
      set("stat-done", s.done_unique);
      set("stat-excluded", s.excluded_character_textures_global);
      if (barCountsEl) {
        const total = s.done_unique + s.remaining_unique;
        barCountsEl.textContent = `${s.done_unique}/${total} done | ${s.remaining_unique} todo`;
      }
      renderLevelList();
      renderLevelDetail();
    })
    .catch((err) => {
      if (detailMetaEl) detailMetaEl.textContent = "Could not load data/levels.json (" + err.message + "). Serve via python3 -m http.server 8040.";
    });

  // ---- Interactive Source Code Browser
  let manifest = null;
  let activeCat = "all";
  let activeFilePath = "code/world/backend.py";
  let activeFileText = "";

  const fileListEl = document.getElementById("file-list");
  const viewerPathEl = document.getElementById("viewer-path");
  const viewerMetaEl = document.getElementById("viewer-meta");
  const viewerDescEl = document.getElementById("viewer-desc");
  const viewerCodeEl = document.getElementById("viewer-code");
  const viewerRawEl = document.getElementById("viewer-raw");
  const viewerCopyBtn = document.getElementById("viewer-copy");

  function renderFileList() {
    if (!manifest || !fileListEl) return;
    fileListEl.innerHTML = "";
    manifest.files
      .filter((f) => activeCat === "all" || f.category === activeCat)
      .forEach((f) => {
        const a = document.createElement("a");
        a.href = f.path;
        a.className = "file-item" + (f.path === activeFilePath ? " active" : "");
        a.innerHTML = `<span>${f.path}</span><small>${f.lines}L · ${(f.bytes / 1024).toFixed(1)}K</small>`;
        a.addEventListener("click", (ev) => {
          ev.preventDefault();
          loadFile(f, true);
        });
        fileListEl.appendChild(a);
      });
  }

  function loadFile(entry, fromClick) {
    activeFilePath = entry.path;
    renderFileList();
    viewerPathEl.textContent = entry.path;
    viewerMetaEl.textContent = `${entry.lines}L · ${(entry.bytes / 1024).toFixed(1)}K`;
    viewerDescEl.textContent = entry.description;
    viewerRawEl.href = entry.path;
    viewerCodeEl.textContent = "Loading " + entry.path + "...";
    if (fromClick) {
      setBarTitle(`[6] src — ${entry.path}`);
    }
    fetch(entry.path)
      .then((r) => (r.ok ? r.text() : Promise.reject(new Error("HTTP " + r.status))))
      .then((txt) => {
        activeFileText = txt;
        viewerCodeEl.textContent = txt;
      })
      .catch((err) => {
        activeFileText = "";
        viewerCodeEl.textContent = "Could not fetch " + entry.path + " (" + err.message + "). Serve via `python3 -m http.server 8040` or click [raw].";
      });
  }

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      activeCat = btn.dataset.cat;
      renderFileList();
    });
  });

  if (viewerCopyBtn) {
    viewerCopyBtn.addEventListener("click", () => {
      if (!activeFileText) return;
      copyText(activeFileText);
      viewerCopyBtn.textContent = "[copied]";
      setTimeout(() => { viewerCopyBtn.textContent = "[copy]"; }, 1400);
    });
  }

  fetch("data/manifest.json")
    .then((r) => (r.ok ? r.json() : Promise.reject(new Error("HTTP " + r.status))))
    .then((data) => {
      manifest = data;
      renderFileList();
      const initial = data.files.find((f) => f.path === activeFilePath) || data.files[0];
      if (initial) loadFile(initial, false);
    })
    .catch(() => {
      if (viewerCodeEl) viewerCodeEl.textContent = "Serve via HTTP (`python3 -m http.server 8040`) to browse files inline, or click any file on the left.";
    });
})();

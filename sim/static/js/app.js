/* global API, VoiceRecorder */
(function () {
  "use strict";

  const VIEW_META = {
    dashboard: {
      title: "Dashboard",
      subtitle: "Overview of field visits, reminders, and master customer records",
    },
    "new-visit": {
      title: "New Visit",
      subtitle: "Record voice notes, transcribe with Whisper, and extract structured customer visits",
    },
    "upload-audio": {
      title: "Upload Audio",
      subtitle: "Upload existing audio files in common formats for playback, transcription, and extraction",
    },
    customers: {
      title: "Customer Details",
      subtitle: "Search the master dataset (T2 Data), test name matching, and save manual corrections",
    },
    history: {
      title: "Visit History",
      subtitle: "Browse, inspect, edit, re-link, and delete saved visit records",
    },
    "follow-ups": {
      title: "Follow-ups",
      subtitle: "Track scheduled follow-ups and draft grounded WhatsApp / Email messages (English & Telugu)",
    },
  };

  const state = {
    config: null,
    clients: [],
    products: [],
    extractedVisits: [],
    currentAudio: null, // { blob, filename, uploadedId, playbackUrl }
    selectedUploadFile: null,
    fuFilter: "pending",
    currentDraftId: null,
    visitsCache: [],
  };

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  function esc(str) {
    if (str == null) return "";
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function toast(msg, type = "info") {
    const wrap = $("#toastContainer");
    const el = document.createElement("div");
    el.className = `toast ${type === "error" ? "error" : type === "ok" ? "ok" : ""}`;
    el.textContent = msg;
    wrap.appendChild(el);
    setTimeout(() => el.remove(), 4200);
  }

  function setStatusNote(el, msg, kind = "") {
    if (!el) return;
    if (!msg) {
      el.classList.add("hidden");
      el.textContent = "";
      return;
    }
    el.className = `status-note mt-12 ${kind}`;
    el.textContent = msg;
    el.classList.remove("hidden");
  }

  function formatBytes(bytes) {
    if (!bytes) return "0 B";
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }

  function formatTimer(secs) {
    const m = String(Math.floor(secs / 60)).padStart(2, "0");
    const s = String(secs % 60).padStart(2, "0");
    return `${m}:${s}`;
  }

  function moodPill(mood) {
    const map = {
      positive: ["pill-ok", "Positive"],
      neutral: ["pill-neutral", "Neutral"],
      at_risk: ["pill-err", "At Risk"],
      unclear: ["pill-warn", "Unclear"],
    };
    const [cls, label] = map[mood] || map.unclear;
    return `<span class="pill ${cls}">${label}</span>`;
  }

  function matchPill(status, isAmbiguous) {
    if (isAmbiguous || status === "ambiguous") {
      return `<span class="pill pill-warn">Ambiguous</span>`;
    }
    if (status === "matched") {
      return `<span class="pill pill-ok">Matched</span>`;
    }
    return `<span class="pill pill-info">NEW / Unmatched</span>`;
  }

  function statusPill(status) {
    const map = {
      Active: "pill-ok",
      Dormant: "pill-warn",
      Prospect: "pill-info",
    };
    return `<span class="pill ${map[status] || "pill-neutral"}">${esc(status || "Unspecified")}</span>`;
  }

  function openModal(title, htmlContent) {
    $("#modalTitle").textContent = title;
    $("#modalBody").innerHTML = htmlContent;
    $("#modalBackdrop").classList.remove("hidden");
  }

  function closeModal() {
    $("#modalBackdrop").classList.add("hidden");
    $("#modalBody").innerHTML = "";
  }

  function switchView(viewName) {
    if (!VIEW_META[viewName]) viewName = "dashboard";
    $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === viewName));
    $$(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${viewName}`));
    $("#pageTitle").textContent = VIEW_META[viewName].title;
    $("#pageSubtitle").textContent = VIEW_META[viewName].subtitle;

    // Close mobile sidebar
    $("#sidebar").classList.remove("open");
    $("#sidebarOverlay").classList.remove("open");

    if (viewName === "dashboard") loadDashboard();
    if (viewName === "upload-audio") loadAudioLibrary();
    if (viewName === "customers") loadClients();
    if (viewName === "history") loadVisitHistory();
    if (viewName === "follow-ups") loadFollowUps();
  }

  function initials(name) {
    const words = String(name || "?").trim().split(/\s+/).filter(Boolean);
    if (!words.length) return "?";
    return (words[0][0] + (words[1] ? words[1][0] : (words[0][1] || ""))).toUpperCase();
  }

  function renderBarChart(container, dataObj, colorMap = {}) {
    if (!container) return;
    const entries = Object.entries(dataObj || {});
    if (!entries.length) {
      container.innerHTML = `<div class="empty-state">No data available yet.</div>`;
      return;
    }
    const maxVal = Math.max(...entries.map(([, v]) => Number(v) || 0), 1);
    container.innerHTML = entries
      .map(([label, val]) => {
        const pct = Math.round(((Number(val) || 0) / maxVal) * 100);
        const cls = colorMap[label] || "";
        return `
          <div class="bar-row">
            <div class="bar-label" title="${esc(label)}">${esc(label)}</div>
            <div class="bar-track"><div class="bar-fill ${cls}" style="width:${pct}%"></div></div>
            <div class="bar-val">${esc(val)}</div>
          </div>
        `;
      })
      .join("");
  }

  // ---------------- Config & Init ----------------
  async function loadConfigStatus() {
    try {
      const cfg = await API.getConfigStatus();
      state.config = cfg;
      $("#sidebarRefDate").textContent = cfg.reference_date;
      $("#refDatePill").innerHTML = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg><span>Ref: ${esc(cfg.reference_date_label)}</span>`;
      $("#extractRefBadge").textContent = `Ref: ${cfg.reference_date}`;
      $("#allowedFormatsHint").textContent = (cfg.allowed_audio_extensions || []).map((e) => e.toUpperCase()).join(", ");

      const sttLabel = cfg.stt_provider === "gemini" ? "Gemini STT" : "Whisper STT";
      const llmLabel = cfg.llm_provider === "gemini" ? "Gemini LLM" : "LLM API";
      const statusHtml = `
        <div class="status-dot-row"><span class="dot ${cfg.dataset_loaded ? "ok" : "err"}"></span><span>Dataset: ${cfg.dataset_loaded ? "Loaded" : "Error"}</span></div>
        <div class="status-dot-row"><span class="dot ${cfg.stt_configured ? "ok" : "warn"}"></span><span>${sttLabel}: ${cfg.stt_configured ? "Ready" : "Key Missing"}</span></div>
        <div class="status-dot-row"><span class="dot ${cfg.llm_configured ? "ok" : "warn"}"></span><span>${llmLabel}: ${cfg.llm_configured ? "Ready" : "Key Missing"}</span></div>
      `;
      $("#sidebarStatusStack").innerHTML = statusHtml;

      const banner = $("#apiConfigBanner");
      if (!cfg.stt_configured || !cfg.llm_configured) {
        banner.classList.remove("hidden");
      } else {
        banner.classList.add("hidden");
      }
    } catch (err) {
      toast(`Failed to load app configuration: ${err.message}`, "error");
    }
  }

  async function ensureMasterClients() {
    if (state.clients.length) return state.clients;
    const res = await API.getClients();
    state.clients = res.clients || [];
    state.products = res.products || [];
    return state.clients;
  }

  // ---------------- Dashboard ----------------
  async function loadDashboard() {
    try {
      const data = await API.getDashboard();
      const v = data.visits;
      const c = data.customers;

      const badge = $("#navFollowUpBadge");
      if (v.pending_follow_ups > 0) {
        badge.textContent = v.pending_follow_ups;
        badge.classList.remove("hidden");
      } else {
        badge.classList.add("hidden");
      }

      $("#dashboardKpis").innerHTML = `
        <div class="kpi-card">
          <div class="kpi-top">
            <div>
              <div class="kpi-label">Total Logged Visits</div>
              <div class="kpi-value accent">${v.total}</div>
            </div>
            <div class="kpi-icon"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/></svg></div>
          </div>
          <div class="kpi-meta">${v.matched} matched · ${v.ambiguous} ambiguous · ${v.unmatched} new</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-top">
            <div>
              <div class="kpi-label">Pending Follow-ups</div>
              <div class="kpi-value ${v.overdue_follow_ups > 0 ? "danger" : ""}">${v.pending_follow_ups}</div>
            </div>
            <div class="kpi-icon ${v.overdue_follow_ups > 0 ? "red" : "amber"}"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg></div>
          </div>
          <div class="kpi-meta">${v.overdue_follow_ups} overdue · ${v.due_today_follow_ups} today · ${v.upcoming_follow_ups} upcoming</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-top">
            <div>
              <div class="kpi-label">Master Clients (T2 Data)</div>
              <div class="kpi-value">${c.total_master_clients}</div>
            </div>
            <div class="kpi-icon navy"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/></svg></div>
          </div>
          <div class="kpi-meta">${c.status_breakdown.Active || 0} active · ${c.status_breakdown.Dormant || 0} dormant · ${c.status_breakdown.Prospect || 0} prospects</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-top">
            <div>
              <div class="kpi-label">Catalog Products</div>
              <div class="kpi-value">${c.total_products}</div>
            </div>
            <div class="kpi-icon green"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="m7.5 4.27 9 5.15"/><path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z"/></svg></div>
          </div>
          <div class="kpi-meta">${v.unique_clients_visited} master clients visited so far</div>
        </div>
      `;

      // Recent visits
      if (!data.recent_visits.length) {
        $("#recentVisitsList").innerHTML = `
          <div class="empty-state">
            No visits logged yet. Use <strong>New Visit</strong> or <strong>Upload Audio</strong> to record and process your first field visit.
          </div>`;
      } else {
        $("#recentVisitsList").innerHTML = data.recent_visits
          .map(
            (item) => `
            <div class="list-item clickable-row" data-open-visit="${item.id}">
              <div class="avatar-circle">${esc(initials(item.client_name))}</div>
              <div class="list-item-main">
                <div class="list-item-title">
                  <span>${esc(item.client_name)}</span>
                  <span class="pill pill-outline">${esc(item.client_id)}</span>
                  ${matchPill(item.match_status, item.is_ambiguous)}
                  ${moodPill(item.mood)}
                </div>
                <div class="list-item-sub">${esc(item.summary || "No summary recorded.")}</div>
                <div class="list-item-sub small">Visit: ${esc(item.visit_date)}${item.follow_up_date ? ` · Follow-up: ${esc(item.follow_up_date)}` : " · Follow-up: blank"}</div>
              </div>
            </div>`
          )
          .join("");
        $$("#recentVisitsList [data-open-visit]").forEach((el) =>
          el.addEventListener("click", () => openVisitDetailModal(Number(el.dataset.openVisit)))
        );
      }

      // Follow-up reminders
      if (!data.follow_up_reminders.length) {
        $("#dashboardFollowUps").innerHTML = `<div class="empty-state">No pending follow-up reminders scheduled.</div>`;
      } else {
        $("#dashboardFollowUps").innerHTML = data.follow_up_reminders
          .map((fu) => {
            const bClass = fu.due_bucket === "overdue" ? "pill-err" : fu.due_bucket === "today" ? "pill-warn" : "pill-info";
            const bLabel = fu.due_bucket === "overdue" ? "Overdue" : fu.due_bucket === "today" ? "Due Today" : "Upcoming";
            return `
              <div class="list-item clickable-row" data-open-visit="${fu.id}">
                <div class="list-item-main">
                  <div class="list-item-title">
                    <span>${esc(fu.client_name)}</span>
                    <span class="pill ${bClass}">${bLabel}: ${esc(fu.follow_up_date)}</span>
                  </div>
                  <div class="list-item-sub">${esc(fu.next_action || fu.summary || "Follow up pending.")}</div>
                </div>
              </div>`;
          })
          .join("");
        $$("#dashboardFollowUps [data-open-visit]").forEach((el) =>
          el.addEventListener("click", () => openVisitDetailModal(Number(el.dataset.openVisit)))
        );
      }

      renderBarChart($("#statusChart"), c.status_breakdown, { Active: "green", Dormant: "amber", Prospect: "" });
      renderBarChart($("#languageChart"), c.language_breakdown, { Telugu: "", Hindi: "navy", English: "green" });
      renderBarChart($("#moodChart"), v.mood_breakdown, { positive: "green", neutral: "slate", at_risk: "red", unclear: "amber" });
      renderBarChart($("#productDemandChart"), c.product_demand, {});

      // Attention queue (real dataset dormant / open notes)
      if (!c.attention_queue.length) {
        $("#attentionQueueList").innerHTML = `<div class="empty-state">No dormant or open-note clients.</div>`;
      } else {
        $("#attentionQueueList").innerHTML = c.attention_queue
          .map(
            (cl) => `
            <div class="list-item clickable-row" data-open-client="${esc(cl.client_id)}">
              <div class="avatar-circle ${cl.status === "Dormant" ? "dormant" : cl.status === "Active" ? "active" : ""}">${esc(initials(cl.company))}</div>
              <div class="list-item-main">
                <div class="list-item-title">
                  <span>${esc(cl.company)}</span>
                  <span class="pill pill-outline">${esc(cl.client_id)}</span>
                  ${statusPill(cl.status)}
                </div>
                <div class="list-item-sub">${esc(cl.open_note)} · ${esc(cl.city)}</div>
                <div class="list-item-sub small">Last dataset visit: ${esc(cl.last_visit_date || "N/A")}${cl.days_since_last_visit != null ? ` (${cl.days_since_last_visit} days ago)` : ""}</div>
              </div>
            </div>`
          )
          .join("");
        $$("#attentionQueueList [data-open-client]").forEach((el) =>
          el.addEventListener("click", () => openClientModal(el.dataset.openClient))
        );
      }
    } catch (err) {
      toast(`Dashboard load error: ${err.message}`, "error");
    }
  }

  // ---------------- New Visit / Recorder ----------------
  const recorder = new VoiceRecorder({
    onTick: (secs) => {
      $("#recordTimer").textContent = formatTimer(secs);
    },
    onStop: ({ blob, filename, mimeType }) => {
      state.currentAudio = { blob, filename, mimeType, uploadedId: null, playbackUrl: null };
      const url = URL.createObjectURL(blob);
      $("#recordedAudioPlayer").src = url;
      $("#recordedFileMeta").textContent = `${filename} · ${formatBytes(blob.size)} (${mimeType})`;
      $("#recordedPlaybackWrap").classList.remove("hidden");
      $("#recordStatusPill").className = "pill pill-ok";
      $("#recordStatusPill").textContent = "Recorded";
      $("#recordDot").classList.remove("recording");
      $("#recorderBox")?.classList.remove("is-recording");
      $("#startRecordBtn").classList.remove("hidden");
      $("#stopRecordBtn").classList.add("hidden");
      $("#clearRecordBtn").classList.remove("hidden");
      $("#uploadAndProcessBtn").disabled = false;
      $("#uploadOnlyBtn").disabled = false;
      setStatusNote($("#newVisitAudioStatus"), "Recording ready. Click 'Transcribe & Extract (AI)' or 'Save Audio Only'.", "success");
    },
    onError: (msg) => {
      setStatusNote($("#newVisitAudioStatus"), msg, "error");
      $("#recordStatusPill").className = "pill pill-err";
      $("#recordStatusPill").textContent = "Error";
      $("#recordDot").classList.remove("recording");
      $("#recorderBox")?.classList.remove("is-recording");
      $("#startRecordBtn").classList.remove("hidden");
      $("#stopRecordBtn").classList.add("hidden");
    },
  });

  function setupNewVisitHandlers() {
    $("#startRecordBtn").addEventListener("click", async () => {
      setStatusNote($("#newVisitAudioStatus"), "");
      const ok = await recorder.start();
      if (ok) {
        $("#recordStatusPill").className = "pill pill-err";
        $("#recordStatusPill").textContent = "Recording";
        $("#recordDot").classList.add("recording");
        $("#recorderBox")?.classList.add("is-recording");
        $("#startRecordBtn").classList.add("hidden");
        $("#stopRecordBtn").classList.remove("hidden");
        $("#clearRecordBtn").classList.add("hidden");
      }
    });

    $("#stopRecordBtn").addEventListener("click", () => recorder.stop());

    $("#clearRecordBtn").addEventListener("click", () => {
      recorder.reset();
      state.currentAudio = null;
      $("#recordedPlaybackWrap").classList.add("hidden");
      $("#recordedAudioPlayer").src = "";
      $("#clearRecordBtn").classList.add("hidden");
      $("#uploadAndProcessBtn").disabled = true;
      $("#uploadOnlyBtn").disabled = true;
      $("#recordStatusPill").className = "pill pill-neutral";
      $("#recordStatusPill").textContent = "Ready";
      $("#recorderBox")?.classList.remove("is-recording");
      setStatusNote($("#newVisitAudioStatus"), "");
    });

    $("#uploadOnlyBtn").addEventListener("click", async () => {
      if (!state.currentAudio) return;
      try {
        $("#uploadOnlyBtn").disabled = true;
        setStatusNote($("#newVisitAudioStatus"), "Uploading audio...", "");
        const uploaded = await API.uploadAudio(state.currentAudio.blob, state.currentAudio.filename, "record");
        state.currentAudio.uploadedId = uploaded.id;
        state.currentAudio.playbackUrl = uploaded.playback_url;
        setStatusNote($("#newVisitAudioStatus"), `Saved audio file #${uploaded.id} (${uploaded.original_filename}).`, "success");
        toast("Recording saved to Audio Library.", "ok");
      } catch (err) {
        setStatusNote($("#newVisitAudioStatus"), err.message, "error");
      } finally {
        $("#uploadOnlyBtn").disabled = false;
      }
    });

    $("#uploadAndProcessBtn").addEventListener("click", async () => {
      if (!state.currentAudio) return;
      const lang = $("#newVisitLangSelect").value;
      try {
        $("#uploadAndProcessBtn").disabled = true;
        setStatusNote($("#newVisitAudioStatus"), "Uploading audio and transcribing with Whisper API...", "");
        let audioId = state.currentAudio.uploadedId;
        if (!audioId) {
          const uploaded = await API.uploadAudio(state.currentAudio.blob, state.currentAudio.filename, "record");
          audioId = uploaded.id;
          state.currentAudio.uploadedId = audioId;
          state.currentAudio.playbackUrl = uploaded.playback_url;
        }
        const res = await API.processAudio(audioId, lang);
        $("#transcriptInput").value = res.transcript || "";
        setStatusNote($("#newVisitAudioStatus"), `Transcribed (${res.detected_language}) & extracted ${res.visits.length} visit record(s).`, "success");
        await renderExtractedVisits(res);
      } catch (err) {
        setStatusNote($("#newVisitAudioStatus"), err.message, "error");
        toast(err.message, "error");
      } finally {
        $("#uploadAndProcessBtn").disabled = false;
      }
    });

    $("#extractFromTranscriptBtn").addEventListener("click", async () => {
      const text = $("#transcriptInput").value.trim();
      if (!text) {
        setStatusNote($("#extractionBanner"), "Please record audio or enter a transcript first.", "warn");
        return;
      }
      try {
        $("#extractFromTranscriptBtn").disabled = true;
        setStatusNote($("#extractionBanner"), "Running AI extraction & customer matching...", "");
        const audioId = state.currentAudio ? state.currentAudio.uploadedId : null;
        const res = await API.extractFromTranscript(text, audioId);
        await renderExtractedVisits(res);
        setStatusNote(
          $("#extractionBanner"),
          `Quality: ${res.audio_quality}${res.quality_note ? ` — ${res.quality_note}` : ""}. Extracted ${res.visits.length} visit record(s).`,
          res.audio_quality === "unclear" ? "warn" : "success"
        );
      } catch (err) {
        setStatusNote($("#extractionBanner"), err.message, "error");
        toast(err.message, "error");
      } finally {
        $("#extractFromTranscriptBtn").disabled = false;
      }
    });

    $("#openManualVisitBtn").addEventListener("click", async () => {
      await ensureMasterClients();
      openManualVisitModal();
    });

    $("#saveAllExtractedBtn").addEventListener("click", async () => {
      if (!state.extractedVisits.length) return;
      try {
        const payloads = collectExtractedFormPayloads();
        const res = await API.createVisitsBulk(payloads);
        toast(`Saved ${res.saved_count} visit record(s).`, "ok");
        state.extractedVisits = [];
        $("#extractedResultsSection").classList.add("hidden");
        loadDashboard();
      } catch (err) {
        toast(`Could not save visits: ${err.message}`, "error");
      }
    });

    $("#clearExtractedBtn").addEventListener("click", () => {
      state.extractedVisits = [];
      $("#extractedResultsSection").classList.add("hidden");
    });
  }

  async function renderExtractedVisits(apiResult) {
    await ensureMasterClients();
    state.extractedVisits = apiResult.visits || [];
    const section = $("#extractedResultsSection");
    const container = $("#extractedCardsContainer");
    $("#extractedCount").textContent = state.extractedVisits.length;

    if (!state.extractedVisits.length) {
      section.classList.remove("hidden");
      $("#extractedMeta").textContent = apiResult.quality_note || "No customer visits could be extracted from this transcript.";
      container.innerHTML = `<div class="empty-state">${esc(apiResult.quality_note || "Audio/transcript was unclear or contained no identifiable visit details.")}</div>`;
      $("#saveAllExtractedBtn").disabled = true;
      return;
    }

    $("#saveAllExtractedBtn").disabled = false;
    $("#extractedMeta").textContent = `Language: ${apiResult.source_language || "auto"} · Audio quality: ${apiResult.audio_quality || "clear"} · Reference date: ${apiResult.reference_date}`;
    section.classList.remove("hidden");

    const clientOptions = (selectedId) => {
      const opts = [`<option value="NEW" ${!selectedId || selectedId === "NEW" ? "selected" : ""}>NEW / UNMATCHED (not in dataset)</option>`];
      for (const c of state.clients) {
        const sel = selectedId && selectedId.toUpperCase() === c.client_id.toUpperCase() ? "selected" : "";
        opts.push(`<option value="${esc(c.client_id)}" ${sel}>${esc(c.client_id)} — ${esc(c.company)} (${esc(c.contact_person)}, ${esc(c.city)})</option>`);
      }
      return opts.join("");
    };

    container.innerHTML = state.extractedVisits
      .map((v, idx) => {
        const cardCls = v.is_ambiguous ? "ambiguous" : v.match_status === "unmatched" ? "unmatched" : "";
        const candHtml = (v.match_candidates && v.match_candidates.length && v.is_ambiguous)
          ? `<div class="chip-row mt-8">${v.match_candidates
              .slice(0, 4)
              .map(
                (c) => `<button type="button" class="chip" data-pick-cand="${idx}" data-cand-id="${esc(c.client_id)}" data-cand-name="${esc(c.company)}">Use ${esc(c.client_id)}: ${esc(c.company)} (${Math.round(c.score * 100)}%)</button>`
              )
              .join("")}</div>`
          : "";

        return `
          <div class="extracted-card ${cardCls}" data-ext-idx="${idx}">
            <div class="card-header">
              <div>
                <div class="list-item-title">
                  <span>Visit #${idx + 1}: ${esc(v.raw_mentioned_name || v.client_name || "Unnamed")}</span>
                  ${matchPill(v.match_status, v.is_ambiguous)}
                </div>
                <div class="muted small mt-8">${esc(v.match_reason || "")}</div>
                ${candHtml}
              </div>
              <button type="button" class="btn btn-primary btn-sm" data-save-one="${idx}">Save</button>
            </div>

            <div class="form-grid-2">
              <div>
                <label class="field-label">Link Master Client</label>
                <select class="select" data-field="client_id">${clientOptions(v.client_id)}</select>
              </div>
              <div>
                <label class="field-label">Client Name</label>
                <input class="input" data-field="client_name" value="${esc(v.client_name)}" />
              </div>
              <div>
                <label class="field-label">Visit Date</label>
                <input class="input" type="date" data-field="visit_date" value="${esc(v.visit_date)}" />
              </div>
              <div>
                <label class="field-label">Follow-up Date (blank if none)</label>
                <input class="input" type="date" data-field="follow_up_date" value="${esc(v.follow_up_date || "")}" />
              </div>
              <div>
                <label class="field-label">Mood</label>
                <select class="select" data-field="mood">
                  ${["positive", "neutral", "at_risk", "unclear"]
                    .map((m) => `<option value="${m}" ${v.mood === m ? "selected" : ""}>${m}</option>`)
                    .join("")}
                </select>
              </div>
              <div>
                <label class="field-label">Matched Products</label>
                <input class="input" data-field="matched_products" value="${esc((v.matched_products || []).join("; "))}" placeholder="None detected" />
              </div>
            </div>

            <div class="mt-12">
              <label class="field-label">Summary (max 2 sentences)</label>
              <textarea class="textarea" rows="2" data-field="summary">${esc(v.summary)}</textarea>
            </div>
            <div class="form-grid-2 mt-12">
              <div>
                <label class="field-label">Requirements (semicolon separated)</label>
                <textarea class="textarea" rows="2" data-field="requirements">${esc((v.requirements || []).join("; "))}</textarea>
              </div>
              <div>
                <label class="field-label">Concerns (semicolon separated)</label>
                <textarea class="textarea" rows="2" data-field="concerns">${esc((v.concerns || []).join("; "))}</textarea>
              </div>
            </div>
            <div class="mt-12">
              <label class="field-label">Next Action</label>
              <input class="input" data-field="next_action" value="${esc(v.next_action)}" />
            </div>
          </div>`;
      })
      .join("");

    // Bind candidate quick-pick buttons
    $$("[data-pick-cand]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = btn.dataset.pickCand;
        const card = container.querySelector(`[data-ext-idx="${idx}"]`);
        card.querySelector('[data-field="client_id"]').value = btn.dataset.candId;
        card.querySelector('[data-field="client_name"]').value = btn.dataset.candName;
        card.classList.remove("ambiguous", "unmatched");
        toast(`Linked Visit #${Number(idx) + 1} to ${btn.dataset.candId} (${btn.dataset.candName}).`, "ok");
      });
    });

    // Auto-fill canonical company when selecting from dropdown
    $$('[data-ext-idx] [data-field="client_id"]').forEach((sel) => {
      sel.addEventListener("change", () => {
        const card = sel.closest("[data-ext-idx]");
        const cid = sel.value;
        const cl = state.clients.find((c) => c.client_id === cid);
        if (cl) {
          card.querySelector('[data-field="client_name"]').value = cl.company;
          card.classList.remove("ambiguous", "unmatched");
        }
      });
    });

    // Save individual extracted visit
    $$("[data-save-one]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const idx = Number(btn.dataset.saveOne);
        const payload = collectCardPayload(container.querySelector(`[data-ext-idx="${idx}"]`), state.extractedVisits[idx]);
        try {
          await API.createVisit(payload);
          btn.textContent = "Saved ✓";
          btn.disabled = true;
          toast(`Saved visit for ${payload.client_name}.`, "ok");
          loadDashboard();
        } catch (err) {
          toast(`Save failed: ${err.message}`, "error");
        }
      });
    });
  }

  function collectCardPayload(card, baseObj) {
    const val = (f) => (card.querySelector(`[data-field="${f}"]`)?.value || "").trim();
    const cid = val("client_id") || "NEW";
    return {
      audio_file_id: baseObj.audio_file_id || null,
      client_id: cid,
      client_name: val("client_name") || baseObj.raw_mentioned_name || "Unknown",
      raw_mentioned_name: baseObj.raw_mentioned_name || val("client_name"),
      match_status: cid.startsWith("CL") ? "matched" : (baseObj.is_ambiguous ? "ambiguous" : "unmatched"),
      match_confidence: baseObj.match_confidence,
      match_reason: cid.startsWith("CL") ? `Matched to ${cid}` : baseObj.match_reason,
      match_candidates: baseObj.match_candidates || [],
      visit_date: val("visit_date") || (state.config && state.config.reference_date) || "2026-12-22",
      follow_up_date: val("follow_up_date"),
      mood: val("mood") || "unclear",
      summary: val("summary"),
      requirements: val("requirements"),
      concerns: val("concerns"),
      matched_products: val("matched_products"),
      next_action: val("next_action"),
      transcript: baseObj.transcript || $("#transcriptInput").value.trim(),
      source_language: baseObj.source_language || "",
      is_ambiguous: cid.startsWith("CL") ? false : Boolean(baseObj.is_ambiguous),
    };
  }

  function collectExtractedFormPayloads() {
    const container = $("#extractedCardsContainer");
    return state.extractedVisits.map((baseObj, idx) =>
      collectCardPayload(container.querySelector(`[data-ext-idx="${idx}"]`), baseObj)
    );
  }

  // ---------------- Manual Visit Modal ----------------
  function openManualVisitModal() {
    const refDate = (state.config && state.config.reference_date) || "2026-12-22";
    const clientOpts = [`<option value="NEW">NEW / UNMATCHED (not in dataset)</option>`]
      .concat(state.clients.map((c) => `<option value="${esc(c.client_id)}">${esc(c.client_id)} — ${esc(c.company)} (${esc(c.contact_person)})</option>`))
      .join("");

    openModal(
      "Add Manual Visit Record",
      `
      <form id="manualVisitForm">
        <div class="form-grid-2">
          <div>
            <label class="field-label">Master Client</label>
            <select class="select" name="client_id" id="manualClientSelect">${clientOpts}</select>
          </div>
          <div>
            <label class="field-label">Client Name *</label>
            <input class="input" name="client_name" id="manualClientName" required placeholder="Company or contact name" />
          </div>
          <div>
            <label class="field-label">Visit Date *</label>
            <input class="input" type="date" name="visit_date" value="${esc(refDate)}" required />
          </div>
          <div>
            <label class="field-label">Follow-up Date (leave blank if none)</label>
            <input class="input" type="date" name="follow_up_date" />
          </div>
          <div>
            <label class="field-label">Mood</label>
            <select class="select" name="mood">
              <option value="unclear">unclear</option>
              <option value="positive">positive</option>
              <option value="neutral">neutral</option>
              <option value="at_risk">at_risk</option>
            </select>
          </div>
          <div>
            <label class="field-label">Source Language</label>
            <input class="input" name="source_language" placeholder="e.g., English, Telugu-English" />
          </div>
        </div>
        <div class="mt-12">
          <label class="field-label">Visit Summary (max 2 sentences)</label>
          <textarea class="textarea" name="summary" rows="2"></textarea>
        </div>
        <div class="form-grid-2 mt-12">
          <div>
            <label class="field-label">Requirements (semicolon separated)</label>
            <textarea class="textarea" name="requirements" rows="2"></textarea>
          </div>
          <div>
            <label class="field-label">Concerns (semicolon separated)</label>
            <textarea class="textarea" name="concerns" rows="2"></textarea>
          </div>
        </div>
        <div class="mt-12">
          <label class="field-label">Next Action</label>
          <input class="input" name="next_action" />
        </div>
        <div class="btn-row mt-16">
          <button type="submit" class="btn btn-primary">Save Visit</button>
          <button type="button" class="btn btn-ghost" id="cancelManualVisit">Cancel</button>
        </div>
      </form>
      `
    );

    $("#manualClientSelect").addEventListener("change", (e) => {
      const cl = state.clients.find((c) => c.client_id === e.target.value);
      if (cl) $("#manualClientName").value = cl.company;
    });
    $("#cancelManualVisit").addEventListener("click", closeModal);
    $("#manualVisitForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      const data = Object.fromEntries(fd.entries());
      data.match_status = data.client_id.startsWith("CL") ? "matched" : "unmatched";
      try {
        await API.createVisit(data);
        closeModal();
        toast("Manual visit saved.", "ok");
        loadDashboard();
        if ($("#view-history").classList.contains("active")) loadVisitHistory();
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  // ---------------- Upload Audio Page ----------------
  function setupUploadHandlers() {
    const dz = $("#uploadDropzone");
    const input = $("#audioFileInput");

    dz.addEventListener("click", () => input.click());
    dz.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") input.click(); });
    dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("dragover"); });
    dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
    dz.addEventListener("drop", (e) => {
      e.preventDefault();
      dz.classList.remove("dragover");
      if (e.dataTransfer.files && e.dataTransfer.files[0]) selectUploadFile(e.dataTransfer.files[0]);
    });
    input.addEventListener("change", () => {
      if (input.files && input.files[0]) selectUploadFile(input.files[0]);
    });

    $("#saveUploadedFileOnlyBtn").addEventListener("click", async () => {
      if (!state.selectedUploadFile) return;
      try {
        setStatusNote($("#uploadPageStatus"), "Uploading...", "");
        const res = await API.uploadAudio(state.selectedUploadFile, state.selectedUploadFile.name, "upload");
        setStatusNote($("#uploadPageStatus"), `Uploaded ${res.original_filename} (#${res.id}).`, "success");
        toast("Audio uploaded to library.", "ok");
        loadAudioLibrary();
      } catch (err) {
        setStatusNote($("#uploadPageStatus"), err.message, "error");
      }
    });

    $("#processUploadedFileBtn").addEventListener("click", async () => {
      if (!state.selectedUploadFile) return;
      const lang = $("#uploadLangSelect").value;
      try {
        $("#processUploadedFileBtn").disabled = true;
        setStatusNote($("#uploadPageStatus"), "Uploading, transcribing (Whisper API), and extracting visit data...", "");
        const up = await API.uploadAudio(state.selectedUploadFile, state.selectedUploadFile.name, "upload");
        loadAudioLibrary();
        const res = await API.processAudio(up.id, lang);
        state.currentAudio = { uploadedId: up.id, playbackUrl: up.playback_url, filename: up.original_filename };
        $("#transcriptInput").value = res.transcript || "";
        switchView("new-visit");
        await renderExtractedVisits(res);
        setStatusNote($("#newVisitAudioStatus"), `Processed uploaded audio: ${up.original_filename}`, "success");
        toast(`Extracted ${res.visits.length} visit(s) from audio.`, "ok");
      } catch (err) {
        setStatusNote($("#uploadPageStatus"), err.message, "error");
        toast(err.message, "error");
      } finally {
        $("#processUploadedFileBtn").disabled = false;
      }
    });

    $("#refreshAudioLibraryBtn").addEventListener("click", loadAudioLibrary);
  }

  function selectUploadFile(file) {
    state.selectedUploadFile = file;
    $("#selectedUploadName").textContent = file.name;
    $("#selectedUploadSize").textContent = formatBytes(file.size);
    $("#selectedUploadPlayer").src = URL.createObjectURL(file);
    $("#selectedUploadPanel").classList.remove("hidden");
    setStatusNote($("#uploadPageStatus"), "");
  }

  async function loadAudioLibrary() {
    try {
      const res = await API.listAudioFiles();
      const wrap = $("#audioLibraryList");
      if (!res.files.length) {
        wrap.innerHTML = `<div class="empty-state">No audio files uploaded or recorded yet.</div>`;
        return;
      }
      wrap.innerHTML = `
        <table>
          <thead><tr><th>File</th><th>Source</th><th>Size</th><th>Playback</th><th>Status</th><th>Action</th></tr></thead>
          <tbody>
            ${res.files
              .map(
                (f) => `
                <tr>
                  <td><strong>${esc(f.original_filename)}</strong><div class="muted small">${esc(f.created_at)}</div></td>
                  <td><span class="pill pill-outline">${esc(f.source_type)}</span></td>
                  <td>${formatBytes(f.file_size_bytes)}</td>
                  <td><audio controls preload="none" src="${esc(f.playback_url)}" style="height:32px;width:210px;"></audio></td>
                  <td>
                    <span class="pill ${f.transcription_status === "completed" ? "pill-ok" : f.transcription_status === "failed" ? "pill-err" : "pill-neutral"}">${esc(f.transcription_status)}</span>
                    ${f.transcription_error ? `<div class="muted small mt-8">${esc(f.transcription_error)}</div>` : ""}
                  </td>
                  <td>
                    <button class="btn btn-outline btn-sm" data-reprocess-audio="${f.id}">Process</button>
                  </td>
                </tr>`
              )
              .join("")}
          </tbody>
        </table>`;
      $$("[data-reprocess-audio]").forEach((btn) =>
        btn.addEventListener("click", async () => {
          try {
            btn.disabled = true;
            btn.textContent = "Working...";
            const r = await API.processAudio(Number(btn.dataset.reprocessAudio), "auto");
            state.currentAudio = { uploadedId: Number(btn.dataset.reprocessAudio), playbackUrl: r.playback_url };
            $("#transcriptInput").value = r.transcript || "";
            switchView("new-visit");
            await renderExtractedVisits(r);
          } catch (err) {
            toast(err.message, "error");
            btn.disabled = false;
            btn.textContent = "Process";
            loadAudioLibrary();
          }
        })
      );
    } catch (err) {
      toast(`Failed to load audio library: ${err.message}`, "error");
    }
  }

  // ---------------- Customers ----------------
  function setupCustomerHandlers() {
    let timer;
    $("#clientSearchInput").addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(loadClients, 220);
    });
    $("#clientStatusFilter").addEventListener("change", loadClients);
    $("#clientLangFilter").addEventListener("change", loadClients);
    $("#clientCityFilter").addEventListener("change", loadClients);

    $("#runMatcherBtn").addEventListener("click", async () => {
      const q = $("#matcherQueryInput").value.trim();
      const ctx = $("#matcherContextInput").value.trim();
      if (!q) return;
      try {
        const res = await API.matchClient(q, ctx);
        const box = $("#matcherResultBox");
        box.classList.remove("hidden");
        box.innerHTML = `
          <div class="status-note ${res.is_ambiguous ? "warn" : res.match_status === "matched" ? "success" : ""}">
            <div class="list-item-title">
              ${matchPill(res.match_status, res.is_ambiguous)}
              <strong>${esc(res.client_id)} — ${esc(res.client_name || "(unmatched)")}</strong>
              <span class="muted small">Confidence: ${Math.round((res.confidence || 0) * 100)}%</span>
            </div>
            <div class="mt-8">${esc(res.match_reason)}</div>
            ${res.candidates && res.candidates.length
              ? `<div class="chip-row mt-8">${res.candidates
                  .map((c) => `<span class="chip">${esc(c.client_id)}: ${esc(c.company)} (${esc(c.called_as)}, ${esc(c.city)}) — ${Math.round(c.score * 100)}%</span>`)
                  .join("")}</div>`
              : ""}
          </div>`;
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("#viewDatasetSchemaBtn").addEventListener("click", async () => {
      try {
        const s = await API.getDatasetSummary();
        openModal(
          "Dataset Schema — T2 Data",
          `
          <p class="muted small mb-12">Source file: <strong>${esc(s.source_file)}</strong> · Active sheets: ${esc(s.active_sheets.join(", "))} · Loaded read-only.</p>
          <h3 class="mb-8">Track Instructions</h3>
          <div class="list-stack mb-20">
            ${Object.entries(s.instructions || {})
              .map(([k, v]) => `<div class="list-item"><div class="list-item-main"><div class="list-item-title">${esc(k)}</div><div class="list-item-sub">${esc(v)}</div></div></div>`)
              .join("")}
          </div>
          <h3 class="mb-8">Product List (${(s.products || []).length})</h3>
          <div class="chip-row mb-20">${(s.products || []).map((p) => `<span class="chip">${esc(p)}</span>`).join("")}</div>
          <h3 class="mb-8">Visit Log Fields (${(s.visit_log_fields || []).length})</h3>
          <table><thead><tr><th>Field</th><th>Format</th><th>Rule</th></tr></thead><tbody>
            ${(s.visit_log_fields || []).map((f) => `<tr><td><code>${esc(f.field)}</code></td><td>${esc(f.format)}</td><td>${esc(f.rule || "—")}</td></tr>`).join("")}
          </tbody></table>
          `
        );
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  async function loadClients() {
    try {
      const params = {
        q: $("#clientSearchInput").value.trim(),
        status: $("#clientStatusFilter").value,
        language: $("#clientLangFilter").value,
        city: $("#clientCityFilter").value,
      };
      const res = await API.getClients(params);
      if (!params.q && !params.status && !params.language && !params.city) {
        state.clients = res.clients;
        state.products = res.products;
      }

      // Populate filter dropdowns once
      const fillSelect = (sel, items, allLabel) => {
        if (sel.options.length > 1) return;
        sel.innerHTML = `<option value="">${allLabel}</option>` + items.map((x) => `<option value="${esc(x)}">${esc(x)}</option>`).join("");
      };
      fillSelect($("#clientStatusFilter"), res.filters.statuses, "All Statuses");
      fillSelect($("#clientLangFilter"), res.filters.languages, "All Languages");
      fillSelect($("#clientCityFilter"), res.filters.cities, "All Cities");

      const wrap = $("#clientsTableWrap");
      if (!res.clients.length) {
        wrap.innerHTML = `<div class="empty-state">No clients match your current filters.</div>`;
        return;
      }
      wrap.innerHTML = `
        <table>
          <thead><tr><th>ID</th><th>Company</th><th>Contact / Called As</th><th>City / Area</th><th>Language</th><th>Products of Interest</th><th>Status</th><th>Logged</th></tr></thead>
          <tbody>
            ${res.clients
              .map(
                (c) => `
                <tr class="clickable-row" data-client-row="${esc(c.client_id)}">
                  <td><strong>${esc(c.client_id)}</strong>${c.has_manual_override ? `<div><span class="pill pill-info">Edited</span></div>` : ""}</td>
                  <td><strong>${esc(c.company)}</strong><div class="muted small">${esc(c.client_type)}</div></td>
                  <td>${esc(c.contact_person)}<div class="muted small">Called: "${esc(c.called_as)}" · ${esc(c.designation)}</div></td>
                  <td>${esc(c.city)}<div class="muted small">${esc(c.area)}</div></td>
                  <td>${esc(c.preferred_language)}</td>
                  <td><div class="chip-row">${(c.products_list || []).map((p) => `<span class="chip">${esc(p)}</span>`).join("")}</div></td>
                  <td>${statusPill(c.status)}<div class="muted small mt-8">${esc(c.open_note)}</div></td>
                  <td><strong>${c.logged_visit_count || 0}</strong><div class="muted small">Last: ${esc(c.last_visit_date || "—")}</div></td>
                </tr>`
              )
              .join("")}
          </tbody>
        </table>`;
      $$("[data-client-row]").forEach((row) =>
        row.addEventListener("click", () => openClientModal(row.dataset.clientRow))
      );
    } catch (err) {
      toast(`Failed to load clients: ${err.message}`, "error");
    }
  }

  async function openClientModal(clientId) {
    try {
      const res = await API.getClient(clientId);
      const c = res.client;
      openModal(
        `${c.client_id} — ${c.company}`,
        `
        <div class="btn-row mb-12">
          ${statusPill(c.status)}
          <span class="pill pill-outline">${esc(c.preferred_language)}</span>
          <span class="pill pill-outline">${esc(c.client_type)}</span>
          ${c.has_manual_override ? `<span class="pill pill-info">Manual correction active (Excel unchanged)</span>` : ""}
        </div>

        <div class="detail-grid mb-20">
          <div class="detail-item"><div class="k">Contact Person</div><div class="v">${esc(c.contact_person)} (${esc(c.designation)})</div></div>
          <div class="detail-item"><div class="k">Called As (Voice Alias)</div><div class="v">${esc(c.called_as)}</div></div>
          <div class="detail-item"><div class="k">Location</div><div class="v">${esc(c.area)}, ${esc(c.city)}</div></div>
          <div class="detail-item"><div class="k">Phone / Email</div><div class="v">${esc(c.phone)} · ${esc(c.email)}</div></div>
          <div class="detail-item"><div class="k">Products of Interest</div><div class="v">${esc(c.products_of_interest)}</div></div>
          <div class="detail-item"><div class="k">Last Dataset Visit</div><div class="v">${esc(c.last_visit_date || "—")}</div></div>
          <div class="detail-item" style="grid-column:span 2;"><div class="k">Open Note</div><div class="v">${esc(c.open_note)}</div></div>
        </div>

        <details class="mb-20">
          <summary style="cursor:pointer;font-weight:600;color:var(--blue);margin-bottom:10px;">Manual Correction (stored safely in SQLite — original Excel untouched)</summary>
          <form id="clientOverrideForm">
            <div class="form-grid-2">
              <div><label class="field-label">Contact Person</label><input class="input" name="contact_person" value="${esc(c.contact_person)}" /></div>
              <div><label class="field-label">Called As</label><input class="input" name="called_as" value="${esc(c.called_as)}" /></div>
              <div><label class="field-label">Phone</label><input class="input" name="phone" value="${esc(c.phone)}" /></div>
              <div><label class="field-label">Email</label><input class="input" name="email" value="${esc(c.email)}" /></div>
              <div><label class="field-label">Status</label>
                <select class="select" name="status">
                  ${["Active", "Dormant", "Prospect"].map((s) => `<option value="${s}" ${c.status === s ? "selected" : ""}>${s}</option>`).join("")}
                </select>
              </div>
              <div><label class="field-label">Preferred Language</label><input class="input" name="preferred_language" value="${esc(c.preferred_language)}" /></div>
            </div>
            <div class="mt-12"><label class="field-label">Open Note</label><input class="input" name="open_note" value="${esc(c.open_note)}" /></div>
            <div class="btn-row mt-12">
              <button type="submit" class="btn btn-primary btn-sm">Save Correction</button>
              ${c.has_manual_override ? `<button type="button" id="revertClientOverrideBtn" class="btn btn-outline btn-sm">Revert to Original Excel</button>` : ""}
            </div>
          </form>
        </details>

        <h3 class="mb-8">Logged Visits for ${esc(c.client_id)} (${res.visits.length})</h3>
        ${res.visits.length
          ? `<div class="list-stack">${res.visits
              .map(
                (v) => `
                <div class="list-item">
                  <div class="list-item-main">
                    <div class="list-item-title">${esc(v.visit_date)} ${moodPill(v.mood)} ${v.follow_up_date ? `<span class="pill pill-info">FU: ${esc(v.follow_up_date)}</span>` : ""}</div>
                    <div class="list-item-sub">${esc(v.summary)}</div>
                  </div>
                </div>`
              )
              .join("")}</div>`
          : `<div class="empty-state">No visits logged for this customer yet.</div>`}
        `
      );

      $("#clientOverrideForm").addEventListener("submit", async (e) => {
        e.preventDefault();
        const data = Object.fromEntries(new FormData(e.target).entries());
        try {
          await API.saveClientOverride(c.client_id, data);
          toast("Manual correction saved in SQLite.", "ok");
          state.clients = [];
          loadClients();
          openClientModal(c.client_id);
        } catch (err) {
          toast(err.message, "error");
        }
      });

      const revBtn = $("#revertClientOverrideBtn");
      if (revBtn) {
        revBtn.addEventListener("click", async () => {
          try {
            await API.resetClientOverride(c.client_id);
            toast("Reverted to original master dataset record.", "ok");
            state.clients = [];
            loadClients();
            openClientModal(c.client_id);
          } catch (err) {
            toast(err.message, "error");
          }
        });
      }
    } catch (err) {
      toast(err.message, "error");
    }
  }

  // ---------------- Visit History ----------------
  function setupHistoryHandlers() {
    let t;
    $("#historySearchInput").addEventListener("input", () => {
      clearTimeout(t);
      t = setTimeout(loadVisitHistory, 220);
    });
    $("#historyMatchFilter").addEventListener("change", loadVisitHistory);
    $("#historyMoodFilter").addEventListener("change", loadVisitHistory);
    $("#historyFuFilter").addEventListener("change", loadVisitHistory);
  }

  async function loadVisitHistory() {
    try {
      const res = await API.getVisits({
        q: $("#historySearchInput").value.trim(),
        match_status: $("#historyMatchFilter").value,
        mood: $("#historyMoodFilter").value,
        has_follow_up: $("#historyFuFilter").value,
      });
      state.visitsCache = res.visits;
      $("#historyCountLabel").textContent = `${res.total} record${res.total === 1 ? "" : "s"}`;

      const wrap = $("#historyTableWrap");
      if (!res.visits.length) {
        wrap.innerHTML = `<div class="empty-state">No visit records found. Record or log a visit to populate history.</div>`;
        return;
      }

      wrap.innerHTML = `
        <table>
          <thead><tr><th>Visit Date</th><th>Customer</th><th>Match</th><th>Summary</th><th>Mood</th><th>Follow-up</th><th>Actions</th></tr></thead>
          <tbody>
            ${res.visits
              .map(
                (v) => `
                <tr>
                  <td><strong>${esc(v.visit_date)}</strong><div class="muted small">#${v.id}</div></td>
                  <td>
                    <strong>${esc(v.client_name)}</strong>
                    <div class="muted small">${esc(v.client_id)}</div>
                  </td>
                  <td>${matchPill(v.match_status, v.is_ambiguous)}</td>
                  <td style="max-width:300px;">${esc(v.summary || "—")}${v.next_action ? `<div class="muted small mt-8"><strong>Next:</strong> ${esc(v.next_action)}</div>` : ""}</td>
                  <td>${moodPill(v.mood)}</td>
                  <td>${v.follow_up_date ? `<span class="pill pill-outline">${esc(v.follow_up_date)}</span><div class="muted small">${esc(v.follow_up_status)}</div>` : `<span class="muted small">Blank</span>`}</td>
                  <td>
                    <div class="btn-row">
                      <button class="btn btn-outline btn-sm" data-view-visit="${v.id}">View / Edit</button>
                      <button class="btn btn-ghost btn-sm danger-text" data-del-visit="${v.id}">Delete</button>
                    </div>
                  </td>
                </tr>`
              )
              .join("")}
          </tbody>
        </table>`;

      $$("[data-view-visit]").forEach((btn) =>
        btn.addEventListener("click", () => openVisitDetailModal(Number(btn.dataset.viewVisit)))
      );
      $$("[data-del-visit]").forEach((btn) =>
        btn.addEventListener("click", async () => {
          if (!confirm(`Delete visit record #${btn.dataset.delVisit}?`)) return;
          try {
            await API.deleteVisit(Number(btn.dataset.delVisit));
            toast("Visit deleted.", "ok");
            loadVisitHistory();
            loadDashboard();
          } catch (err) {
            toast(err.message, "error");
          }
        })
      );
    } catch (err) {
      toast(`Failed to load visit history: ${err.message}`, "error");
    }
  }

  async function openVisitDetailModal(visitId) {
    try {
      await ensureMasterClients();
      const res = await API.getVisit(visitId);
      const v = res.visit;
      const clientOpts = [`<option value="NEW" ${!v.client_id.startsWith("CL") ? "selected" : ""}>NEW / UNMATCHED</option>`]
        .concat(state.clients.map((c) => `<option value="${esc(c.client_id)}" ${v.client_id === c.client_id ? "selected" : ""}>${esc(c.client_id)} — ${esc(c.company)} (${esc(c.contact_person)})</option>`))
        .join("");

      openModal(
        `Visit #${v.id} — ${v.client_name}`,
        `
        ${v.playback_url ? `<div class="mb-12"><label class="field-label">Attached Audio Recording</label><audio controls src="${esc(v.playback_url)}" style="width:100%;height:36px;"></audio></div>` : ""}
        <form id="editVisitForm">
          <div class="form-grid-2">
            <div>
              <label class="field-label">Link / Re-link Master Client</label>
              <select class="select" name="client_id" id="editVisitClientSelect">${clientOpts}</select>
            </div>
            <div>
              <label class="field-label">Client Name</label>
              <input class="input" name="client_name" id="editVisitClientName" value="${esc(v.client_name)}" required />
            </div>
            <div>
              <label class="field-label">Visit Date</label>
              <input class="input" type="date" name="visit_date" value="${esc(v.visit_date)}" required />
            </div>
            <div>
              <label class="field-label">Follow-up Date</label>
              <input class="input" type="date" name="follow_up_date" value="${esc(v.follow_up_date || "")}" />
            </div>
            <div>
              <label class="field-label">Mood</label>
              <select class="select" name="mood">
                ${["positive", "neutral", "at_risk", "unclear"].map((m) => `<option value="${m}" ${v.mood === m ? "selected" : ""}>${m}</option>`).join("")}
              </select>
            </div>
            <div>
              <label class="field-label">Follow-up Status</label>
              <select class="select" name="follow_up_status">
                ${["pending", "completed", "dismissed"].map((s) => `<option value="${s}" ${v.follow_up_status === s ? "selected" : ""}>${s}</option>`).join("")}
              </select>
            </div>
          </div>
          <div class="mt-12"><label class="field-label">Summary</label><textarea class="textarea" name="summary" rows="2">${esc(v.summary)}</textarea></div>
          <div class="form-grid-2 mt-12">
            <div><label class="field-label">Requirements (semicolon separated)</label><textarea class="textarea" name="requirements" rows="2">${esc((v.requirements || []).join("; "))}</textarea></div>
            <div><label class="field-label">Concerns (semicolon separated)</label><textarea class="textarea" name="concerns" rows="2">${esc((v.concerns || []).join("; "))}</textarea></div>
          </div>
          <div class="mt-12"><label class="field-label">Next Action</label><input class="input" name="next_action" value="${esc(v.next_action)}" /></div>
          <div class="mt-12"><label class="field-label">Matched Products</label><input class="input" name="matched_products" value="${esc((v.matched_products || []).join("; "))}" /></div>
          <div class="mt-12"><label class="field-label">Transcript</label><textarea class="textarea" name="transcript" rows="4">${esc(v.transcript)}</textarea></div>
          <div class="btn-row mt-16">
            <button type="submit" class="btn btn-primary btn-sm">Save Changes</button>
            <button type="button" id="jumpDraftFromVisitBtn" class="btn btn-outline btn-sm">Draft Follow-up</button>
            <button type="button" id="deleteFromModalBtn" class="btn btn-ghost btn-sm danger-text">Delete Visit</button>
          </div>
        </form>
        `
      );

      $("#editVisitClientSelect").addEventListener("change", (e) => {
        const cl = state.clients.find((c) => c.client_id === e.target.value);
        if (cl) $("#editVisitClientName").value = cl.company;
      });
      $("#jumpDraftFromVisitBtn").addEventListener("click", () => {
        closeModal();
        switchView("follow-ups");
        setTimeout(() => { $("#draftVisitSelect").value = String(v.id); }, 150);
      });
      $("#deleteFromModalBtn").addEventListener("click", async () => {
        if (!confirm(`Delete visit #${v.id}?`)) return;
        await API.deleteVisit(v.id);
        closeModal();
        toast("Visit deleted.", "ok");
        loadVisitHistory();
        loadDashboard();
      });
      $("#editVisitForm").addEventListener("submit", async (e) => {
        e.preventDefault();
        const data = Object.fromEntries(new FormData(e.target).entries());
        try {
          await API.updateVisit(v.id, data);
          closeModal();
          toast("Visit updated.", "ok");
          loadVisitHistory();
          loadDashboard();
          if ($("#view-follow-ups").classList.contains("active")) loadFollowUps();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    } catch (err) {
      toast(err.message, "error");
    }
  }

  // ---------------- Follow-ups & Drafts ----------------
  function setupFollowUpHandlers() {
    $$("#fuStatusTabs .tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        $$("#fuStatusTabs .tab-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.fuFilter = btn.dataset.fuFilter;
        loadFollowUps();
      });
    });

    $("#generateDraftBtn").addEventListener("click", async () => {
      const visitId = $("#draftVisitSelect").value;
      const channel = $("#draftChannelSelect").value;
      const language = $("#draftLanguageSelect").value;
      if (!visitId) {
        setStatusNote($("#draftStatusNote"), "Please save at least one visit record first.", "warn");
        return;
      }
      try {
        $("#generateDraftBtn").disabled = true;
        setStatusNote($("#draftStatusNote"), `Generating ${language} ${channel} draft using AI...`, "");
        const res = await API.generateDraft(visitId, channel, language);
        showDraftInEditor(res.draft);
        setStatusNote($("#draftStatusNote"), "Draft generated (never auto-sent). You can edit, save, or copy it below.", "success");
        loadSavedDrafts();
      } catch (err) {
        setStatusNote($("#draftStatusNote"), err.message, "error");
        toast(err.message, "error");
      } finally {
        $("#generateDraftBtn").disabled = false;
      }
    });

    $("#saveDraftEditBtn").addEventListener("click", async () => {
      if (!state.currentDraftId) return;
      try {
        await API.updateDraft(state.currentDraftId, $("#draftSubjectInput").value, $("#draftBodyInput").value);
        toast("Draft edits saved.", "ok");
        loadSavedDrafts();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("#copyDraftBtn").addEventListener("click", async () => {
      const subj = $("#draftSubjectInput").value.trim();
      const body = $("#draftBodyInput").value.trim();
      const text = subj && !$("#draftSubjectRow").classList.contains("hidden") ? `Subject: ${subj}\n\n${body}` : body;
      try {
        await navigator.clipboard.writeText(text);
        toast("Draft copied to clipboard.", "ok");
      } catch {
        toast("Copy failed — select the text manually.", "error");
      }
    });

    $("#deleteCurrentDraftBtn").addEventListener("click", async () => {
      if (!state.currentDraftId) return;
      if (!confirm("Delete this draft?")) return;
      try {
        await API.deleteDraft(state.currentDraftId);
        state.currentDraftId = null;
        $("#draftEditorWrap").classList.add("hidden");
        toast("Draft deleted.", "ok");
        loadSavedDrafts();
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  function showDraftInEditor(draft) {
    state.currentDraftId = draft.id;
    $("#draftEditorWrap").classList.remove("hidden");
    const isEmail = draft.channel === "email";
    $("#draftSubjectRow").classList.toggle("hidden", !isEmail);
    $("#draftSubjectInput").value = draft.subject || "";
    $("#draftBodyInput").value = draft.body || "";
    const facts = draft.grounded_facts || [];
    $("#draftFactsWrap").innerHTML = facts.length
      ? `<span class="muted small">Grounded facts:</span>` + facts.map((f) => `<span class="chip">${esc(f)}</span>`).join("")
      : "";
  }

  async function loadFollowUps() {
    try {
      const [fuData, visitsRes] = await Promise.all([
        API.getFollowUps(state.fuFilter),
        API.getVisits(),
      ]);

      const s = fuData.summary;
      $("#followUpKpis").innerHTML = `
        <div class="kpi-card"><div class="kpi-label">Overdue</div><div class="kpi-value danger">${s.overdue}</div></div>
        <div class="kpi-card"><div class="kpi-label">Due Today</div><div class="kpi-value warn">${s.today}</div></div>
        <div class="kpi-card"><div class="kpi-label">Upcoming</div><div class="kpi-value accent">${s.upcoming}</div></div>
        <div class="kpi-card"><div class="kpi-label">Completed</div><div class="kpi-value ok">${s.completed}</div></div>
        <div class="kpi-card"><div class="kpi-label">No Date Set</div><div class="kpi-value">${s.without_date}</div></div>
      `;

      // Populate draft visit dropdown
      const sel = $("#draftVisitSelect");
      const prev = sel.value;
      if (!visitsRes.visits.length) {
        sel.innerHTML = `<option value="">No visits saved yet</option>`;
      } else {
        sel.innerHTML = visitsRes.visits
          .map((v) => `<option value="${v.id}">#${v.id} — ${esc(v.client_name)} (${esc(v.visit_date)})</option>`)
          .join("");
        if (prev && visitsRes.visits.some((v) => String(v.id) === prev)) sel.value = prev;
      }

      // Scheduled follow-ups list
      if (!fuData.follow_ups.length) {
        $("#followUpsList").innerHTML = `<div class="empty-state">No follow-ups in this view.</div>`;
      } else {
        $("#followUpsList").innerHTML = fuData.follow_ups
          .map((fu) => {
            const bMap = {
              overdue: ["pill-err", "Overdue"],
              today: ["pill-warn", "Today"],
              upcoming: ["pill-info", "Upcoming"],
              completed: ["pill-ok", "Completed"],
              dismissed: ["pill-neutral", "Dismissed"],
            };
            const [bCls, bLbl] = bMap[fu.due_bucket] || ["pill-neutral", fu.due_bucket];
            return `
              <div class="list-item">
                <div class="list-item-main">
                  <div class="list-item-title">
                    <span>${esc(fu.client_name)}</span>
                    <span class="pill ${bCls}">${bLbl}: ${esc(fu.follow_up_date)}</span>
                    ${moodPill(fu.mood)}
                  </div>
                  <div class="list-item-sub">${esc(fu.next_action || fu.summary || "No next action specified.")}</div>
                </div>
                <div class="btn-row">
                  ${fu.follow_up_status !== "completed"
                    ? `<button class="btn btn-outline btn-sm" data-mark-fu="${fu.id}" data-status="completed">Complete</button>`
                    : `<button class="btn btn-ghost btn-sm" data-mark-fu="${fu.id}" data-status="pending">Reopen</button>`}
                  <button class="btn btn-ghost btn-sm" data-select-draft-visit="${fu.id}">Draft</button>
                </div>
              </div>`;
          })
          .join("");

        $$("[data-mark-fu]").forEach((btn) =>
          btn.addEventListener("click", async () => {
            await API.updateFollowUpStatus(Number(btn.dataset.markFu), btn.dataset.status);
            toast("Follow-up status updated.", "ok");
            loadFollowUps();
            loadDashboard();
          })
        );
        $$("[data-select-draft-visit]").forEach((btn) =>
          btn.addEventListener("click", () => {
            $("#draftVisitSelect").value = btn.dataset.selectDraftVisit;
            $("#draftVisitSelect").focus();
          })
        );
      }

      // Visits without follow-up dates
      if (!fuData.visits_without_date.length) {
        $("#visitsWithoutDateList").innerHTML = `<div class="empty-state">All logged visits have a follow-up date (or no visits yet).</div>`;
      } else {
        $("#visitsWithoutDateList").innerHTML = fuData.visits_without_date
          .map(
            (v) => `
            <div class="list-item clickable-row" data-open-visit="${v.id}">
              <div class="list-item-main">
                <div class="list-item-title">${esc(v.client_name)} <span class="pill pill-outline">Blank</span></div>
                <div class="list-item-sub">${esc(v.summary || v.next_action || "Visited " + v.visit_date)}</div>
              </div>
            </div>`
          )
          .join("");
        $$("#visitsWithoutDateList [data-open-visit]").forEach((el) =>
          el.addEventListener("click", () => openVisitDetailModal(Number(el.dataset.openVisit)))
        );
      }

      await loadSavedDrafts();
    } catch (err) {
      toast(`Failed to load follow-ups: ${err.message}`, "error");
    }
  }

  async function loadSavedDrafts() {
    try {
      const res = await API.listDrafts();
      const wrap = $("#savedDraftsList");
      if (!res.drafts.length) {
        wrap.innerHTML = `<div class="empty-state">No drafts generated yet.</div>`;
        return;
      }
      wrap.innerHTML = res.drafts
        .map(
          (d) => `
          <div class="list-item clickable-row" data-open-draft="${d.id}">
            <div class="list-item-main">
              <div class="list-item-title">
                <span>${esc(d.client_name)}</span>
                <span class="pill pill-info">${esc(d.channel)}</span>
                <span class="pill pill-outline">${esc(d.language)}</span>
              </div>
              <div class="list-item-sub">${esc((d.body || "").slice(0, 120))}${(d.body || "").length > 120 ? "..." : ""}</div>
            </div>
          </div>`
        )
        .join("");
      $$("[data-open-draft]").forEach((el) => {
        el.addEventListener("click", () => {
          const found = res.drafts.find((x) => x.id === Number(el.dataset.openDraft));
          if (found) showDraftInEditor(found);
        });
      });
    } catch (err) {
      toast(`Failed to load drafts: ${err.message}`, "error");
    }
  }

  // ---------------- Bootstrap ----------------
  function init() {
    $$(".nav-item").forEach((btn) =>
      btn.addEventListener("click", () => switchView(btn.dataset.view))
    );
    $$("[data-jump]").forEach((btn) =>
      btn.addEventListener("click", () => switchView(btn.dataset.jump))
    );
    $("#quickNewVisitBtn").addEventListener("click", () => switchView("new-visit"));

    $("#menuToggle").addEventListener("click", () => {
      $("#sidebar").classList.toggle("open");
      $("#sidebarOverlay").classList.toggle("open");
    });
    $("#sidebarOverlay").addEventListener("click", () => {
      $("#sidebar").classList.remove("open");
      $("#sidebarOverlay").classList.remove("open");
    });

    $("#modalCloseBtn").addEventListener("click", closeModal);
    $("#modalBackdrop").addEventListener("click", (e) => {
      if (e.target === $("#modalBackdrop")) closeModal();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeModal();
    });

    setupNewVisitHandlers();
    setupUploadHandlers();
    setupCustomerHandlers();
    setupHistoryHandlers();
    setupFollowUpHandlers();
    setupAuthHandlers();

    loadConfigStatus();
    loadDashboard();
  }

  function setupAuthHandlers() {
    const logoutBtn = $("#logoutBtn");
    if (logoutBtn) {
      logoutBtn.addEventListener("click", async () => {
        try {
          await API.logout();
        } finally {
          window.location.href = "/login";
        }
      });
    }

    const manageBtn = $("#manageUsersBtn");
    if (manageBtn) {
      manageBtn.addEventListener("click", openManageUsersModal);
    }
  }

  async function openManageUsersModal() {
    try {
      const res = await API.listUsers();
      const users = res.users || [];
      openModal(
        "Manage Users (Admin)",
        `
        <p class="muted small mb-12">Create or disable <strong>Admin</strong> and <strong>User</strong> login accounts. Passwords are stored salted &amp; hashed in SQLite.</p>
        <div class="table-wrap mb-20">
          <table>
            <thead><tr><th>Username</th><th>Full Name</th><th>Role</th><th>Status</th><th>Last Login</th><th>Action</th></tr></thead>
            <tbody>
              ${users.map((u) => `
                <tr>
                  <td><strong>${esc(u.username)}</strong></td>
                  <td>${esc(u.full_name)}</td>
                  <td><span class="pill ${u.role === "admin" ? "pill-warn" : "pill-info"}">${esc(u.role.toUpperCase())}</span></td>
                  <td><span class="pill ${u.is_active ? "pill-ok" : "pill-err"}">${u.is_active ? "Active" : "Disabled"}</span></td>
                  <td class="muted small">${esc(u.last_login_at || "Never")}</td>
                  <td>
                    <button type="button" class="btn btn-outline btn-sm" data-toggle-user="${u.id}" data-next-active="${u.is_active ? "false" : "true"}">
                      ${u.is_active ? "Disable" : "Enable"}
                    </button>
                  </td>
                </tr>`).join("")}
            </tbody>
          </table>
        </div>
        <h3 class="mb-8">Create New Account</h3>
        <form id="createUserForm">
          <div class="form-grid-2">
            <div><label class="field-label">Username *</label><input class="input" name="username" required minlength="3" placeholder="e.g., ramesh" /></div>
            <div><label class="field-label">Full Name *</label><input class="input" name="full_name" required placeholder="e.g., Ramesh Kumar" /></div>
            <div><label class="field-label">Password * (min 6 chars)</label><input class="input" type="password" name="password" required minlength="6" /></div>
            <div><label class="field-label">Role</label><select class="select" name="role"><option value="user">User (Field Sales Rep)</option><option value="admin">Admin (Manager)</option></select></div>
          </div>
          <div class="btn-row mt-12">
            <button type="submit" class="btn btn-primary btn-sm">Create Account</button>
          </div>
        </form>
        `
      );

      $$("[data-toggle-user]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await API.updateUser(Number(btn.dataset.toggleUser), { is_active: btn.dataset.nextActive === "true" });
            toast("Account status updated.", "ok");
            openManageUsersModal();
          } catch (err) {
            toast(err.message, "error");
          }
        });
      });

      $("#createUserForm").addEventListener("submit", async (e) => {
        e.preventDefault();
        const data = Object.fromEntries(new FormData(e.target).entries());
        try {
          await API.createUser(data);
          toast(`Account '${data.username}' created.`, "ok");
          openManageUsersModal();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    } catch (err) {
      toast(err.message, "error");
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();

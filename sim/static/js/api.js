/**
 * Minimal API client wrapper for Flask endpoints.
 */
const API = {
  async request(url, options = {}) {
    const opts = { ...options };
    if (opts.body && !(opts.body instanceof FormData) && typeof opts.body === "object") {
      opts.headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
      opts.body = JSON.stringify(opts.body);
    }
    const resp = await fetch(url, opts);
    if (resp.status === 401 && !url.includes("/api/auth/login")) {
      window.location.href = "/login";
      throw new Error("Authentication required. Redirecting to login...");
    }
    let data = null;
    try {
      data = await resp.json();
    } catch {
      data = null;
    }
    if (!resp.ok) {
      const msg = (data && (data.error || data.message)) || `Request failed (${resp.status})`;
      const err = new Error(msg);
      err.status = resp.status;
      err.code = data && data.error_code;
      err.data = data;
      throw err;
    }
    return data;
  },

  getConfigStatus() {
    return this.request("/api/config/status");
  },
  getDatasetSummary() {
    return this.request("/api/dataset/summary");
  },
  getDashboard() {
    return this.request("/api/dashboard");
  },

  // Clients
  getClients(params = {}) {
    const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== "" && v != null)).toString();
    return this.request(`/api/clients${qs ? `?${qs}` : ""}`);
  },
  getClient(clientId) {
    return this.request(`/api/clients/${encodeURIComponent(clientId)}`);
  },
  matchClient(query, context = "") {
    return this.request("/api/clients/match", { method: "POST", body: { query, context } });
  },
  saveClientOverride(clientId, data) {
    return this.request(`/api/clients/${encodeURIComponent(clientId)}/override`, { method: "PUT", body: data });
  },
  resetClientOverride(clientId) {
    return this.request(`/api/clients/${encodeURIComponent(clientId)}/override`, { method: "DELETE" });
  },

  // Audio
  uploadAudio(fileOrBlob, filename, sourceType = "upload") {
    const fd = new FormData();
    fd.append("audio", fileOrBlob, filename);
    fd.append("source_type", sourceType);
    return this.request("/api/audio/upload", { method: "POST", body: fd });
  },
  listAudioFiles() {
    return this.request("/api/audio/files");
  },
  transcribeAudio(audioFileId, language = "auto") {
    return this.request("/api/audio/transcribe", {
      method: "POST",
      body: { audio_file_id: audioFileId, language },
    });
  },

  // Visits
  getVisits(params = {}) {
    const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== "" && v != null)).toString();
    return this.request(`/api/visits${qs ? `?${qs}` : ""}`);
  },
  getVisit(visitId) {
    return this.request(`/api/visits/${visitId}`);
  },
  createVisit(data) {
    return this.request("/api/visits", { method: "POST", body: data });
  },
  createVisitsBulk(visits) {
    return this.request("/api/visits/bulk", { method: "POST", body: { visits } });
  },
  updateVisit(visitId, data) {
    return this.request(`/api/visits/${visitId}`, { method: "PUT", body: data });
  },
  deleteVisit(visitId) {
    return this.request(`/api/visits/${visitId}`, { method: "DELETE" });
  },
  extractFromTranscript(transcript, audioFileId = null) {
    return this.request("/api/visits/extract", {
      method: "POST",
      body: { transcript, audio_file_id: audioFileId },
    });
  },
  processAudio(audioFileId, language = "auto") {
    return this.request("/api/visits/process-audio", {
      method: "POST",
      body: { audio_file_id: audioFileId, language },
    });
  },

  // Follow-ups & Drafts
  getFollowUps(status = "") {
    const qs = status ? `?status=${encodeURIComponent(status)}` : "";
    return this.request(`/api/followups${qs}`);
  },
  updateFollowUpStatus(visitId, status) {
    return this.request(`/api/followups/${visitId}/status`, {
      method: "PATCH",
      body: { follow_up_status: status },
    });
  },
  generateDraft(visitId, channel, language) {
    return this.request("/api/followups/draft", {
      method: "POST",
      body: { visit_id: Number(visitId), channel, language },
    });
  },
  listDrafts(visitId = null) {
    const qs = visitId ? `?visit_id=${encodeURIComponent(visitId)}` : "";
    return this.request(`/api/followups/drafts${qs}`);
  },
  updateDraft(draftId, subject, body) {
    return this.request(`/api/followups/drafts/${draftId}`, {
      method: "PUT",
      body: { subject, body },
    });
  },
  deleteDraft(draftId) {
    return this.request(`/api/followups/drafts/${draftId}`, { method: "DELETE" });
  },

  // Auth & Admin User Management
  me() {
    return this.request("/api/auth/me");
  },
  logout() {
    return this.request("/api/auth/logout", { method: "POST" });
  },
  listUsers() {
    return this.request("/api/auth/users");
  },
  createUser(data) {
    return this.request("/api/auth/users", { method: "POST", body: data });
  },
  updateUser(userId, data) {
    return this.request(`/api/auth/users/${userId}`, { method: "PATCH", body: data });
  },
};

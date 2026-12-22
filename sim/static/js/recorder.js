/**
 * Browser microphone recorder built on MediaRecorder API.
 */
class VoiceRecorder {
  constructor({ onTick, onStop, onError }) {
    this.onTick = onTick;
    this.onStop = onStop;
    this.onError = onError;
    this.mediaRecorder = null;
    this.stream = null;
    this.chunks = [];
    this.timerInterval = null;
    this.startedAt = 0;
    this.blob = null;
    this.mimeType = "";
  }

  pickMimeType() {
    const candidates = [
      "audio/webm;codecs=opus",
      "audio/webm",
      "audio/ogg;codecs=opus",
      "audio/mp4",
    ];
    if (typeof MediaRecorder === "undefined") return "";
    for (const t of candidates) {
      if (MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(t)) {
        return t;
      }
    }
    return "";
  }

  async start() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      this.onError("Your browser does not support direct microphone recording. Use Upload Audio instead.");
      return false;
    }
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      this.mimeType = this.pickMimeType();
      this.chunks = [];
      this.blob = null;

      this.mediaRecorder = this.mimeType
        ? new MediaRecorder(this.stream, { mimeType: this.mimeType })
        : new MediaRecorder(this.stream);

      this.mediaRecorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) this.chunks.push(ev.data);
      };

      this.mediaRecorder.onstop = () => {
        const finalType = this.mimeType || (this.chunks[0] && this.chunks[0].type) || "audio/webm";
        this.blob = new Blob(this.chunks, { type: finalType });
        this._cleanupStream();
        this._stopTimer();
        const ext = finalType.includes("ogg") ? "ogg" : finalType.includes("mp4") ? "m4a" : "webm";
        const filename = `field-note-${Date.now()}.${ext}`;
        this.onStop({ blob: this.blob, filename, mimeType: finalType });
      };

      this.mediaRecorder.start(250);
      this.startedAt = Date.now();
      this.timerInterval = setInterval(() => {
        const secs = Math.floor((Date.now() - this.startedAt) / 1000);
        this.onTick(secs);
      }, 250);
      return true;
    } catch (err) {
      this._cleanupStream();
      this.onError(`Microphone access error: ${err.message || err}`);
      return false;
    }
  }

  stop() {
    if (this.mediaRecorder && this.mediaRecorder.state !== "inactive") {
      this.mediaRecorder.stop();
    }
  }

  reset() {
    this.stop();
    this._cleanupStream();
    this._stopTimer();
    this.blob = null;
    this.chunks = [];
    this.onTick(0);
  }

  _stopTimer() {
    if (this.timerInterval) {
      clearInterval(this.timerInterval);
      this.timerInterval = null;
    }
  }

  _cleanupStream() {
    if (this.stream) {
      this.stream.getTracks().forEach((t) => t.stop());
      this.stream = null;
    }
  }
}

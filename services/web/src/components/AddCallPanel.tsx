import { useId, useRef, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api/endpoints";
import { useAuth } from "../context/AuthContext";
import { UploadIcon } from "./Icons";

type AddMode = "upload" | "paste";

export function AddCallPanel({ onAdded, initialMode = "upload", firstReview = false }: { onAdded: () => void; initialMode?: AddMode; firstReview?: boolean }) {
  const { handleAuthError } = useAuth();
  const navigate = useNavigate();

  const [mode, setMode] = useState<AddMode>(initialMode);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ text: string; isError: boolean }>({ text: "", isError: false });

  const fileRef = useRef<HTMLInputElement>(null);
  const [audioName, setAudioName] = useState("");
  const [englishOnly, setEnglishOnly] = useState(false);

  const [textName, setTextName] = useState("");
  const [transcript, setTranscript] = useState("");

  const uploadTabId = useId();
  const pasteTabId = useId();
  const fileId = useId();
  const audioNameId = useId();
  const textNameId = useId();
  const transcriptId = useId();

  const handleUpload = async (e: FormEvent) => {
    e.preventDefault();
    const file = fileRef.current?.files?.[0];
    if (!file) {
      setMsg({ text: "Choose a recording first.", isError: true });
      return;
    }
    if (!englishOnly) {
      setMsg({ text: "Confirm the recording is English-only, or paste a transcript.", isError: true });
      return;
    }
    setBusy(true);
    setMsg({ text: "Uploading your recording…", isError: false });
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("recording_language", "en");
      if (audioName.trim()) form.append("call_id", audioName.trim());
      const queued = await api.uploadRecording(form);
      if (fileRef.current) fileRef.current.value = "";
      setAudioName("");
      setEnglishOnly(false);
      setMsg({
        text: "Uploaded. Opening the import status…",
        isError: false,
      });
      onAdded();
      navigate(`/calls/${encodeURIComponent(queued.id)}${firstReview ? "?first=1" : ""}`);
    } catch (err) {
      if (!handleAuthError(err)) {
        setMsg({ text: err instanceof Error ? err.message : "Upload failed", isError: true });
      }
    } finally {
      setBusy(false);
    }
  };

  const handlePaste = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setMsg({ text: "Analyzing your transcript…", isError: false });
    try {
      const res = await api.analyzeText({
        call_id: textName.trim() || "pasted",
        transcript,
      });
      setMsg({ text: "Analyzed.", isError: false });
      onAdded();
      navigate(`/calls/${encodeURIComponent(res.id)}${firstReview ? "?first=1" : ""}`);
    } catch (err) {
      if (!handleAuthError(err)) {
        setMsg({ text: err instanceof Error ? err.message : "Analysis failed", isError: true });
      }
    } finally {
      setBusy(false);
    }
  };

  const switchMode = (next: AddMode) => {
    if (busy) return;
    setMode(next);
    setMsg({ text: "", isError: false });
  };

  return (
    <section className="panel add" aria-label="Add a call">
      {firstReview && <p className="meta first-call-instructions">Add a call you have permission to review. A pasted transcript is ready after analysis; an upload is transcribed first.</p>}
      <div className="add-head">
        <div className="tabs" role="tablist" aria-label="Add call method">
          <button
            id={uploadTabId}
            type="button"
            className="tab"
            role="tab"
            aria-selected={mode === "upload"}
            aria-controls={uploadTabId + "-panel"}
            tabIndex={mode === "upload" ? 0 : -1}
            disabled={busy}
            onKeyDown={(event) => {
              if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
              event.preventDefault();
              const next = event.key === "Home" ? "upload" : event.key === "End" ? "paste" : "paste";
              switchMode(next);
              document.getElementById(next === "upload" ? uploadTabId : pasteTabId)?.focus();
            }}
            onClick={() => switchMode("upload")}
          >
            Upload a recording
          </button>
          <button
            id={pasteTabId}
            type="button"
            className="tab"
            role="tab"
            aria-selected={mode === "paste"}
            aria-controls={pasteTabId + "-panel"}
            tabIndex={mode === "paste" ? 0 : -1}
            disabled={busy}
            onKeyDown={(event) => {
              if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
              event.preventDefault();
              const next = event.key === "Home" ? "upload" : event.key === "End" ? "paste" : "upload";
              switchMode(next);
              document.getElementById(next === "upload" ? uploadTabId : pasteTabId)?.focus();
            }}
            onClick={() => switchMode("paste")}
          >
            Paste a transcript
          </button>
        </div>
      </div>

      <div id={uploadTabId + "-panel"} role="tabpanel" aria-labelledby={uploadTabId} hidden={mode !== "upload"}>
        <form onSubmit={handleUpload}>
          <div className="add-grid">
            <div className="dropzone">
              <span style={{ color: "var(--accent-light)" }}>
                <UploadIcon />
              </span>
              <label htmlFor={fileId} style={{ margin: 0, color: "var(--text)" }}>
                Recording (wav, mp3, m4a, ogg, flac, webm, mp4)
              </label>
              <input
                ref={fileRef}
                onChange={() => setEnglishOnly(false)}
                type="file"
                id={fileId}
                accept=".wav,.mp3,.m4a,.ogg,.flac,.webm,.mp4"
              />
            </div>

            <div>
              <div className="add-row">
                <div>
                  <label htmlFor={audioNameId} style={{ marginTop: 0 }}>
                    Call name (optional)
                  </label>
                  <input
                    type="text"
                    id={audioNameId}
                    value={audioName}
                    onChange={(e) => setAudioName(e.target.value)}
                    placeholder="e.g. acme-discovery-1"
                  />
                </div>
              </div>
              <label className="help" style={{ display: "flex", alignItems: "center", gap: 8, marginTop: 12 }}>
                <input type="checkbox" style={{ width: "auto", flexShrink: 0 }} checked={englishOnly} onChange={(event) => setEnglishOnly(event.target.checked)} />
                This recording contains English speech only.
              </label>
              <div className="add-row" style={{ marginTop: 10 }}>
                <button className="btn primary" type="submit" disabled={busy}>
                  Upload and analyze
                </button>
              </div>
              <p className="help">
                English-only recordings are transcribed with timestamps, without automatic speaker identification.
                For Hindi, mixed-language or unknown audio, paste a transcript instead.
                Paste a transcript with known speaker names to use speaker-specific analysis.
              </p>
            </div>
          </div>
        </form>
      </div>

      <div id={pasteTabId + "-panel"} role="tabpanel" aria-labelledby={pasteTabId} hidden={mode !== "paste"}>
        <form onSubmit={handlePaste}>
          <label htmlFor={textNameId} style={{ marginTop: 0 }}>
            Call name (optional)
          </label>
          <input
            type="text"
            id={textNameId}
            value={textName}
            onChange={(e) => setTextName(e.target.value)}
            placeholder="e.g. acme-discovery-1"
          />
          <label htmlFor={transcriptId}>Transcript: one turn per line, [mm:ss] Speaker: text</label>
          <textarea
            id={transcriptId}
            value={transcript}
            onChange={(e) => setTranscript(e.target.value)}
            placeholder={"[00:00] Alex: Thanks for joining\n[00:05] Priya: The price is too high"}
          />
          <div style={{ marginTop: 12 }}>
            <button className="btn primary" type="submit" disabled={busy}>
              Analyze transcript
            </button>
          </div>
        </form>
      </div>

      <div className={msg.isError ? "msg error" : "msg"} role={msg.isError ? "alert" : "status"}>
        {msg.text}
      </div>
    </section>
  );
}

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useDropzone } from "react-dropzone";
import useSWR from "swr";
import { MediaRecorder as ExtMediaRecorder, register } from "extendable-media-recorder";
import { connect } from "extendable-media-recorder-wav-encoder";
import {
  RiCloseLine,
  RiEqualizerLine,
  RiFileMusicLine,
  RiLoader4Line,
  RiMicLine,
  RiStopFill,
  RiUploadCloud2Line,
} from "@remixicon/react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { getColabAccounts } from "@/services/colab";
import {
  listSttModels,
  startSttJob,
  type SttModelOption,
  type TranscriptionJob,
} from "@/services/speech-to-text";
import { cn } from "@/lib/utils";

const MAX_UPLOAD_BYTES = 250 * 1024 * 1024; // 250 MB

const LANGUAGES: { value: string; label: string }[] = [
  { value: "auto", label: "Auto-detect" },
  { value: "en", label: "English" },
  { value: "es", label: "Spanish" },
  { value: "fr", label: "French" },
  { value: "de", label: "German" },
  { value: "it", label: "Italian" },
  { value: "pt", label: "Portuguese" },
  { value: "ja", label: "Japanese" },
  { value: "zh", label: "Chinese" },
  { value: "ko", label: "Korean" },
  { value: "ar", label: "Arabic" },
  { value: "fa", label: "Persian" },
  { value: "ru", label: "Russian" },
  { value: "hi", label: "Hindi" },
  { value: "tr", label: "Turkish" },
];

let wavEncoderRegistered: Promise<void> | null = null;
function ensureWavEncoder(): Promise<void> {
  if (!wavEncoderRegistered) {
    wavEncoderRegistered = (async () => {
      try {
        await register(await connect());
      } catch {
        // Already registered in StrictMode / HMR
      }
    })();
  }
  return wavEncoderRegistered;
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatTimer(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${m.toString().padStart(2, "0")}:${s.toString().padStart(2, "0")}`;
}

interface SttUploadDockProps {
  onJobStarted: (job: TranscriptionJob) => void;
}

export function SttUploadDock({ onJobStarted }: SttUploadDockProps) {
  const { data: models = [] } = useSWR("stt-models", listSttModels);
  const { data: colabAccounts = [] } = useSWR("colab-accounts", getColabAccounts);

  const [mode, setMode] = useState<"upload" | "record">("upload");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [modelId, setModelId] = useState<string>("whisper-large-v3-turbo");
  const [language, setLanguage] = useState<string>("auto");
  const [diarize, setDiarize] = useState<boolean>(true);
  const [wordTimestamps, setWordTimestamps] = useState<boolean>(true);
  const [colabAccountId, setColabAccountId] = useState<string>("auto");
  const [allowDevOffline, setAllowDevOffline] = useState<boolean>(false);
  const [submitting, setSubmitting] = useState<boolean>(false);

  // Live microphone recording state
  const [isRecording, setIsRecording] = useState(false);
  const [recordSeconds, setRecordSeconds] = useState(0);
  const [inputLevel, setInputLevel] = useState(0);
  const recorderRef = useRef<InstanceType<typeof ExtMediaRecorder> | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const timerRef = useRef<number | null>(null);
  const meterRafRef = useRef<number | null>(null);
  const meterCtxRef = useRef<AudioContext | null>(null);

  const activeModel: SttModelOption | undefined = useMemo(
    () => models.find((m) => m.id === modelId) ?? models[0],
    [models, modelId],
  );

  const activeColabAccounts = useMemo(
    () => colabAccounts.filter((a) => a.is_active),
    [colabAccounts],
  );

  useEffect(() => {
    if (models.length > 0 && !models.some((m) => m.id === modelId)) {
      const def = models.find((m) => m.is_default) ?? models[0];
      if (def) setModelId(def.id);
    }
  }, [models, modelId]);

  const stopMicResources = useCallback(() => {
    if (timerRef.current) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
    if (meterRafRef.current) {
      window.cancelAnimationFrame(meterRafRef.current);
      meterRafRef.current = null;
    }
    if (meterCtxRef.current) {
      void meterCtxRef.current.close().catch(() => {});
      meterCtxRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
    setInputLevel(0);
  }, []);

  useEffect(() => {
    return () => {
      stopMicResources();
    };
  }, [stopMicResources]);

  const onDrop = useCallback((accepted: File[]) => {
    const file = accepted[0];
    if (!file) return;
    if (file.size > MAX_UPLOAD_BYTES) {
      toast.error("File exceeds the 250 MB upload limit.");
      return;
    }
    setSelectedFile(file);
  }, []);

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    onDrop,
    multiple: false,
    maxSize: MAX_UPLOAD_BYTES,
    accept: {
      "audio/*": [".wav", ".mp3", ".m4a", ".ogg", ".flac", ".webm"],
      "video/*": [".mp4", ".mov", ".webm"],
    },
    onDropRejected: (rejections) => {
      const err = rejections[0]?.errors[0];
      if (err?.code === "file-too-large") {
        toast.error("File exceeds the 250 MB maximum upload limit.");
      } else {
        toast.error("Unsupported format. Use WAV, MP3, M4A, OGG, FLAC, WEBM, MP4, or MOV.");
      }
    },
  });

  const startRecording = async () => {
    try {
      await ensureWavEncoder();
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      chunksRef.current = [];

      const recorder = new ExtMediaRecorder(stream, { mimeType: "audio/wav" });
      recorderRef.current = recorder;

      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) chunksRef.current.push(ev.data);
      };
      recorder.onstop = () => {
        const blob = new Blob(chunksRef.current, { type: "audio/wav" });
        const stamp = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
        const recordedFile = new File([blob], `recording-${stamp}.wav`, { type: "audio/wav" });
        setSelectedFile(recordedFile);
        setIsRecording(false);
        stopMicResources();
      };

      const ctx = new AudioContext();
      meterCtxRef.current = ctx;
      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      source.connect(analyser);
      const data = new Uint8Array(analyser.frequencyBinCount);
      const tick = () => {
        analyser.getByteTimeDomainData(data);
        let peak = 0;
        for (let i = 0; i < data.length; i++) {
          const v = Math.abs(data[i] - 128) / 128;
          if (v > peak) peak = v;
        }
        setInputLevel(Math.min(1, peak * 2.4));
        meterRafRef.current = window.requestAnimationFrame(tick);
      };
      tick();

      setRecordSeconds(0);
      timerRef.current = window.setInterval(() => {
        setRecordSeconds((s) => s + 1);
      }, 1000);

      recorder.start();
      setIsRecording(true);
    } catch {
      toast.error("Microphone permission denied or unavailable.");
      stopMicResources();
    }
  };

  const stopRecording = () => {
    if (recorderRef.current && recorderRef.current.state !== "inactive") {
      recorderRef.current.stop();
    }
  };

  const handleTranscribe = async () => {
    if (!selectedFile) {
      toast.error("Upload an audio/video file or record from your microphone first.");
      return;
    }
    setSubmitting(true);
    try {
      const job = await startSttJob({
        file: selectedFile,
        model_id: modelId,
        language: language === "auto" ? null : language,
        diarize: Boolean(diarize && activeModel?.supports_diarization),
        word_timestamps: wordTimestamps,
        colab_account_id: colabAccountId === "auto" ? null : colabAccountId,
        allow_dev_offline: allowDevOffline,
      });
      setSelectedFile(null);
      toast.success(
        job.status === "complete"
          ? "Transcript ready."
          : "Transcription started on Google Colab GPU.",
      );
      onJobStarted(job);
    } catch (err: unknown) {
      const msg =
        (err as { response?: { data?: { detail?: string; message?: string } } })?.response?.data
          ?.detail ||
        (err as { response?: { data?: { message?: string } } })?.response?.data?.message ||
        "Failed to start transcription.";
      toast.error(msg);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section className="rounded-2xl border border-border/60 bg-card/40 overflow-hidden">
      {/* Main Input Surface (Dropzone or Mic Recorder) */}
      <div className="p-5 sm:p-6">
        {mode === "upload" ? (
          <div
            {...getRootProps()}
            className={cn(
              "rounded-xl border border-dashed transition-colors px-6 py-9 text-center cursor-pointer",
              isDragActive
                ? "border-foreground bg-muted/40"
                : "border-border/70 hover:border-foreground/40 bg-background/30",
            )}
          >
            <input {...getInputProps()} />
            {selectedFile ? (
              <div className="flex items-center justify-between gap-3 max-w-md mx-auto text-left">
                <div className="flex items-center gap-3 min-w-0">
                  <div className="size-9 rounded-lg bg-muted flex items-center justify-center shrink-0">
                    <RiFileMusicLine className="size-4 text-foreground" />
                  </div>
                  <div className="min-w-0">
                    <p className="text-sm font-medium text-foreground truncate">
                      {selectedFile.name}
                    </p>
                    <p className="text-xs text-muted-foreground">
                      {formatFileSize(selectedFile.size)} · Ready to transcribe
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setSelectedFile(null);
                  }}
                  className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted transition-colors cursor-pointer"
                  aria-label="Remove file"
                >
                  <RiCloseLine className="size-4" />
                </button>
              </div>
            ) : (
              <div className="space-y-1.5">
                <RiUploadCloud2Line className="size-5 mx-auto text-muted-foreground" />
                <p className="text-sm font-medium text-foreground">
                  {isDragActive
                    ? "Drop your file to transcribe"
                    : "Drop audio or video here, or click to browse"}
                </p>
                <p className="text-xs text-muted-foreground">
                  WAV, MP3, M4A, OGG, FLAC, WEBM, MP4, MOV · Up to 250 MB
                </p>
              </div>
            )}
          </div>
        ) : (
          <div className="rounded-xl border border-border/60 bg-background/30 px-6 py-7 flex flex-col sm:flex-row items-center justify-between gap-4">
            <div className="flex items-center gap-3.5">
              <button
                type="button"
                onClick={isRecording ? stopRecording : startRecording}
                className={cn(
                  "size-10 rounded-full flex items-center justify-center transition-colors cursor-pointer shrink-0",
                  isRecording
                    ? "bg-destructive text-destructive-foreground"
                    : "bg-foreground text-background hover:opacity-90",
                )}
                aria-label={isRecording ? "Stop recording" : "Start recording"}
              >
                {isRecording ? (
                  <RiStopFill className="size-4" />
                ) : (
                  <RiMicLine className="size-4" />
                )}
              </button>
              <div>
                <p className="text-sm font-medium text-foreground">
                  {isRecording
                    ? `Recording · ${formatTimer(recordSeconds)}`
                    : selectedFile
                      ? selectedFile.name
                      : "Record directly from your microphone"}
                </p>
                <p className="text-xs text-muted-foreground">
                  {isRecording
                    ? "Click stop when finished"
                    : selectedFile
                      ? `${formatFileSize(selectedFile.size)} · Ready to transcribe`
                      : "Uncompressed PCM16 WAV capture"}
                </p>
              </div>
            </div>

            {isRecording ? (
              <div className="w-full sm:w-44 h-1.5 rounded-full bg-muted overflow-hidden">
                <div
                  className="h-full bg-foreground transition-[width] duration-75"
                  style={{ width: `${Math.max(6, Math.round(inputLevel * 100))}%` }}
                />
              </div>
            ) : selectedFile ? (
              <button
                type="button"
                onClick={() => setSelectedFile(null)}
                className="text-xs text-muted-foreground hover:text-foreground cursor-pointer"
              >
                Clear
              </button>
            ) : null}
          </div>
        )}
      </div>

      {/* Single-Row Aligned Action Footer */}
      <div className="border-t border-border/50 bg-background/40 px-5 sm:px-6 py-3 flex items-center justify-between gap-3">
        <div className="flex items-center gap-2 min-w-0 flex-wrap sm:flex-nowrap">
          {/* Upload / Mic quick switch */}
          <button
            type="button"
            onClick={() => setMode(mode === "upload" ? "record" : "upload")}
            className={cn(
              "inline-flex items-center gap-1.5 h-8 px-2.5 rounded-lg border text-xs font-medium transition-colors whitespace-nowrap shrink-0 cursor-pointer",
              mode === "record"
                ? "border-foreground/40 bg-muted text-foreground"
                : "border-border/60 bg-background text-muted-foreground hover:text-foreground",
            )}
            title={mode === "upload" ? "Switch to microphone recording" : "Switch to file upload"}
          >
            {mode === "upload" ? (
              <>
                <RiMicLine className="size-3.5" />
                <span>Mic</span>
              </>
            ) : (
              <>
                <RiUploadCloud2Line className="size-3.5" />
                <span>Upload</span>
              </>
            )}
          </button>

          {/* ASR Model — single-line trigger, rich dropdown */}
          <Select value={modelId} onValueChange={setModelId}>
            <SelectTrigger className="h-8 w-[195px] text-xs bg-background [&>span]:truncate whitespace-nowrap shrink-0">
              <SelectValue placeholder="Model">
                {activeModel?.name ?? "Whisper Large v3 Turbo"}
              </SelectValue>
            </SelectTrigger>
            <SelectContent className="w-[300px]">
              {models.map((m) => (
                <SelectItem key={m.id} value={m.id} className="text-xs py-2">
                  <div className="flex flex-col gap-0.5">
                    <div className="flex items-center justify-between gap-3">
                      <span className="font-medium text-foreground">{m.name}</span>
                      <span className="text-[10px] font-mono text-muted-foreground">
                        {m.vram_gb}
                      </span>
                    </div>
                    <span className="text-[11px] text-muted-foreground leading-snug">
                      {m.tagline}
                      {m.requires_hf_token ? " · HF token" : ""}
                    </span>
                  </div>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>

          {/* Language — compact single-line */}
          <Select value={language} onValueChange={setLanguage}>
            <SelectTrigger className="h-8 w-[124px] text-xs bg-background [&>span]:truncate whitespace-nowrap shrink-0">
              <SelectValue placeholder="Language" />
            </SelectTrigger>
            <SelectContent>
              {LANGUAGES.map((lang) => (
                <SelectItem key={lang.value} value={lang.value} className="text-xs">
                  {lang.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>

          {/* Secondary Options Popover (keeps main bar calm & aligned) */}
          <Popover>
            <PopoverTrigger asChild>
              <button
                type="button"
                className={cn(
                  "inline-flex items-center gap-1.5 h-8 px-2.5 rounded-lg border border-border/60 bg-background text-xs text-muted-foreground hover:text-foreground transition-colors whitespace-nowrap shrink-0 cursor-pointer",
                  allowDevOffline && "border-foreground/40 text-foreground",
                )}
              >
                <RiEqualizerLine className="size-3.5" />
                <span>Options</span>
                {allowDevOffline && (
                  <span className="size-1.5 rounded-full bg-foreground" />
                )}
              </button>
            </PopoverTrigger>
            <PopoverContent align="start" className="w-72 p-4 space-y-3.5">
              <div className="flex items-center justify-between gap-3">
                <div>
                  <p className="text-xs font-medium text-foreground">Speaker diarization</p>
                  <p className="text-[11px] text-muted-foreground">
                    {activeModel?.supports_diarization
                      ? "Label multiple speakers automatically"
                      : "Switch to WhisperX Large v3 to enable"}
                  </p>
                </div>
                <Switch
                  checked={Boolean(diarize && activeModel?.supports_diarization)}
                  onCheckedChange={setDiarize}
                  disabled={!activeModel?.supports_diarization}
                />
              </div>

              <div className="flex items-center justify-between gap-3">
                <div>
                  <p className="text-xs font-medium text-foreground">Word-level sync</p>
                  <p className="text-[11px] text-muted-foreground">
                    Clickable karaoke playback & timestamps
                  </p>
                </div>
                <Switch checked={wordTimestamps} onCheckedChange={setWordTimestamps} />
              </div>

              {activeColabAccounts.length > 1 && !allowDevOffline && (
                <div className="space-y-1.5 pt-1 border-t border-border/50">
                  <p className="text-xs font-medium text-foreground">Colab GPU account</p>
                  <Select value={colabAccountId} onValueChange={setColabAccountId}>
                    <SelectTrigger className="h-8 w-full text-xs bg-background">
                      <SelectValue placeholder="Auto GPU Pool" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="auto" className="text-xs">
                        Auto GPU Pool
                      </SelectItem>
                      {activeColabAccounts.map((a) => (
                        <SelectItem key={a.id} value={a.id} className="text-xs">
                          {a.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              )}

              <div className="flex items-center justify-between gap-3 pt-1 border-t border-border/50">
                <div>
                  <p className="text-xs font-medium text-foreground">Offline preview</p>
                  <p className="text-[11px] text-muted-foreground">
                    Instant local mock without Colab GPU
                  </p>
                </div>
                <Switch checked={allowDevOffline} onCheckedChange={setAllowDevOffline} />
              </div>
            </PopoverContent>
          </Popover>
        </div>

        {/* Primary CTA — always anchored right on the same row */}
        <Button
          size="sm"
          onClick={handleTranscribe}
          disabled={!selectedFile || submitting || isRecording}
          className="h-8 px-4 text-xs font-medium rounded-lg whitespace-nowrap shrink-0"
        >
          {submitting ? (
            <>
              <RiLoader4Line className="size-3.5 mr-1.5 animate-spin" />
              Uploading...
            </>
          ) : (
            "Transcribe"
          )}
        </Button>
      </div>
    </section>
  );
}

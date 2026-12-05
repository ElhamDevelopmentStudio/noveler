/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}

declare module "audiobuffer-to-wav" {
  export default function audioBufferToWav(
    buffer: AudioBuffer,
    opt?: { float32?: boolean },
  ): ArrayBuffer;
}

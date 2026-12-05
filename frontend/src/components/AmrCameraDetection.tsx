import { useEffect, useState } from "react";

const previewUrl = import.meta.env.VITE_AMR_PREVIEW_BASE ?? "/amr-detection.jpg";

export function AmrCameraDetection() {
  const [frame, setFrame] = useState<string>();
  useEffect(() => {
    let running = true;
    let current: string | undefined;
    let pending: AbortController | undefined;
    const update = async () => {
      if (pending) return;
      pending = new AbortController();
      const timeout = window.setTimeout(() => pending?.abort(), 4500);
      try {
        const response = await fetch(previewUrl, { cache: "no-store", signal: pending.signal });
        if (!response.ok || !response.headers.get("Content-Type")?.startsWith("image/jpeg")) {
          throw new Error("AMR 감지 영상 대기 중");
        }
        const blob = await response.blob();
        if (!running) return;
        if (current) URL.revokeObjectURL(current);
        current = URL.createObjectURL(blob);
        setFrame(current);
      } catch {
        if (running) {
          if (current) URL.revokeObjectURL(current);
          current = undefined;
          setFrame(undefined);
        }
      } finally {
        window.clearTimeout(timeout);
        pending = undefined;
      }
    };
    void update();
    const timer = window.setInterval(() => void update(), 1000);
    return () => {
      running = false;
      window.clearInterval(timer);
      pending?.abort();
      if (current) URL.revokeObjectURL(current);
    };
  }, []);

  return frame
    ? <img className="amr-detection-frame" src={frame} alt="AMR 전방 카메라 작업자 검출 영상" />
    : <p className="empty-state" role="status">최신 AMR 검출 영상을 기다리는 중이에요.</p>;
}

import { useEffect, useRef, useState } from "react";

const VIDEO_SRC =
  "https://d8j0ntlcm91z4.cloudfront.net/user_38xzZboKViGWJOttwIXH07lWA1P/hf_20260715_090628_7052d8a6-a094-4341-a4a2-ad58493a67a9.mp4";

const CAPTURE_MAX_WIDTH = 960;
const PLAYBACK_FPS = 30;
const FRAME_INTERVAL = 1000 / PLAYBACK_FPS;

export function BoomerangVideoBg() {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const framesRef = useRef<ImageBitmap[]>([]);
  const seenTimesRef = useRef<Set<number>>(new Set());
  const rvfcIdRef = useRef<number | null>(null);
  const rafCaptureIdRef = useRef<number | null>(null);
  const rafPlaybackIdRef = useRef<number | null>(null);
  const lastFrameTimeRef = useRef<number>(0);
  const frameIndexRef = useRef<number>(0);
  const directionRef = useRef<1 | -1>(1);
  const captureCanvasRef = useRef<HTMLCanvasElement | null>(null);

  const [framesReady, setFramesReady] = useState(false);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;

    captureCanvasRef.current = document.createElement("canvas");

    const supportsRVFC =
      "requestVideoFrameCallback" in HTMLVideoElement.prototype;

    function captureFrame() {
      if (!video || video.videoWidth === 0) return;

      const t = video.currentTime;
      const key = Math.round(t * 1000);
      if (seenTimesRef.current.has(key)) return;
      seenTimesRef.current.add(key);

      const scale = Math.min(1, CAPTURE_MAX_WIDTH / video.videoWidth);
      const w = Math.round(video.videoWidth * scale);
      const h = Math.round(video.videoHeight * scale);

      const captureCanvas = captureCanvasRef.current;
      if (!captureCanvas) return;
      captureCanvas.width = w;
      captureCanvas.height = h;
      const ctx = captureCanvas.getContext("2d");
      if (!ctx) return;
      ctx.drawImage(video, 0, 0, w, h);

      createImageBitmap(captureCanvas).then((bmp) => {
        framesRef.current.push(bmp);
      });
    }

    function captureLoopRVFC() {
      captureFrame();
      if (video && !video.ended) {
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        rvfcIdRef.current = (video as any).requestVideoFrameCallback(
          captureLoopRVFC
        );
      }
    }

    function captureLoopRAF() {
      captureFrame();
      if (video && !video.ended) {
        rafCaptureIdRef.current = requestAnimationFrame(captureLoopRAF);
      }
    }

    function handleLoadedData() {
      if (!video) return;
      video.style.opacity = "1";
      video
        .play()
        .then(() => {
          if (supportsRVFC) {
            // eslint-disable-next-line @typescript-eslint/no-explicit-any
            rvfcIdRef.current = (video as any).requestVideoFrameCallback(
              captureLoopRVFC
            );
          } else {
            rafCaptureIdRef.current = requestAnimationFrame(captureLoopRAF);
          }
        })
        .catch(() => {});
    }

    function handleEnded() {
      if (rvfcIdRef.current !== null && video) {
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        (video as any).cancelVideoFrameCallback?.(rvfcIdRef.current);
      }
      if (rafCaptureIdRef.current !== null) {
        cancelAnimationFrame(rafCaptureIdRef.current);
      }
      if (framesRef.current.length > 1) {
        setFramesReady(true);
      }
    }

    video.addEventListener("loadeddata", handleLoadedData);
    video.addEventListener("ended", handleEnded);

    return () => {
      video.removeEventListener("loadeddata", handleLoadedData);
      video.removeEventListener("ended", handleEnded);
      if (rvfcIdRef.current !== null) {
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        (video as any).cancelVideoFrameCallback?.(rvfcIdRef.current);
      }
      if (rafCaptureIdRef.current !== null) {
        cancelAnimationFrame(rafCaptureIdRef.current);
      }
    };
  }, []);

  useEffect(() => {
    if (!framesReady) return;
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const frames = framesRef.current;
    if (frames.length === 0) return;

    canvas.width = frames[0].width;
    canvas.height = frames[0].height;

    function drawCurrentFrame() {
      const frame = frames[frameIndexRef.current];
      if (frame && ctx) {
        ctx.clearRect(0, 0, canvas!.width, canvas!.height);
        ctx.drawImage(frame, 0, 0);
      }
    }

    function step(timestamp: number) {
      if (timestamp - lastFrameTimeRef.current >= FRAME_INTERVAL) {
        lastFrameTimeRef.current = timestamp;

        drawCurrentFrame();

        const lastIndex = frames.length - 1;
        if (directionRef.current === 1) {
          if (frameIndexRef.current >= lastIndex) {
            directionRef.current = -1;
            frameIndexRef.current = Math.max(0, lastIndex - 1);
          } else {
            frameIndexRef.current += 1;
          }
        } else {
          if (frameIndexRef.current <= 0) {
            directionRef.current = 1;
            frameIndexRef.current = Math.min(lastIndex, 1);
          } else {
            frameIndexRef.current -= 1;
          }
        }
      }
      rafPlaybackIdRef.current = requestAnimationFrame(step);
    }

    drawCurrentFrame();
    rafPlaybackIdRef.current = requestAnimationFrame(step);

    return () => {
      if (rafPlaybackIdRef.current !== null) {
        cancelAnimationFrame(rafPlaybackIdRef.current);
      }
    };
  }, [framesReady]);

  return (
    <div className="absolute inset-0 z-0">
      <div className="scale-[1.15] origin-top overflow-hidden w-full h-full">
        <video
          ref={videoRef}
          src={VIDEO_SRC}
          muted
          playsInline
          preload="auto"
          crossOrigin="anonymous"
          className="w-full h-full object-cover object-top"
          style={{ opacity: 0, display: framesReady ? "none" : "block" }}
        />
        <canvas
          ref={canvasRef}
          className="w-full h-full object-cover object-top"
          style={{ display: framesReady ? "block" : "none" }}
        />
      </div>
    </div>
  );
}

import { useEffect, useRef } from "react";
import { samples, WaveBuffer, wavePath, WAVE_SIZE } from "./wave";

// The Pi sends snapshots about every second; Netlify polls every six seconds.
// Keep enough measured samples queued to cover those intervals plus jitter.
const reserve = import.meta.env.VITE_NETLIFY === "true" ? 128 : 32;

export function LiveWave({
  wave,
  end,
}: {
  wave?: number[];
  end?: number | null;
}) {
  const group = useRef<SVGGElement>(null);
  const path = useRef<SVGPathElement>(null);
  const buffer = useRef(new WaveBuffer(reserve));
  const latest = useRef<number[]>([]);
  const latestEnd = useRef<number | undefined>(undefined);
  const key = samples(wave).join(",");

  useEffect(() => {
    latest.current = key ? key.split(",").map(Number) : [];
    latestEnd.current = typeof end === "number" ? end : undefined;
    buffer.current.ingest(latest.current, latestEnd.current);
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) {
      path.current!.setAttribute(
        "d",
        wavePath(latest.current.slice(-WAVE_SIZE)),
      );
    }
  }, [key, end]);

  useEffect(() => {
    const g = group.current!,
      p = path.current!;
    const media = matchMedia("(prefers-reduced-motion: reduce)");
    let frame = 0;
    let lastPath = "";
    const draw = (now: number) => {
      const next = buffer.current.frame(now);
      if (lastPath !== next.path || p.getAttribute("d") !== next.path) {
        p.setAttribute("d", next.path);
        lastPath = next.path;
      }
      g.setAttribute("transform", `translate(${-next.offset} 0)`);
      frame = requestAnimationFrame(draw);
    };
    const change = () => {
      cancelAnimationFrame(frame);
      if (media.matches) {
        p.setAttribute("d", wavePath(latest.current.slice(-WAVE_SIZE)));
        g.setAttribute("transform", "translate(0 0)");
      } else {
        buffer.current = new WaveBuffer(reserve);
        buffer.current.ingest(latest.current, latestEnd.current);
        frame = requestAnimationFrame(draw);
      }
    };
    media.addEventListener("change", change);
    change();
    return () => {
      cancelAnimationFrame(frame);
      media.removeEventListener("change", change);
    };
  }, []);
  return (
    <svg preserveAspectRatio="none" viewBox="0 0 600 60" aria-hidden="true">
      <g ref={group} transform="translate(0 0)">
        <path ref={path} d="" stroke="white" strokeWidth="2" />
      </g>
    </svg>
  );
}

import { useEffect, useRef } from "react";
import { samples, transition, wavePath } from "./wave";

export function LiveWave({ wave }: { wave?: number[] }) {
  const group = useRef<SVGGElement>(null);
  const path = useRef<SVGPathElement>(null);
  const previous = useRef<number[]>([]);
  // Identical polling/heartbeat windows do not restart an animation.
  const key = samples(wave).join(",");
  useEffect(() => {
    const next = key ? key.split(",").map(Number) : [];
    const movement = transition(previous.current, next);
    previous.current = next;
    const g = group.current!,
      p = path.current!;
    const media = matchMedia("(prefers-reduced-motion: reduce)");
    let frame = 0;
    const finish = () => {
      cancelAnimationFrame(frame);
      p.setAttribute("d", movement.path);
      g.setAttribute("transform", "translate(0 0)");
    };
    const reduce = () => {
      if (media.matches) finish();
    };
    media.addEventListener("change", reduce);
    if (media.matches || !movement.distance) finish();
    else {
      p.setAttribute("d", movement.scrollingPath);
      g.setAttribute("transform", "translate(0 0)");
      const start = performance.now();
      const duration = Math.min(900, (movement.distance / 4) * 62.5);
      const draw = (now: number) => {
        const fraction = Math.min(1, (now - start) / duration);
        if (fraction >= 1) finish();
        else {
          g.setAttribute(
            "transform",
            `translate(${-movement.distance * fraction} 0)`,
          );
          frame = requestAnimationFrame(draw);
        }
      };
      frame = requestAnimationFrame(draw);
    }
    return () => {
      cancelAnimationFrame(frame);
      media.removeEventListener("change", reduce);
    };
  }, [key]);
  return (
    <svg preserveAspectRatio="none" viewBox="0 0 600 60" aria-hidden="true">
      <g ref={group} transform="translate(0 0)">
        <path ref={path} d={wavePath([])} stroke="white" strokeWidth="2" />
      </g>
    </svg>
  );
}

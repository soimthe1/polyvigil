import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

import type { Family, FleetNode } from "../../api/types";
import { SQL_BASE } from "../../estate";
import { logoUrl } from "../../brand";
import { useI18n } from "../../i18n/I18nContext";
import { useTheme } from "../../theme/ThemeContext";
import { ENGINE_LOGO, FAMILY_ORDER, STATUS_TOKEN, StarShape, familyColor, logoColor, type EngineLogo } from "./visuals";

// Drawn at real pixel size: the canvas is as wide as its panel and H tall, so text stays 14 / 12 px
// on any screen instead of growing with the panel (a scaled viewBox made labels ~28 px on wide screens).
const H = 440;
const MIN_W = 560;
const NAME_PX = 14;
const KIND_PX = 12;

type Box = { x0: number; y0: number; x1: number; y1: number };
type Spot = { dx: number; dy: number; anchor: "start" | "end" | "middle" };
const hits = (a: Box, b: Box) => a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1;

/** Place each label where it overlaps no other label, no star and stays on the map: beside the star
 *  (outward side first), then the other side, above, below. Flagged stars choose first. No free spot:
 *  null, and the label shows on hover/focus only. */
export function placeLabels(stars: { name: string; kind: string; x: number; y: number; r: number; first: boolean }[], W: number) {
  const CX = W / 2;
  const CY = H / 2;
  const hub = 46;  // the monitor's badge in the middle: labels keep off it too
  const starBoxes = [{ x0: CX - hub, y0: CY - hub, x1: CX + hub, y1: CY + hub },
    ...stars.map((s) => ({ x0: s.x - s.r - 2, y0: s.y - s.r - 2, x1: s.x + s.r + 2, y1: s.y + s.r + 2 }))];
  const taken: Box[] = [];
  const out = new Map<string, Spot | null>();
  const order = [...stars.keys()].sort((a, b) => Number(stars[b].first) - Number(stars[a].first));
  for (const i of order) {
    const s = stars[i];
    const w = Math.max(s.name.length * NAME_PX * 0.6, s.kind.length * KIND_PX * 0.58) + 4;
    const gap = s.r + 8;
    const outward = s.x >= CX ? 1 : -1;
    const spots: Spot[] = [
      { dx: outward * gap, dy: 0, anchor: outward > 0 ? "start" : "end" },
      { dx: -outward * gap, dy: 0, anchor: outward > 0 ? "end" : "start" },
      { dx: 0, dy: -(s.r + 24), anchor: "middle" },
      { dx: 0, dy: s.r + 16, anchor: "middle" },
    ];
    const boxOf = (p: Spot): Box => {
      const x0 = p.anchor === "start" ? s.x + p.dx : p.anchor === "end" ? s.x + p.dx - w : s.x - w / 2;
      return { x0, y0: s.y + p.dy - 14, x1: x0 + w, y1: s.y + p.dy + 18 };
    };
    const ok = spots.find((p) => {
      const b = boxOf(p);
      return b.x0 >= 2 && b.x1 <= W - 2 && b.y0 >= 2 && b.y1 <= H - 2
        && !taken.some((t) => hits(b, t)) && !starBoxes.some((t, j) => j !== i + 1 && hits(b, t));
    });
    out.set(s.name, ok ?? null);
    if (ok) taken.push(boxOf(ok));
  }
  return out;
}

export function nodeHref(n: FleetNode): string {
  return n.deep ? SQL_BASE : `/databases/${n.id}`;
}

// The fleet as a sky chart: the monitor at the centre, one orbit per database family, one star
// per node. The star's SHAPE carries the status (circle ok, diamond warning, triangle critical,
// crossed ring down, dashed ring paused); the small halo in the family hue carries identity.
export function Constellation({ nodes, families }: { nodes: FleetNode[]; families: Record<string, { en: string; ar: string }> }) {
  const { t, lang } = useI18n();
  const { theme } = useTheme();
  const navigate = useNavigate();
  const figRef = useRef<HTMLElement>(null);
  const [W, setW] = useState(760);
  useEffect(() => {
    const el = figRef.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(Math.max(MIN_W, Math.round(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const CX = W / 2;
  const CY = H / 2;

  const layout = useMemo(() => {
    const present = FAMILY_ORDER.filter((f) => nodes.some((n) => n.family === f));
    // Orbits widen with the panel (room for labels left at both sides), height stays fixed.
    const stretch = Math.min(2.6, Math.max(1.5, (W - 320) / 2 / 178));
    const rings = present.map((family, i) => {
      const k = present.length === 1 ? 1 : i / (present.length - 1);
      const ry = 78 + k * 110;
      return { family, rx: ry * stretch, ry };
    });
    const stars = rings.flatMap((ring, ri) => {
      const members = nodes.filter((n) => n.family === ring.family);
      const offset = -Math.PI / 2 + ri * 0.9;
      return members.map((node, j) => {
        const a = offset + (j * 2 * Math.PI) / members.length;
        return { node, x: CX + ring.rx * Math.cos(a), y: CY + ring.ry * Math.sin(a), ring: ring.family };
      });
    });
    const spots = placeLabels(stars.map(({ node, x, y }) => ({
      name: node.name, kind: node.kind_label, x, y, r: node.deep ? 21 : 18,
      first: (node.status ?? "pending") !== "ok" && node.status !== "paused" })), W);
    return { rings, stars, spots };
  }, [nodes, W, CX, CY]);

  const statusLabel = (n: FleetNode) => t(`fleet.status.${n.status ?? "pending"}`);
  // Small fleets label every star; large ones only the flagged ones (the rest on hover/focus).
  const labelAll = nodes.length <= 14;

  return (
    <figure ref={figRef} className="relative m-0 overflow-hidden rounded-2xl border border-border bg-surface">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        width="100%"
        height={H}
        className="block"
        role="group"
        aria-label={t("fleet.constellationAria")}
      >
        <defs>
          <radialGradient id="sky" cx="50%" cy="50%" r="60%">
            <stop offset="0%" stopColor="var(--accent)" stopOpacity="0.16" />
            <stop offset="55%" stopColor="var(--accent)" stopOpacity="0.04" />
            <stop offset="100%" stopColor="var(--surface)" stopOpacity="0" />
          </radialGradient>
          <radialGradient id="badgeFill" cx="35%" cy="30%" r="75%">
            <stop offset="0%" stopColor="var(--surface-2)" />
            <stop offset="100%" stopColor="var(--bg)" />
          </radialGradient>
          <radialGradient id="hubHalo" cx="50%" cy="50%" r="50%">
            <stop offset="0%" stopColor="var(--accent)" stopOpacity="0.18" />
            <stop offset="100%" stopColor="var(--accent)" stopOpacity="0" />
          </radialGradient>
          <pattern id="dots" width="24" height="24" patternUnits="userSpaceOnUse">
            <circle cx="1" cy="1" r="0.8" fill="var(--border)" />
          </pattern>
        </defs>
        <rect width={W} height={H} fill="url(#dots)" opacity="0.6" />
        <rect width={W} height={H} fill="url(#sky)" />

        {layout.rings.map((ring) => (
          <g key={ring.family}>
            <ellipse
              cx={CX}
              cy={CY}
              rx={ring.rx}
              ry={ring.ry}
              fill="none"
              stroke="var(--text-muted)"
              strokeOpacity="0.22"
              strokeDasharray="1 6"
              strokeLinecap="round"
            />
          </g>
        ))}

        {layout.stars.map(({ node, x, y }) => (
          <line
            key={`l-${node.name}`}
            x1={CX}
            y1={CY}
            x2={x}
            y2={y}
            stroke={node.status === "ok" ? "var(--accent)" : STATUS_TOKEN[node.status ?? "pending"]}
            strokeOpacity={node.status === "ok" ? 0.22 : 0.55}
            strokeWidth={node.status === "ok" ? 1 : 1.3}
            strokeDasharray={node.status === "down" || node.status === "paused" ? "3 4" : undefined}
          />
        ))}

        <g aria-hidden="true">
          <circle cx={CX} cy={CY} r="44" fill="url(#hubHalo)" />
          <circle cx={CX} cy={CY} r="31" fill="url(#badgeFill)" stroke="var(--accent)" strokeOpacity="0.55" strokeWidth="1.5" />
          <image href={logoUrl(theme)} x={CX - 18} y={CY - 18} width="36" height="36" />
        </g>

        {layout.stars.map(({ node, x, y }) => {
          const status = node.status ?? "pending";
          const flagged = status !== "ok" && status !== "paused";
          const spot = layout.spots.get(node.name);
          // No free spot: beside the star, shown on hover/focus only.
          const place = spot ?? { dx: (x >= CX ? 1 : -1) * ((node.deep ? 21 : 18) + 9), dy: 0, anchor: x >= CX ? "start" as const : "end" as const };
          return (
            <a
              key={node.name}
              href={nodeHref(node)}
              className="star cursor-pointer outline-none"
              aria-label={`${node.name}, ${node.kind_label}, ${statusLabel(node)}`}
              onClick={(e) => {
                e.preventDefault();
                navigate(nodeHref(node));
              }}
            >
              <g transform={`translate(${x} ${y})`}>
                {(() => {
                  const r = node.deep ? 21 : 18;
                  const ring = status === "ok" ? "var(--accent)" : STATUS_TOKEN[status];
                  const logo = (ENGINE_LOGO as Record<string, EngineLogo | undefined>)[node.kind];
                  return (
                    <>
                      <circle r={r + 6} fill="transparent" />
                      {status === "critical" || status === "down" ? <circle r={r} fill={STATUS_TOKEN[status]} className="star-pulse" /> : null}
                      <circle r={r} fill="url(#badgeFill)" stroke={ring} strokeOpacity={status === "ok" ? 0.7 : 1}
                        strokeWidth={flagged ? 2 : 1.5} strokeDasharray={status === "paused" ? "3 3" : undefined}
                        className={flagged ? "badge-glow" : undefined} style={{ ["--glow" as string]: ring }} />
                      {logo ? (
                        <svg x={-r * 0.5} y={-r * 0.5} width={r} height={r} viewBox={logo.viewBox ?? "0 0 24 24"} fill={logoColor(logo.hex)} aria-hidden="true">
                          <path d={logo.path} />
                        </svg>
                      ) : (
                        <circle r={r * 0.3} fill="var(--text)" />
                      )}
                      <g transform={`translate(${r * 0.72} ${r * 0.72})`}>
                        <circle r="6" fill="var(--surface)" />
                        <StarShape status={status} r={3.2} />
                      </g>
                      <circle r={r + 4} fill="none" className="star-focus" stroke="var(--accent)" strokeWidth="2" />
                      <g className={spot && (flagged || node.deep || labelAll) ? "" : "star-label"}
                        style={{ paintOrder: "stroke", stroke: "var(--surface)", strokeWidth: 4, strokeLinejoin: "round" }}>
                        <text x={place.dx} y={place.dy - 2} textAnchor={place.anchor} fontSize={NAME_PX} fontWeight={600} fill="var(--text)">
                          {node.name}
                        </text>
                        <text x={place.dx} y={place.dy + 14} textAnchor={place.anchor} fontSize={KIND_PX} fontWeight={500}
                          fill="var(--text-muted)">
                          {node.kind_label}
                        </text>
                      </g>
                    </>
                  );
                })()}
              </g>
            </a>
          );
        })}
      </svg>
      <figcaption className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-border px-4 py-2 text-[12px] text-muted">
        {(["ok", "warning", "critical", "down", "paused"] as const).map((s) => (
          <span key={s} className="inline-flex items-center gap-1.5">
            <svg width="16" height="16" viewBox="-8 -8 16 16" aria-hidden="true">
              <StarShape status={s} r={4.5} />
            </svg>
            {t(`fleet.status.${s}`)}
          </span>
        ))}
        <span className="mx-1 h-3 w-px bg-border" aria-hidden="true" />
        {layout.rings.map((ring) => (
          <span key={ring.family} className="inline-flex items-center gap-1.5">
            <span
              aria-hidden="true"
              className="h-2.5 w-2.5 rounded-full"
              style={{ boxShadow: `inset 0 0 0 1.5px ${familyColor(ring.family as Family)}` }}
            />
            {families[ring.family]?.[lang] ?? ring.family}
          </span>
        ))}
      </figcaption>
    </figure>
  );
}

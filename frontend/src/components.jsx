import React from "react";

export const hhmm = (iso) => (iso ? iso.slice(11, 16) : "");

export function Kpi({ label, value, sub, accent }) {
  return (
    <div className="kpi" style={accent ? { "--accent": accent } : undefined}>
      <span className="kpi-label">{label}</span>
      <span className="kpi-value num">{value}</span>
      {sub && <span className="kpi-sub">{sub}</span>}
    </div>
  );
}

export function CatChip({ cat }) {
  return <span className={`chip c${cat}`}>C{cat}</span>;
}

/** Barra de espera: la marca vertical es el tiempo objetivo; llena hasta el doble (limite de escalamiento). */
export function EsperaBar({ espera, objetivo, original, escalable }) {
  const tope = Math.max(objetivo * 2, 1);
  const pct = Math.min(100, (espera / tope) * 100);
  const nivel = espera > tope ? "bad" : espera > objetivo ? "warn" : "";
  return (
    <div>
      <div className="bar" role="img" aria-label={`Espera ${espera} minutos, objetivo ${objetivo}`}>
        <i className={nivel} style={{ width: `${pct}%` }} />
        <b style={{ left: "50%" }} />
      </div>
      <div className="bar-cap num">
        {espera} min · objetivo {objetivo}
        {escalable ? "" : ""}
      </div>
    </div>
  );
}

/** Serie del dia: personas en espera y en C3, con umbral de saturacion, alertas y cursor del corte. */
export function Timeline({ data, corte, umbral = 5 }) {
  const W = 860, H = 260, L = 36, R = 12, T = 14, B = 28;
  const pts = data.puntos;
  const n = pts.length;
  const max = Math.max(umbral + 2, ...pts.map((p) => p.en_espera)) + 1;
  const x = (i) => L + (i / Math.max(n - 1, 1)) * (W - L - R);
  const y = (v) => T + (1 - v / max) * (H - T - B);
  const line = (k) => pts.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p[k]).toFixed(1)}`).join(" ");
  const idxDe = (t) => pts.findIndex((p) => p.t >= t);
  const iCorte = Math.max(0, idxDe(corte));
  const ticks = pts.map((p, i) => ({ p, i })).filter(({ p }) => p.t.slice(14, 16) === "00" && Number(p.t.slice(11, 13)) % 2 === 0);
  const yTicks = [0, Math.round(max / 2), max - 1];
  return (
    <svg className="chart" viewBox={`0 0 ${W} ${H}`} role="img"
         aria-label="Personas en espera y en C3 a lo largo del día, con alertas de saturación">
      {yTicks.map((v) => (
        <g key={v}>
          <line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke="var(--line)" />
          <text x={L - 8} y={y(v) + 4} textAnchor="end">{v}</text>
        </g>
      ))}
      <line x1={L} x2={W - R} y1={y(umbral)} y2={y(umbral)} stroke="var(--bad)" strokeDasharray="5 5" opacity="0.7" />
      <text x={W - R} y={y(umbral) - 6} textAnchor="end" style={{ fill: "var(--bad)" }}>Umbral C3: {umbral}</text>
      {ticks.map(({ p, i }) => (
        <text key={p.t} x={x(i)} y={H - 8} textAnchor="middle">{hhmm(p.t)}</text>
      ))}
      <path d={line("en_espera")} fill="none" stroke="var(--blue)" strokeWidth="2.5" strokeLinejoin="round" />
      <path d={line("excedidos")} fill="none" stroke="var(--c2)" strokeWidth="2" strokeDasharray="2 4" strokeLinecap="round" />
      <path d={line("en_c3")} fill="none" stroke="var(--brand)" strokeWidth="2.75" strokeLinejoin="round" />
      {data.alertas.map((a) => {
        const i = idxDe(a.fecha_hora);
        if (i < 0) return null;
        const cx = x(i);
        return (
          <g key={a.fecha_hora} opacity={a.fecha_hora <= corte ? 1 : 0.35}>
            <title>{`Alerta de saturación ${hhmm(a.fecha_hora)}: ${a.personas_en_c3} en C3`}</title>
            <path d={`M${cx},${H - B - 2} l-6,-11 h12 z`} fill="var(--bad)" />
          </g>
        );
      })}
      <line x1={x(iCorte)} x2={x(iCorte)} y1={T} y2={H - B} stroke="var(--text)" strokeWidth="1.5" opacity="0.6" />
      <circle cx={x(iCorte)} cy={y(pts[iCorte]?.en_c3 ?? 0)} r="5" fill="var(--brand)" stroke="var(--surface)" strokeWidth="2" />
    </svg>
  );
}

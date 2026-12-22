import React, { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api.js";
import { CatChip, EsperaBar, Kpi, Timeline, hhmm } from "./components.jsx";

const ESTADO_BOX = {
  ASIGNADO: { cls: "ok", txt: "Box asignado" },
  PENDIENTE_BOX: { cls: "bad", txt: "Pendiente de box" },
  SIN_ASIGNAR: { cls: "mute", txt: "Sin box" },
};

function titular(r, cola) {
  if (!r) return { eyebrow: "Cargando", h: "Calculando la cola del turno…", p: "" };
  const sig = cola?.[0];
  const sigTxt = sig
    ? `Siguiente en llamar: ${sig.paciente_id} (C${sig.categoria_efectiva}, ${sig.espera_min} min de espera).`
    : "No hay personas esperando.";
  if (r.saturado)
    return { alerta: true, eyebrow: "Saturación", h: `Saturación en C3: ${r.en_c3} personas esperan (umbral ${r.umbral_saturacion})`, p: sigTxt };
  if (r.excedidos > 0)
    return {
      alerta: r.excedidos >= 3, eyebrow: "Atención al tiempo",
      h: `${r.excedidos} de ${r.en_espera} personas en espera ya superaron su tiempo objetivo`,
      p: `${r.escalados} subieron de categoría por esperar más del doble. ${sigTxt}`,
    };
  return { eyebrow: "En control", h: `Sin atrasos: ${r.en_espera} personas esperan dentro de su tiempo objetivo`, p: sigTxt };
}

export default function App() {
  const [theme, setTheme] = useState(() => localStorage.getItem("tema") || "light");
  const [tl, setTl] = useState(null);
  const [idx, setIdx] = useState(0);
  const [d, setD] = useState({});
  const [camas, setCamas] = useState(null);
  const [busy, setBusy] = useState(null);
  const [cargando, setCargando] = useState(false);
  const [toast, setToast] = useState(null);
  const [error, setError] = useState(null);
  const [verTodo, setVerTodo] = useState(false);
  const seq = useRef(0);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("tema", theme);
  }, [theme]);

  const avisar = (tipo, texto) => {
    setToast({ tipo, texto });
    setTimeout(() => setToast(null), 6000);
  };

  const iniciar = useCallback(async () => {
    try {
      setError(null);
      const t = await api.timeline();
      setTl(t);
      setIdx(t.puntos.length - 1);
      api.camasEstado().then(setCamas).catch(() => setCamas(null));
    } catch (e) {
      setError(e.message);
    }
  }, []);
  useEffect(() => { iniciar(); }, [iniciar]);

  const corte = tl ? tl.puntos[idx]?.t : null;

  const refrescar = useCallback(async (c) => {
    const mi = ++seq.current;
    setCargando(true);
    try {
      const [resumen, cola, calidad, alertas, metricas] = await Promise.all([
        api.resumen(c), api.cola(c), api.calidad(c), api.alertas(c), api.metricas(c),
      ]);
      if (mi === seq.current) setD({ resumen, cola: cola.cola, calidad, alertas, metricas });
    } catch (e) {
      if (mi === seq.current) setError(e.message);
    } finally {
      if (mi === seq.current) setCargando(false);
    }
  }, []);

  useEffect(() => {
    if (!corte) return;
    const h = setTimeout(() => refrescar(corte), 120);
    return () => clearTimeout(h);
  }, [corte, refrescar]);

  const asignar = async (id) => {
    setBusy(id || "siguiente");
    try {
      const r = id ? await api.asignar(id, corte) : await api.asignarSiguiente(corte);
      if (r.estado === "ASIGNADO")
        avisar("ok", `${r.paciente_id}: ${r.box} asignado${r.repetida ? " (ya estaba asignado, no se duplicó)" : ` en ${r.intentos} intento(s)`}.`);
      else
        avisar("bad", `${r.paciente_id} queda pendiente de box tras ${r.intentos} intentos (${r.ultimo_error}). Sigue en la cola.`);
    } catch (e) {
      avisar("warn", e.message);
    } finally {
      setBusy(null);
      refrescar(corte);
      api.camasEstado().then(setCamas).catch(() => {});
    }
  };

  const config = async (cfg) => {
    try {
      await api.camasConfig(cfg);
      setCamas(await api.camasEstado());
    } catch (e) { avisar("warn", e.message); }
  };

  const recargar = async () => {
    await api.cargar();
    await iniciar();
    avisar("ok", "Datos del desafío recargados.");
  };

  const r = d.resumen;
  const t = titular(r, d.cola);
  const cfg = camas?.config;
  const m = d.metricas;

  return (
    <>
      <header className="topbar">
        <div className="topbar-in">
          <div className="brand">
            <div className="logo" aria-hidden="true">
              <svg width="22" height="22" viewBox="0 0 24 24"><path d="M10 3h4v7h7v4h-7v7h-4v-7H3v-4h7z" fill="currentColor" /></svg>
            </div>
            <div>
              <div className="brand-name">UC CHRISTUS</div>
              <div className="brand-sub">Urgencia · Centro de mando del turno</div>
            </div>
          </div>
          <div className="spacer" />
          <button className="icon-btn" onClick={recargar} title="Reinicia la base con eventos.jsonl">Recargar datos</button>
          <button className="icon-btn" onClick={() => setTheme(theme === "light" ? "dark" : "light")}
                  aria-label="Cambiar tema">{theme === "light" ? "Modo oscuro" : "Modo claro"}</button>
        </div>
      </header>

      <main className={cargando ? "loading" : ""}>
        {error && <div className="card" role="alert"><b>No se pudo conectar con la API.</b> {error}</div>}

        <section className={`hero ${t.alerta ? "alert" : ""}`} aria-live="polite">
          <div>
            <div className="eyebrow">{t.eyebrow}</div>
            <h1>{t.h}</h1>
            <p>{t.p}</p>
          </div>
          {tl && (
            <div className="clock">
              <div className="clock-top">
                <span className="clock-time num">{hhmm(corte)}</span>
                <span className="clock-label">Hora de corte · 16-12-2026 · mueva la barra para ver el turno en cualquier momento</span>
              </div>
              <input type="range" min={0} max={tl.puntos.length - 1} value={idx}
                     onChange={(e) => setIdx(Number(e.target.value))} aria-label="Hora de corte" />
              <div className="row">
                <button className="btn ghost sm" onClick={() => setIdx((i) => Math.max(0, i - 1))}>−5 min</button>
                <button className="btn ghost sm" onClick={() => setIdx((i) => Math.min(tl.puntos.length - 1, i + 1))}>+5 min</button>
                <button className="btn ghost sm" onClick={() => setIdx(tl.puntos.length - 1)}>Ir al final del día</button>
              </div>
            </div>
          )}
        </section>

        {r && (
          <section className="kpis" aria-label="Indicadores del turno">
            <Kpi label="En espera" value={r.en_espera} sub={`${r.en_atencion} en atención`} accent="var(--blue)" />
            <Kpi label="Sobre su tiempo objetivo" value={r.excedidos} sub="espera mayor al objetivo" accent="var(--c2)" />
            <Kpi label="Escalados" value={r.escalados} sub="esperaron más del doble" accent="var(--bad)" />
            <Kpi label="Esperando en C3" value={`${r.en_c3} / ${r.umbral_saturacion}`} sub={r.saturado ? "saturación activa" : "bajo el umbral"} accent={r.saturado ? "var(--bad)" : "var(--brand)"} />
            <Kpi label="Boxes ocupados" value={`${r.boxes_ocupados} / ${r.boxes_total}`} sub={`${r.cerrados} personas dadas de alta o derivadas`} accent="var(--c4)" />
            <Kpi label="Pendientes de box" value={r.pendientes_box} sub="el sistema de camas no respondió" accent="var(--brand-glow)" />
          </section>
        )}

        <section className="card">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <div>
              <h2>A quién llamar ahora: la cola está ordenada por categoría y por tiempo de espera</h2>
              <p className="lead">Quien espera más del doble de su objetivo sube una categoría, una sola vez, y el motivo queda registrado.</p>
            </div>
            <button className="btn" disabled={busy || !d.cola?.length} onClick={() => asignar(null)}>
              {busy === "siguiente" ? "Asignando…" : "Asignar box al siguiente"}
            </button>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr><th>#</th><th>Persona</th><th>Categoría</th><th>Espera</th><th>Escalamiento</th><th>Box</th><th /></tr>
              </thead>
              <tbody>
                {(d.cola || []).slice(0, verTodo ? undefined : 10).map((f) => {
                  const e = ESTADO_BOX[f.box_estado] || ESTADO_BOX.SIN_ASIGNAR;
                  return (
                    <tr key={f.paciente_id} className={f.posicion === 1 ? "next" : ""}>
                      <td className="pos num">{f.posicion}</td>
                      <td className="pid">{f.paciente_id}<div className="bar-cap">triage {hhmm(f.triage)}</div></td>
                      <td>
                        {f.escalada && <><CatChip cat={f.categoria_original} /><span className="arrow">→</span></>}
                        <CatChip cat={f.categoria_efectiva} />
                      </td>
                      <td><EsperaBar espera={f.espera_min} objetivo={f.objetivo_min} /></td>
                      <td className="reason">{f.escalada ? <span className="tag bad">Escalada</span> : <span className="tag mute">Sin escalar</span>}{f.motivo && <div>{f.motivo}</div>}</td>
                      <td><span className={`tag ${e.cls}`}>{f.box || e.txt}</span></td>
                      <td>
                        <button className="btn ghost sm" disabled={!!busy || f.box_estado === "ASIGNADO"} onClick={() => asignar(f.paciente_id)}>
                          {busy === f.paciente_id ? "Asignando…" : f.box_estado === "PENDIENTE_BOX" ? "Reintentar" : "Asignar box"}
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {d.cola && d.cola.length === 0 && <div className="empty">No hay personas esperando a esta hora.</div>}
            {d.cola && d.cola.length > 10 && (
              <div className="row" style={{ justifyContent: "center", marginTop: 12 }}>
                <button className="btn ghost sm" onClick={() => setVerTodo((v) => !v)}>
                  {verTodo ? "Mostrar solo los 10 primeros" : `Ver toda la cola (${d.cola.length} personas)`}
                </button>
              </div>
            )}
          </div>
        </section>

        <div className="grid2">
          <section className="card">
            <h2>La saturación en C3 se repite durante el día y dispara una alerta por hora</h2>
            <p className="lead">Azul: personas en espera. Morado: esperando en C3. Naranja punteado: sobre su objetivo. Triángulos rojos: alertas.</p>
            {tl && <Timeline data={tl} corte={corte} umbral={r?.umbral_saturacion || 5} />}
            <div className="legend">
              <span><i style={{ background: "var(--blue)" }} />En espera</span>
              <span><i style={{ background: "var(--brand)" }} />En C3</span>
              <span><i style={{ background: "var(--c2)" }} />Sobre objetivo</span>
              <span><i style={{ background: "var(--bad)" }} />Alerta de saturación</span>
            </div>
          </section>

          <section className="card">
            <h2>Alertas hasta las {hhmm(corte)}</h2>
            <p className="lead">Saturación (5 o más en C3, máximo una por hora) y personas sin box.</p>
            <ul className="list">
              {(d.alertas?.pendiente_box || []).map((a, i) => (
                <li key={`p${i}`}><span className="when">Box</span><span>{a.mensaje}. {a.intentos} intentos, último error: {a.ultimo_error}.</span></li>
              ))}
              {(d.alertas?.saturacion || []).slice().reverse().map((a) => (
                <li key={a.fecha_hora}><span className="when num">{hhmm(a.fecha_hora)}</span><span>Saturación: {a.personas_en_c3} personas esperando en C3.</span></li>
              ))}
            </ul>
            {!d.alertas?.saturacion?.length && !d.alertas?.pendiente_box?.length && <div className="empty">Sin alertas hasta esta hora.</div>}
          </section>
        </div>

        <div className="grid2">
          <section className="card">
            <h2>Los datos llegan con ruido: se ignoran repetidos y se rechazan eventos fuera de secuencia</h2>
            <p className="lead">Calidad de los eventos recibidos hasta las {hhmm(corte)}.</p>
            {d.calidad && (
              <>
                <div className="grid3" style={{ marginBottom: 16 }}>
                  <div className="mini"><b className="num">{d.calidad.eventos_hasta_corte}</b><span>eventos recibidos</span></div>
                  <div className="mini"><b className="num">{d.calidad.duplicados}</b><span>repetidos ignorados</span></div>
                  <div className="mini"><b className="num">{d.calidad.rechazados.length}</b><span>rechazados</span></div>
                </div>
                {d.calidad.rechazados.length === 0 ? <div className="empty">Sin rechazos hasta esta hora.</div> : (
                  <ul className="list">
                    {d.calidad.rechazados.map((x) => (
                      <li key={x.event_id}><span className="when">{x.event_id}</span>
                        <span><b>{x.paciente_id}</b> · {x.tipo} {hhmm(x.fecha_hora)}<br /><span style={{ color: "var(--muted)" }}>{x.motivo}</span></span></li>
                    ))}
                  </ul>
                )}
              </>
            )}
          </section>

          <section className="card">
            <h2>El sistema de camas falla, pero nadie recibe dos boxes ni sale de la cola</h2>
            <p className="lead">Espera máxima 3 s, hasta 2 reintentos y una clave por persona.</p>
            {m && (
              <div className="grid3" style={{ marginBottom: 16 }}>
                <div className="mini"><b className="num">{m.camas.llamadas}</b><span>llamadas a camas</span></div>
                <div className="mini"><b className="num">{m.camas.reintentos}</b><span>reintentos</span></div>
                <div className="mini"><b className="num">{m.camas.timeouts + m.camas.http_503}</b><span>fallas ({m.camas.timeouts} timeout, {m.camas.http_503} HTTP 503)</span></div>
                <div className="mini"><b className="num">{m.camas.asignados}</b><span>boxes asignados</span></div>
                <div className="mini"><b className="num">{m.camas.pendientes_box}</b><span>pendientes de box</span></div>
                <div className="mini"><b className="num">{m.camas.latencia_media_ms} ms</b><span>latencia media</span></div>
              </div>
            )}
            <div className="row" style={{ marginBottom: 8 }}>
              <label className="toggle"><input type="checkbox" checked={!!cfg?.caido} onChange={(e) => config({ caido: e.target.checked })} disabled={!cfg} />Simular sistema caído</label>
              <label className="toggle"><input type="checkbox" checked={!!cfg?.fast} onChange={(e) => config({ fast: e.target.checked })} disabled={!cfg} />Modo rápido (esperas ÷ 10)</label>
            </div>
            <div className="bar-cap">Tasa de falla actual: {cfg ? `${Math.round(cfg.fail_rate * 100)} %` : "sin conexión"}.
              {m && ` Tiempos: ${m.tiempos.atendidos_fuera_de_tiempo} de ${m.tiempos.atendidos} atendidos superaron su objetivo.`}</div>
          </section>
        </div>

        <div className="footer">Datos 100 % ficticios · Desafío «Urgencia: quién sigue y a quién se le pasó el tiempo»</div>
      </main>

      {toast && <div className={`toast ${toast.tipo}`} role="status">{toast.texto}</div>}
    </>
  );
}

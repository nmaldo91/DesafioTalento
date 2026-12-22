async function req(path, opts) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.detail || `Error ${r.status}`);
  return body;
}

const q = (corte) => (corte ? `?corte=${encodeURIComponent(corte)}` : "");

export const api = {
  resumen: (c) => req(`/api/resumen${q(c)}`),
  cola: (c) => req(`/api/cola${q(c)}`),
  calidad: (c) => req(`/api/calidad${q(c)}`),
  alertas: (c) => req(`/api/alertas${q(c)}`),
  metricas: (c) => req(`/api/metricas${q(c)}`),
  timeline: () => req("/api/timeline?paso=5"),
  historial: (id) => req(`/api/pacientes/${id}/historial`),
  asignar: (id, c) => req(`/api/asignar/${id}${q(c)}`, { method: "POST" }),
  asignarSiguiente: (c) => req(`/api/asignar-siguiente${q(c)}`, { method: "POST" }),
  camasEstado: () => req("/api/camas/estado"),
  camasConfig: (cfg) => req("/api/camas/config", { method: "POST", body: JSON.stringify(cfg) }),
  cargar: () => req("/api/simulacion/cargar", { method: "POST" }),
};

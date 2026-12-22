# Prueba de humo contra el stack levantado (http://localhost:8080).
param([string]$Base = "http://localhost:8080", [string]$Log = "$PSScriptRoot\smoke-result.txt")
$ErrorActionPreference = "Stop"
trap { Out-Log "[ERROR] $($_.Exception.Message) $($_.ErrorDetails.Message)"; $script:fallos++; continue }
function Get-Json($p) { Invoke-RestMethod "$Base$p" }
function Post-Json($p, $b = $null) {
  if ($b) { Invoke-RestMethod "$Base$p" -Method Post -ContentType "application/json" -Body (ConvertTo-Json -InputObject $b -Depth 5) }
  else { Invoke-RestMethod "$Base$p" -Method Post }
}
$fallos = 0
Set-Content $Log "" -Encoding UTF8
function Out-Log($s) { Write-Output $s; Add-Content $Log $s -Encoding UTF8 }
function Check($nombre, $ok, $detalle = "") {
  if ($ok) { Out-Log "[OK]    $nombre $detalle" } else { Out-Log "[FALLA] $nombre $detalle"; $script:fallos++ }
}

$salud = Get-Json "/api/salud"
Check "salud" ($salud.status -eq "ok") "eventos=$($salud.eventos)"

$c = Get-Json "/api/calidad?corte=2026-12-16T12:00"
Check "161 eventos hasta 12:00" ($c.eventos_hasta_corte -eq 161) "($($c.eventos_hasta_corte))"
Check "5 duplicados" ($c.duplicados -eq 5) "($($c.duplicados))"
Check "4 rechazados" (($c.rechazados.event_id -join ",") -eq "EV-9001,EV-9003,EV-9004,EV-0111") "($($c.rechazados.event_id -join ','))"

$q = Get-Json "/api/cola?corte=2026-12-16T12:00"
Check "cola de 25 a las 12:00" ($q.cola.Count -eq 25) "($($q.cola.Count))"

$q1 = Get-Json "/api/cola?corte=2026-12-16T11:05&pacientes=PAC-101,PAC-102,PAC-103,PAC-104"
Check "CA1 orden 11:05" (($q1.cola.paciente_id -join ",") -eq "PAC-103,PAC-104,PAC-101,PAC-102") "($($q1.cola.paciente_id -join ','))"
$p104 = $q1.cola | Where-Object paciente_id -eq "PAC-104"
Check "CA2 PAC-104 escalada a C3" ($p104.categoria_efectiva -eq 3 -and $p104.escalada) $p104.motivo

$al = Get-Json "/api/timeline?paso=60"
Check "11 alertas de saturacion" ($al.alertas.Count -eq 11) "($($al.alertas.Count))"

# CA3: mismo evento dos veces
$ev = @{ event_id = "EV-TEST-1"; paciente_id = "PAC-900"; tipo = "llegada"; fecha_hora = "2026-12-16T18:40" }
$r1 = Post-Json "/api/eventos" $ev
$r2 = Post-Json "/api/eventos" $ev
Check "CA3 duplicado ignorado" ($r1.resultados[0].estado -eq "valido" -and $r2.resultados[0].estado -eq "duplicado") "($($r1.resultados[0].estado) / $($r2.resultados[0].estado))"
# CA4: alta sin triage
$r3 = Post-Json "/api/eventos" @{ event_id = "EV-TEST-2"; paciente_id = "PAC-900"; tipo = "alta"; fecha_hora = "2026-12-16T18:41" }
Check "CA4 alta antes del triage rechazada" ($r3.resultados[0].estado -eq "rechazado") $r3.resultados[0].motivo

# CA5 / CA6: asignacion de box con el simulador
$null = Post-Json "/api/camas/config" @{ fast = $true; fail_rate = 0.0; caido = $false }
$null = Post-Json "/api/eventos" @{ event_id = "EV-TEST-3"; paciente_id = "PAC-900"; tipo = "triage"; fecha_hora = "2026-12-16T18:42"; categoria = 2 }
$a1 = Post-Json "/api/asignar/PAC-900"
$a2 = Post-Json "/api/asignar/PAC-900"
Check "asigna box" ($a1.estado -eq "ASIGNADO") "box=$($a1.box)"
Check "segunda asignacion no duplica" ($a2.estado -eq "ASIGNADO" -and $a2.box -eq $a1.box -and $a2.repetida) ""
$est = Get-Json "/camas/estado"
Check "ninguna persona con mas de un box" ($est.personas_con_mas_de_un_box.Count -eq 0) ""

$null = Post-Json "/api/eventos" @(
  @{ event_id = "EV-TEST-4"; paciente_id = "PAC-901"; tipo = "llegada"; fecha_hora = "2026-12-16T18:43" },
  @{ event_id = "EV-TEST-5"; paciente_id = "PAC-901"; tipo = "triage"; fecha_hora = "2026-12-16T18:44"; categoria = 3 })
$null = Post-Json "/api/camas/config" @{ caido = $true }
$a3 = Post-Json "/api/asignar/PAC-901"
Check "CA6 pendiente de box con camas caido" ($a3.estado -eq "PENDIENTE_BOX" -and $a3.intentos -eq 3) "intentos=$($a3.intentos)"
$q2 = Get-Json "/api/cola"
Check "CA6 sigue en la cola" (($q2.cola | Where-Object paciente_id -eq "PAC-901").box_estado -eq "PENDIENTE_BOX") ""
$null = Post-Json "/api/camas/config" @{ caido = $false }
$a4 = Post-Json "/api/asignar/PAC-901"
Check "recupera: reintento manual asigna" ($a4.estado -eq "ASIGNADO") "box=$($a4.box)"

$m = Get-Json "/api/metricas"
Check "metricas disponibles" ($m.camas.llamadas -ge 4) "llamadas=$($m.camas.llamadas) reintentos=$($m.camas.reintentos)"

# Limpieza: vuelve al dataset original
$null = Post-Json "/api/camas/config" @{ fast = $false; fail_rate = 0.2; caido = $false; reiniciar = $true }
$null = Post-Json "/api/simulacion/cargar"
Out-Log "---- fallos: $fallos"



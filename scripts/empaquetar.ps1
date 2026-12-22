# Genera 99_Entregable/urgencia-solucion.zip excluyendo node_modules, .venv, .git, dist, build, .env y resultados locales.
$raiz = Split-Path $PSScriptRoot -Parent
$destDir = Join-Path (Split-Path $raiz -Parent) "99_Entregable"
$zip = Join-Path $destDir "urgencia-solucion.zip"
$tmp = Join-Path $env:TEMP "urgencia-solucion"
if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
New-Item -ItemType Directory $tmp | Out-Null
$excluir = '\\(node_modules|\.venv|\.git|dist|build|__pycache__|\.pytest_cache)(\\|$)'
Get-ChildItem $raiz -Recurse -File -Force | Where-Object {
  $rel = $_.FullName.Substring($raiz.Length)
  $rel -notmatch $excluir -and $_.Name -ne ".env" -and $_.Name -notlike "*-result.txt" -and $_.Name -notin @("rebuild.txt", "shot.txt")
} | ForEach-Object {
  $rel = $_.FullName.Substring($raiz.Length + 1)
  $d = Join-Path $tmp $rel
  New-Item -ItemType Directory -Force (Split-Path $d) | Out-Null
  Copy-Item $_.FullName $d
}
if (Test-Path $zip) { Remove-Item $zip -Force }
Compress-Archive -Path (Join-Path $tmp "*") -DestinationPath $zip
Remove-Item $tmp -Recurse -Force
"{0} ({1:N0} KB)" -f $zip, ((Get-Item $zip).Length / 1KB) | Set-Content (Join-Path $PSScriptRoot "empaquetar-result.txt")

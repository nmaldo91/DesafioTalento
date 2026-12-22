# Ejecuta las pruebas unitarias y de aceptacion en un contenedor (no requiere Python local).
$raiz = Split-Path $PSScriptRoot -Parent
$log = Join-Path $PSScriptRoot "test-result.txt"
docker run --rm `
  -v "${raiz}:/proj" -e DATA_DIR=/proj/data -w /proj/backend `
  python:3.12-slim sh -c "pip install -q --root-user-action=ignore -r requirements-dev.txt -r ../camas-sim/requirements.txt >/dev/null 2>&1; python -m pytest -v -p no:cacheprovider" *> $log
Get-Content $log

$ErrorActionPreference = "Stop"
Set-Location "C:\projects\dishpulse"

Write-Host "DishPulse launcher" -ForegroundColor Cyan
Write-Host "Project folder: C:\projects\dishpulse"

if (!(Test-Path ".venv")) {
  Write-Host "Creating virtual environment..."
  py -3 -m venv .venv
}

. .\.venv\Scripts\Activate.ps1

Write-Host "Python version:"
python --version

Write-Host "Upgrading pip..."
python -m pip install --upgrade pip

Write-Host "Installing core requirements..."
python -m pip install -r requirements.txt

Write-Host "Installing optional Starlink gRPC telemetry packages..." -ForegroundColor Yellow
try {
  python -m pip install -r requirements-starlink.txt
  Write-Host "Starlink gRPC packages installed." -ForegroundColor Green
} catch {
  Write-Host "Optional Starlink gRPC packages were not installed. DishPulse will still run, but Starlink telemetry may be limited." -ForegroundColor Yellow
  Write-Host $_.Exception.Message -ForegroundColor DarkYellow
}

Write-Host "Starting DishPulse at http://127.0.0.1:8010" -ForegroundColor Green
python -m uvicorn app.main:app --host 127.0.0.1 --port 8010

# Instala o agente da Central Uptime neste PC: Python, bibliotecas, configuração (.env) e início com o Windows.
$ErrorActionPreference = "Stop"
$pasta = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $pasta

function Titulo($t) { Write-Host ""; Write-Host "== $t ==" -ForegroundColor Yellow }
function Ok($t) { Write-Host "  OK  $t" -ForegroundColor Green }
function Falha($t) { Write-Host ""; Write-Host "  PAROU: $t" -ForegroundColor Red; exit 1 }
function AtualizarPath {
  $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}
function AcharPython {
  AtualizarPath
  foreach ($c in @("python", "py")) {
    $cmd = Get-Command $c -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notlike "*WindowsApps*") {
      try {
        $v = & $c -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($v -and [version]$v -ge [version]"3.10") { return $c }
      } catch {}
    }
  }
  return $null
}

Write-Host "Instalação do agente da Central Uptime" -ForegroundColor Cyan
Write-Host "Pasta: $pasta"

# 1) Python
Titulo "1. Python"
$py = AcharPython
if (-not $py) {
  Write-Host "  Python não encontrado. Instalando o Python 3.12 (pode levar alguns minutos)..."
  $winget = Get-Command winget -ErrorAction SilentlyContinue
  if ($winget) {
    winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements | Out-Host
  } else {
    $tmp = Join-Path $env:TEMP "python-instalador.exe"
    Invoke-WebRequest "https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe" -OutFile $tmp
    Start-Process $tmp -ArgumentList "/quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1" -Wait
  }
  $py = AcharPython
  if (-not $py) { Falha "não consegui instalar o Python. Instale pelo python.org marcando 'Add Python to PATH' e rode este instalador de novo." }
}
Ok ("Python " + (& $py -c "import sys; print(sys.version.split()[0])"))

# 2) Configuração (.env)
Titulo "2. Ligação com a central"
$env_ = Join-Path $pasta ".env"
if (Test-Path $env_) {
  Ok "o arquivo .env já existe; mantive como está."
} else {
  Write-Host "  Os dados ficam no Supabase da central desta empresa (Project Settings > API Keys)."
  do { $url = (Read-Host "  Endereço do Supabase (https://xxxx.supabase.co)").Trim().TrimEnd("/") } until ($url -match "^https://[a-z0-9-]+\.supabase\.co$")
  $sec = Read-Host "  Secret key do Supabase (começa com sb_secret_; não aparece enquanto digita)" -AsSecureString
  $chave = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)).Trim()
  if (-not $chave) { Falha "a secret key ficou vazia." }
  $site = (Read-Host "  Endereço da central (ex.: https://minha-central.vercel.app) - Enter para pular").Trim().TrimEnd("/")
  try {
    $cab = @{ apikey = $chave }
    if ($chave.StartsWith("eyJ")) { $cab["Authorization"] = "Bearer $chave" }  # chave antiga (service_role)
    Invoke-RestMethod "$url/rest/v1/devices?select=id&limit=1" -Headers $cab | Out-Null
    Ok "Supabase respondeu e a chave foi aceita."
  } catch {
    $msg = $_.Exception.Message
    if ($msg -match "404") { Falha "o Supabase respondeu, mas não achou a tabela de painéis. Rode o supabase/schema.sql no SQL Editor desse projeto e tente de novo." }
    Falha "o Supabase recusou ($msg). Confira o endereço e a secret key."
  }
  $modelo = Get-Content (Join-Path $pasta ".env.example") -Raw -Encoding UTF8
  $modelo = $modelo -replace "(?m)^SUPABASE_URL=.*$", "SUPABASE_URL=$url"
  $modelo = $modelo -replace "(?m)^SUPABASE_SERVICE_KEY=.*$", "SUPABASE_SERVICE_KEY=$chave"
  $modelo = $modelo -replace "(?m)^SITE_URL=.*$", "SITE_URL=$site"
  [IO.File]::WriteAllText($env_, $modelo, (New-Object Text.UTF8Encoding $false))
  Ok "configuração gravada no .env (fica só neste PC)."
}

# 3) Bibliotecas
Titulo "3. Bibliotecas do agente"
& $py -m pip install --disable-pip-version-check -q --upgrade pip | Out-Null
& $py -m pip install --disable-pip-version-check -q -r (Join-Path $pasta "requirements.txt")
if ($LASTEXITCODE -ne 0) { Falha "a instalação das bibliotecas falhou (confira a internet deste PC)." }
Ok "bibliotecas instaladas."

# 4) Abrir com o Windows e iniciar agora
Titulo "4. Abrir sozinho com o Windows"
$atalho = Join-Path ([Environment]::GetFolderPath("Startup")) "Uptime Agente.lnk"
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($atalho)
$s.TargetPath = Join-Path $pasta "INICIAR_AGENTE.bat"; $s.WorkingDirectory = $pasta; $s.WindowStyle = 7
$s.Description = "Agente da Central Uptime"; $s.Save()
Ok "o agente vai abrir minimizado sempre que este usuário entrar no Windows."
Start-Process (Join-Path $pasta "INICIAR_AGENTE.bat") -WorkingDirectory $pasta -WindowStyle Minimized
Ok "agente iniciado (janela minimizada 'Uptime - Agente')."

Write-Host ""
Write-Host "Pronto. Abra a central no navegador: em até 1 minuto aparece 'Agente conectado'." -ForegroundColor Cyan
Write-Host "Depois cadastre os painéis e as senhas do VNC pela própria central."

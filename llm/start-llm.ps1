# Start the language model the tool uses for the initial assessment of a request.
#
# The model runs in LM Studio on THIS computer, not in a container: it needs the laptop's GPU (4 GB) and memory,
# and a container would share only the Docker VM's share of them. The backend container reaches it at
# http://host.docker.internal:1234/v1 (set in docker-compose.yml).
#
#   .\llm\start-llm.ps1                 # starts the LM Studio server and loads the model as "sr-assessor"
#   .\llm\start-llm.ps1 -Context 8192   # a smaller context if memory is tight
#
# Run it again after a reboot, or whenever LM Studio was closed. Nothing leaves this computer.
param(
    [string]$Match = "qwen3.5-4b",          # part of the model's key, as `lms ls` shows it
    [int]$Context = 16384,                  # tokens; the tool sends about 9k characters of input at most by default
    [string]$Identifier = "sr-assessor"     # the name the tool asks for (LLM_MODEL)
)
$ErrorActionPreference = "Continue"  # lms prints progress on stderr
$lms = Join-Path $env:USERPROFILE ".lmstudio\bin\lms.exe"
if (-not (Test-Path $lms)) { Write-Error "LM Studio's lms.exe was not found. Install LM Studio and open it once."; exit 1 }

& $lms server start *> $null
$models = & $lms ls --json 2>$null | ConvertFrom-Json
$key = ($models | Where-Object { $_.type -eq "llm" -and $_.modelKey -match [regex]::Escape($Match) } | Select-Object -First 1).modelKey
if (-not $key) { Write-Error "No downloaded model matches '$Match'. Run: lms get https://huggingface.co/unsloth/Qwen3.5-4B-GGUF"; exit 1 }

& $lms unload $Identifier *> $null
Write-Host "Loading $key as '$Identifier' (all layers on the GPU, context $Context)..."
& $lms load $key --identifier $Identifier --gpu max --context-length $Context -y
if ($LASTEXITCODE -ne 0) { Write-Error "The model did not load."; exit 1 }
& $lms ps
Write-Host "`nReady. The tool can reach it at http://localhost:1234/v1 (from Docker: http://host.docker.internal:1234/v1)."

# Put a COPY of an existing database (and optionally its uploads folder) into the tool's Docker volume,
# so the containers start with the people, teams, requests and files you already have.
#
#   .\docker\seed-data.ps1                                  # copies backend\grc_sr.db (the source is only read)
#   .\docker\seed-data.ps1 -Db C:\backups\grc_sr.db -Uploads C:\backups\uploads
#
# Run it BEFORE the first `docker compose up`, with the stack stopped. It refuses to overwrite a volume that already
# holds a database. People are matched to their Keycloak users by username at their first sign-in, so the usernames
# in the database must exist in Keycloak (keycloak\realm-grc.json has the five seeded ones).
param(
    [string]$Db = (Join-Path $PSScriptRoot "..\backend\grc_sr.db"),
    [string]$Uploads = "",
    [string]$Volume = "sr-tool_sr-data"
)
# docker writes progress to stderr, which PowerShell 5.1 would turn into errors: check exit codes instead.
$ErrorActionPreference = "Continue"
$Image = "alpine:3.20"

function Fail($message) { Write-Error $message; exit 1 }

$Db = (Resolve-Path $Db).Path
if ($Uploads) { $Uploads = (Resolve-Path $Uploads).Path }

if (docker ps -q --filter "volume=$Volume") { Fail "A running container uses $Volume. Run 'docker compose down' first." }
docker pull -q $Image *> $null
if ($LASTEXITCODE -ne 0) { Fail "Could not pull $Image." }
docker volume create $Volume *> $null

$has = docker run --rm -v "${Volume}:/data" $Image sh -c "test -e /data/grc_sr.db && echo yes || echo no"
if ($has -eq "yes") { Fail "The volume $Volume already has a database. Nothing was changed." }

$dockerArgs = @("run", "--rm", "-v", "${Volume}:/data", "-v", "${Db}:/seed/grc_sr.db:ro")
if ($Uploads) { $dockerArgs += @("-v", "${Uploads}:/seed/uploads:ro") }
$copy = "cp /seed/grc_sr.db /data/grc_sr.db; if [ -d /seed/uploads ]; then cp -r /seed/uploads /data/uploads; fi; chown -R 10001 /data"
docker @dockerArgs $Image sh -c $copy
if ($LASTEXITCODE -ne 0) { Fail "Copying into the volume failed." }
Write-Host "Copied $Db into volume $Volume. Now run: docker compose up -d --build"

param(
    [Parameter(Mandatory)][ValidateSet("timeout")][string]$Mode,
    [int]$Requests = 20,
    [string]$AwsProfile = "incident-agent"
)
$ErrorActionPreference = "Stop"

$tf = Join-Path (Split-Path $PSScriptRoot -Parent) "infra/main"
$api = terraform "-chdir=$tf" output -raw demo_api_url
$param = terraform "-chdir=$tf" output -raw fault_mode_parameter

aws ssm put-parameter --name $param --value $Mode --overwrite --profile $AwsProfile | Out-Null
if ($LASTEXITCODE -ne 0) { throw "No se pudo cambiar $param" }

Write-Host "fault_mode = $Mode. Esperando 6 s a que caduque la cache de la Lambda..."
Start-Sleep -Seconds 6
& "$PSScriptRoot/send-requests.ps1" -Url "$api/items" -Count $Requests
param(
    [int]$Requests = 20,
    [string]$AwsProfile = "incident-agent"
)
$ErrorActionPreference = "Stop"

$tf = Join-Path (Split-Path $PSScriptRoot -Parent) "infra/main"
$api = terraform "-chdir=$tf" output -raw demo_api_url
$param = terraform "-chdir=$tf" output -raw fault_mode_parameter
$fn = terraform "-chdir=$tf" output -raw demo_app_function_name

aws ssm put-parameter --name $param --value none --overwrite --profile $AwsProfile | Out-Null
if ($LASTEXITCODE -ne 0) { throw "No se pudo cambiar $param" }

# Quita la concurrencia reservada (si no hay, no falla)
aws lambda delete-function-concurrency --function-name $fn --profile $AwsProfile
if ($LASTEXITCODE -ne 0) { throw "No se pudo quitar la concurrencia reservada de $fn" }

$sw = [Diagnostics.Stopwatch]::StartNew()
do {
    $code = curl.exe -s -o NUL -w "%{http_code}" "$api/items"
    if ($code -ne "200") { Start-Sleep -Seconds 1 }
} until ($code -eq "200" -or $sw.Elapsed.TotalSeconds -gt 30)

if ($code -ne "200") { throw "La API no se ha recuperado en 30 s" }
Write-Host ("Recuperada: primer 200 a los {0:N1} s" -f $sw.Elapsed.TotalSeconds)
& "$PSScriptRoot/send-requests.ps1" -Url "$api/items" -Count $Requests
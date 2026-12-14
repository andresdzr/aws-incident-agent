param(
    [Parameter(Mandatory)]
    [ValidateSet("timeout", "timeout_partial", "timeout_iam", "iam", "iam_delete",
        "code_error", "code_error_type", "throttle", "config", "config_missing")]
    [string]$Mode,
    # Solo para los modos de la app (SSM): avisos que despistan al agente
    [ValidateSet("noise", "misleading")][string[]]$Flags = @(),
    [int]$Requests = 20,
    [string]$AwsProfile = "incident-agent"
)
$ErrorActionPreference = "Stop"

$tf = Join-Path (Split-Path $PSScriptRoot -Parent) "infra/main"
$api = terraform "-chdir=$tf" output -raw demo_api_url
$param = terraform "-chdir=$tf" output -raw fault_mode_parameter
$fn = terraform "-chdir=$tf" output -raw demo_app_function_name

$table = terraform "-chdir=$tf" output -raw items_table_name

if ($Mode -eq "throttle") {
    # Fallo de configuración, no de código: concurrencia reservada 0 = función parada
    aws lambda put-function-concurrency --function-name $fn --reserved-concurrent-executions 0 --profile $AwsProfile | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "No se pudo limitar la concurrencia de $fn" }
} elseif ($Mode -like "config*") {
    # Cambio manual fuera de Terraform: TABLE_NAME apunta a una tabla que no existe
    # (config) o desaparece (config_missing)
    $vars = if ($Mode -eq "config") { "Variables={TABLE_NAME=$table-v2,FAULT_PARAM=$param}" } else { "Variables={FAULT_PARAM=$param}" }
    aws lambda update-function-configuration --function-name $fn --environment $vars --profile $AwsProfile | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "No se pudo cambiar la configuración de $fn" }
    aws lambda wait function-updated --function-name $fn --profile $AwsProfile
} else {
    $value = (@($Mode) + $Flags) -join "+"
    aws ssm put-parameter --name $param --value $value --overwrite --profile $AwsProfile | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "No se pudo cambiar $param" }
}

Write-Host "fallo = $Mode $Flags. Esperando 6 s a que caduque la cache de la Lambda..."
Start-Sleep -Seconds 6
& "$PSScriptRoot/send-requests.ps1" -Url "$api/items" -Count $Requests
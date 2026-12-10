param(
    [Parameter(Mandatory)][string]$Url,
    [int]$Count = 20
)

$codes = @()
for ($i = 1; $i -le $Count; $i++) {
    $out = curl.exe -s -o NUL -w "%{http_code} %{time_total}" $Url
    $code, $secs = $out -split " "
    Write-Host ("{0,2}  HTTP {1}  {2:N2} s" -f $i, $code, [double]$secs)
    $codes += $code
    Start-Sleep -Milliseconds 250
}

Write-Host "`nResumen:"
$codes | Group-Object | ForEach-Object { Write-Host "  HTTP $($_.Name): $($_.Count)" }
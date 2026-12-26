param(
    [double]$Seconds = 0,
    [switch]$NoPreview,
    [string]$Python = '',
    [string]$Runtime = '',
    [string]$Output = ''
)
$ErrorActionPreference = 'Stop'
$LocalRoot = Join-Path $PSScriptRoot '..\..\..\archive\local\usb-observer'
if (-not $Python) { $Python = (Get-Command python -CommandType Application | Select-Object -First 1).Source }
if (-not $Runtime) { $Runtime = Join-Path $LocalRoot 'usb-camera-runtime-20261011' }
if (-not (Test-Path -LiteralPath $Python)) { throw "Python not found: $Python" }
if (-not (Test-Path -LiteralPath "$Runtime\deps\pygrabber")) {
    throw "Camera dependencies missing. See OrangePi/tools/usb-arm-observer/README.md. Runtime=$Runtime"
}
if (-not $Output) {
    $Output = Join-Path $LocalRoot ('usb-arm-view-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
}
$PreviousPythonPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = "$Runtime\deps"
    $CameraArgs = @('--seconds', $Seconds, '--output', $Output)
    if ($NoPreview) { $CameraArgs += '--no-preview' }
    & $Python "$PSScriptRoot\observer.py" @CameraArgs
    $CameraExitCode = $LASTEXITCODE
} finally { $env:PYTHONPATH = $PreviousPythonPath }
exit $CameraExitCode

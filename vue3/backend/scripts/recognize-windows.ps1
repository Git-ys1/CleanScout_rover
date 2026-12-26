param([string]$InputFile, [switch]$Check)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Speech
$recognizer = [System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() |
    Where-Object { $_.Culture.Name -eq 'zh-CN' } | Select-Object -First 1
if (!$recognizer) { throw 'Chinese speech recognizer is unavailable' }
$engine = [System.Speech.Recognition.SpeechRecognitionEngine]::new($recognizer)
try {
    $engine.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())
    if ($Check) { Write-Output 'ready'; return }
    $engine.SetInputToWaveFile($InputFile)
    $result = $engine.Recognize([TimeSpan]::FromSeconds(6))
    $text = if ($result -and $result.Confidence -ge 0.27) { $result.Text } else { '' }
    @{text=$text} | ConvertTo-Json -Compress
} finally { $engine.Dispose() }

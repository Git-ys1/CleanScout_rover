param([Parameter(Mandatory=$true)][string]$OutputFile)
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Speech
$speaker = [System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    $voice = $speaker.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -eq 'zh-CN' } | Select-Object -First 1
    if (!$voice) { throw 'Chinese voice is unavailable' }
    $speaker.SelectVoice($voice.VoiceInfo.Name)
    $speaker.Volume = 75
    $speaker.SetOutputToWaveFile($OutputFile)
    $speaker.Speak([Console]::In.ReadToEnd())
} finally { $speaker.Dispose() }
